"""LangGraph nodes for the C++ sandbox.

Public tests are the only cases the critic and the coder see. Held-out tests
are scored after the public suite passes and are not fed back into the loop.
"""

import os
import re
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv
from groq import Groq
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax

from docker_sandbox import Sandbox, SandboxError, run_oracles
from grading import (
    TEST_SOURCES,
    build_critic_prompt,
    clean_contract,
    collect_inputs,
    compare_output,
    final_status,
    format_contract,
    grade_cases,
    normalize_stdin,
    partition_oracle_results,
    sanitizer_result,
    sanitizer_tripped,
)
from parsing import (
    extract_cpp,
    extract_json_object,
    extract_python,
    fenced_blocks,
    fill,
    has_main,
    message_text,
    strip_think,
)
from state import AgenticState

load_dotenv(Path(__file__).resolve().parent / ".env")
console = Console()
_client = None
DECIMAL = re.compile(r"[+-]?(\d+\.\d*|\.\d+)")

SANITIZER_ENV = [
    "ASAN_OPTIONS=detect_leaks=0:halt_on_error=1:abort_on_error=1",
    "UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1",
]

SPEC_PROMPT = """Extract an I/O contract from this programming problem.
Return one JSON object with these keys:
output_mode: one of exact, tokens, numeric, unordered_lines
numeric_tolerance: a number, 0.0001 unless the problem asks for something tighter
input_notes: a short description of how stdin is laid out
constraints: bounds if the problem states them, otherwise an empty string

Use tokens when spacing should not matter.
Use exact when characters and line structure matter.
Use numeric for floating-point answers.
Use unordered_lines when the set of lines matters and their order does not.

Problem:
<<PROBLEM>>
"""

GEN_PROMPT = """Write stdin cases for this problem. Do not solve it.
Return one JSON object with two arrays of strings: public_inputs and hidden_inputs.
Put three strings in each array.
public_inputs: one edge case, one typical case, and one larger case.
hidden_inputs: three different inputs. Do not reuse a public input.
Each string is exact stdin. Encode newlines as JSON newline escapes.
Keep every input short. The larger case must contain at most 20 values, not the maximum constraint.
Do not include expected outputs.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>
"""

ORACLE_A = """Write a correct, simple Python function with this signature:
def oracle(test_input: str) -> str

Use direct enumeration or straightforward simulation.
test_input is the program stdin, including newlines. Return the stdout.
Return only a python code block.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>
"""

ORACLE_B = """Write a Python function with this signature:
def oracle(test_input: str) -> str

Solve the same problem with different control flow from a nested brute-force search.
Simulate the process the problem describes.
test_input is stdin. The return value is stdout.
Return only a python code block.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>
"""

CODER_PROMPT = """Write a C++17 program with main. Read stdin and write only the answer to stdout.
No prompts and no debug output.
It will be compiled with g++ -O2 -std=c++17.
Return only a cpp code block.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>
"""

CODER_REPAIR = """The C++17 program failed public tests. Held-out tests are not included.
Replace it with a corrected program. Read stdin and write only the answer to stdout.
Return only a cpp code block.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>

Previous code:
<<CODE>>

Critic:
<<FEEDBACK>>

Public failure report:
<<LOGS>>
"""


ORACLE_C = """Write a straightforward Python solution as a function named oracle(test_input: str) -> str.
Restate the task in your own steps before implementing it.
Check your solution against the sample input and output in the statement.
The function takes stdin and returns stdout. Return a Python code block.

Contract:
<<CONTRACT>>

Problem:
<<PROBLEM>>
"""


class CompletionError(NamedTuple):
    kind: str
    detail: str


def get_client() -> Groq:
    global _client
    if _client is None:
        _client = Groq()
    return _client


def complete(prompt: str, temperature: float, extract=None, required=False) -> tuple[str | None, CompletionError | None]:
    if _client is None and not os.getenv("GROQ_API_KEY"):
        return None, CompletionError("provider", "GROQ_API_KEY is missing. Add it to .env and restart.")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
    for _ in range(2):
        try:
            response = get_client().chat.completions.create(
                messages=[{"role": "user", "content": prompt}],
                model=model,
                temperature=temperature,
                max_tokens=int(os.getenv("MODEL_MAX_TOKENS", "4096")),
            )
            choice = response.choices[0]
            text = strip_think(message_text(choice.message.content))
        except Exception as exc:
            return None, CompletionError("provider", str(exc))
        if getattr(choice, "finish_reason", None) == "length" and not any(
            block.strip() and (extract is None or extract(block)) for block in fenced_blocks(text)
        ):
            error = CompletionError("cut_off", "The model reply reached the token limit.")
        elif not text:
            error = CompletionError("empty", "The model returned an empty response.")
        elif required and not extract(text):
            error = CompletionError("missing", "No function named oracle.")
        else:
            return text, None
    return None, error


def _provider_error(stage: str, error: CompletionError) -> dict:
    return {
        "execution_status": "api_error",
        "execution_logs": f"{stage}: {error.detail}",
        "stop_reason": "provider_error",
    }


def spec_node(state: AgenticState):
    console.print("\n[bold]SPEC[/bold]  reading the I/O contract")
    text, err = complete(fill(SPEC_PROMPT, PROBLEM=state["problem_description"]), 0.1, extract_json_object)
    if err and err.kind == "provider":
        return _provider_error("Spec", err)
    contract = clean_contract(extract_json_object(text or ""))
    # A decimal answer is never compared as text, or a correct program could fail a trusted sample.
    if any(DECIMAL.fullmatch(token) for sample in state["samples"] for token in sample["output"].split()):
        contract["output_mode"] = "numeric"
    console.print(f"output comparison: {contract['output_mode']}")
    return {"io_contract": contract}


def test_generator_node(state: AgenticState):
    console.print("\n[bold]INPUTS[/bold]  drafting public and held-out stdin")
    prompt = fill(
        GEN_PROMPT,
        PROBLEM=state["problem_description"],
        CONTRACT=format_contract(state.get("io_contract")),
    )
    text, err = complete(prompt, 0.3, extract_json_object)
    if err and err.kind == "provider":
        return _provider_error("Input generator", err)
    data = extract_json_object(text or "") or {}
    public, hidden = collect_inputs(data.get("public_inputs"), data.get("hidden_inputs"))
    console.print(f"drafted {len(public)} public, {len(hidden)} held-out")
    note = None
    if err:
        note = err.detail
    elif not public:
        note = "The input generator returned no usable public inputs."
    return {
        "candidate_public": public,
        "candidate_hidden": hidden,
        "draft_public_count": len(public),
        "draft_hidden_count": len(hidden),
        "generator_error": note,
    }


def _sample_failure(rows: list[dict], samples: list[dict], mode: str, tolerance: float) -> str:
    if len(rows) != len(samples):
        return "Missing sample results."
    passed = 0
    for index, (row, sample) in enumerate(zip(rows, samples), start=1):
        if not row.get("ok"):
            error = row.get("error") or "oracle failed"
            if row.get("status") == "timeout" or error in {"case timed out", "oracle timed out", "timed out", "timeout"}:
                continue
            return f"Sample {index}: {error[:300]}"
        if not compare_output(row.get("output", ""), sample["expected"], mode, tolerance):
            return f"Sample {index}: wrong answer."
        passed += 1
    return "" if passed else "All samples timed out."


def oracle_node(state: AgenticState):
    console.print("\n[bold]ORACLES[/bold]  screening on statement samples")
    samples = state["public_tests"]
    sample_inputs = {normalize_stdin(sample["input"]) for sample in state.get("samples", [])}
    public = [text for text in state["candidate_public"] if normalize_stdin(text) not in sample_inputs]
    hidden = [text for text in state["candidate_hidden"] if normalize_stdin(text) not in sample_inputs]
    sources = []
    reports = []
    shared = {
        "public_tests": samples,
        "hidden_tests": [],
        "unverifiable": [],
        "oracle_sources": sources,
        "oracle_report": reports,
        "public_total": len(samples),
        "hidden_total": 0,
    }
    contract = clean_contract(state.get("io_contract"))
    mode = contract["output_mode"]
    tolerance = contract["numeric_tolerance"]

    def ask(name, template, temperature):
        prompt = fill(template, PROBLEM=state["problem_description"], CONTRACT=format_contract(contract))
        text, error = complete(prompt, temperature, extract_python, required=True)
        if error and error.kind == "provider":
            return _provider_error(f"Oracle {name}", error)
        entry = {"name": name, "status": "usable", "detail": ""}
        reports.append(entry)
        if error:
            status = {"empty": "empty_reply", "cut_off": "cut_off", "missing": "missing_function"}[error.kind]
            entry.update(status=status, detail=error.detail)
            return
        code = extract_python(text)
        if samples:
            rows, = run_oracles([code], [sample["input"] for sample in samples])
            failure = _sample_failure(rows, samples, mode, tolerance)
            if failure:
                entry.update(status="failed_sample", detail=failure)
                return
        sources.append(code)

    def agree(public_inputs, hidden_inputs, results):
        first, second, third = (results + [[], [], []])[:3]
        return partition_oracle_results(
            public_inputs, hidden_inputs, first, second, mode, tolerance, oracle_c=third,
        )

    if public:
        try:
            for name, prompt, temperature in [("A", ORACLE_A, 0.1), ("B", ORACLE_B, 0.4)]:
                error = ask(name, prompt, temperature)
                if error:
                    return {**shared, **error}
            results = run_oracles(sources, public) if len(sources) >= 2 else []
            agreed = agree(public, [], results)
            if not agreed["public_tests"]:
                error = ask("C", ORACLE_C, 0.3)
                if error:
                    return {**shared, **error}
                if len(sources) >= 2 and len(sources) > len(results):
                    results += run_oracles(sources[len(results):], public)
                agreed = agree(public, [], results)
            if agreed["public_tests"] and hidden:
                held = agree([], hidden, run_oracles(sources, hidden))
                agreed["hidden_tests"] = held["hidden_tests"]
                agreed["unverifiable"] += held["unverifiable"]
        except SandboxError as exc:
            return {**shared, "execution_status": "sandbox_error", "execution_logs": str(exc)}
        shared.update(
            public_tests=samples + [{**test, "source": "oracles"} for test in agreed["public_tests"]],
            hidden_tests=agreed["hidden_tests"],
            unverifiable=agreed["unverifiable"],
        )
    shared["public_total"] = len(shared["public_tests"])
    shared["hidden_total"] = len(shared["hidden_tests"])
    if not shared["public_tests"]:
        return {
            **shared,
            "execution_status": "no_tests",
            "execution_logs": state.get("generator_error") or "No statement samples or agreed public cases.",
        }
    summary = (
        f"Statement samples: {len(samples)}. "
        f"Agreed public tests: {shared['public_total'] - len(samples)}. "
        f"Agreed held-out tests: {shared['hidden_total']}. "
        f"Dropped: {len(shared['unverifiable'])}."
    )
    console.print(summary)
    return {**shared, "execution_status": None, "execution_logs": summary}



def coder_node(state: AgenticState):
    attempt = int(state.get("iteration_count") or 0) + 1
    console.print(f"\n[bold]CODER[/bold]  attempt {attempt}")
    contract_text = format_contract(state.get("io_contract"))
    if state.get("critic_feedback"):
        prompt = fill(
            CODER_REPAIR,
            PROBLEM=state["problem_description"],
            CONTRACT=contract_text,
            CODE=state.get("current_code") or "",
            FEEDBACK=state.get("critic_feedback") or "",
            LOGS=state.get("execution_logs") or "",
        )
    else:
        prompt = fill(CODER_PROMPT, PROBLEM=state["problem_description"], CONTRACT=contract_text)
    text, err = complete(prompt, 0.2, extract_cpp)
    if err and err.kind == "provider":
        return _provider_error("Coder", err)
    code = extract_cpp(text or "")
    if not code:
        return {
            "execution_status": "no_program",
            "execution_logs": err.detail if err else "The coder did not return a C++ program with main.",
            "stop_reason": "coder_no_reply",
        }
    console.print(Panel(Syntax(code, "cpp", theme="monokai", line_numbers=True), title=f"Attempt {attempt}"))
    return {"current_code": code, "iteration_count": attempt, "execution_status": None}


def _sanitizer_details(tests: list[dict], runs: list[dict]) -> str:
    parts = []
    for index, (test, run) in enumerate(zip(tests, runs), start=1):
        stderr = run.get("stderr") or ""
        if sanitizer_result(run) != "failed":
            continue
        source = TEST_SOURCES.get(test.get("source"), "public")
        parts.append(f"Case {index} ({source})\nInput:\n{str(test.get('input', ''))[:800]}\n{stderr[:1500]}")
    return "\n".join(parts)[:4000] or "The sanitizer reported a failure."


def _execute(state: AgenticState):
    console.print("\n[bold]SANDBOX[/bold]  compile once, run every public case")
    code = state.get("current_code") or ""
    public = list(state.get("public_tests") or [])
    hidden = list(state.get("hidden_tests") or [])
    contract = clean_contract(state.get("io_contract"))
    mode = contract["output_mode"]
    tolerance = contract["numeric_tolerance"]
    outcome = {
        "compiled": False,
        "samples_passed": 0,
        "public_passed": 0,
        "public_total": len(public),
        "hidden_passed": 0,
        "hidden_total": len(hidden),
        "hidden_scored": False,
        "hidden_logs": "",
        "sanitizer": "skipped",
    }
    if not has_main(code):
        return {**outcome, "execution_status": "compilation_error", "execution_logs": "The coder returned no C++ program."}
    try:
        with Sandbox(code) as sandbox:
            compiled = sandbox.compile()
            if not compiled["ok"]:
                status = "timeout" if compiled["status"] == "timeout" else "compilation_error"
                console.print(f"[red]{status}[/red]")
                return {**outcome, "execution_status": status, "execution_logs": compiled["log"]}
            outcome["compiled"] = True
            graded = grade_cases(
                public,
                sandbox.run_all([test["input"] for test in public]),
                mode,
                tolerance,
                "Public tests",
            )
            outcome["public_passed"] = graded["passed"]
            outcome["samples_passed"] = graded["samples_passed"]
            outcome["public_total"] = graded["total"]
            if graded["status"] != "success":
                console.print(f"[red]{graded['status']} ({graded['passed']}/{graded['total']})[/red]")
                return {**outcome, "execution_status": graded["status"], "execution_logs": graded["log"]}

            san_note = ""
            san = sandbox.compile(sanitizer=True)
            if not san["ok"]:
                outcome["sanitizer"] = "inconclusive" if san["status"] == "timeout" or san.get("killed") else "unavailable"
                san_note = f"\n\nSanitizer build {outcome['sanitizer']}:\n" + (san["log"] or "")[:1500]
            else:
                san_runs = sandbox.run_all(
                    [test["input"] for test in public],
                    binary="./solution_san",
                    per_test_timeout=5,
                    memory="768m",
                    extra_env=SANITIZER_ENV,
                )
                if sanitizer_tripped(san_runs):
                    outcome["sanitizer"] = "failed"
                    log = graded["log"] + "\n\nSanitizer:\n" + _sanitizer_details(public, san_runs)
                    console.print("[red]sanitizer failure[/red]")
                    return {**outcome, "execution_status": "sanitizer_error", "execution_logs": log}
                if any(sanitizer_result(run) == "inconclusive" for run in san_runs):
                    outcome["sanitizer"] = "inconclusive"
                    san_note = "\n\nSanitizer run inconclusive (timeout, kill, or output limit)."
                else:
                    outcome["sanitizer"] = "passed"

            if hidden:
                hidden_grade = grade_cases(
                    hidden,
                    sandbox.run_all([test["input"] for test in hidden]),
                    mode,
                    tolerance,
                    "Held-out tests",
                )
                outcome["hidden_passed"] = hidden_grade["passed"]
                outcome["hidden_total"] = hidden_grade["total"]
                outcome["hidden_logs"] = hidden_grade["log"]
                if hidden_grade["status"] == "sandbox_error":
                    return {
                        **outcome, "execution_status": "sandbox_error",
                        "execution_logs": graded["log"] + "\nHeld-out grading could not run.",
                    }
            else:
                outcome["hidden_logs"] = "No agreed held-out tests to score."
            outcome["hidden_scored"] = bool(hidden)
            status = final_status(
                "success",
                outcome["sanitizer"],
                outcome["hidden_passed"],
                outcome["hidden_total"],
                outcome["hidden_scored"],
            )
            console.print(f"[{'green' if status == 'success' else 'yellow'}]{status}[/]")
            return {
                **outcome,
                "execution_status": status,
                "execution_logs": f"Public tests passed ({graded['passed']}/{graded['total']})." + san_note,
            }
    except SandboxError as exc:
        console.print(f"[red]{exc}[/red]")
        return {**outcome, "execution_status": "sandbox_error", "execution_logs": str(exc)}


def executor_node(state: AgenticState):
    outcome = _execute(state)
    compiled = outcome.pop("compiled")
    index = state["iteration_count"]
    samples = outcome["samples_passed"]
    # The sanitizer only runs once every public test passes, so it separates otherwise equal attempts.
    rank = (compiled, samples, outcome["public_passed"] - samples, outcome["sanitizer"] != "failed")
    record = {
        "index": index,
        "status": outcome["execution_status"],
        "samples_passed": samples,
        "public_passed": outcome["public_passed"],
        "public_total": outcome["public_total"],
    }
    update = {**outcome, "attempts": [*state.get("attempts", []), record]}
    if not state.get("best_attempt") or rank > tuple(state["best_rank"]):
        update.update(best_code=state["current_code"], best_rank=rank, best_outcome=outcome, best_attempt=index)
    return update


def critic_node(state: AgenticState):
    console.print("\n[bold]CRITIC[/bold]  public failure log only")
    prompt = build_critic_prompt(
        state.get("problem_description") or "",
        state.get("current_code") or "",
        state.get("execution_logs") or "",
    )
    text, err = complete(prompt, 0.2)
    if err and err.kind == "provider":
        return _provider_error("Critic", err)
    feedback = (text or "No critic feedback was available. Use the failure report.").strip()[:4000]
    console.print(Panel(Markdown(feedback), title="Critic", border_style="red"))
    return {"critic_feedback": feedback}
