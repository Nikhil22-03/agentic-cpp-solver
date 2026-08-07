"""LangGraph nodes for the C++ sandbox.

Public tests are the only cases the critic and the coder see. Held-out tests
are scored after the public suite passes and are not fed back into the loop.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from groq import Groq
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax

from docker_sandbox import Sandbox, SandboxError, run_oracles
from grading import (
    build_critic_prompt,
    clean_contract,
    collect_inputs,
    final_status,
    format_contract,
    grade_cases,
    partition_oracle_results,
    sanitizer_tripped,
)
from parsing import extract_cpp, extract_json_object, extract_python, fill, message_text, strip_think
from state import AgenticState

load_dotenv(Path(__file__).resolve().parent / ".env")
console = Console()
_client = None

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


def get_client() -> Groq:
    global _client
    if _client is None:
        _client = Groq()
    return _client


def complete(prompt: str, temperature: float) -> tuple[str | None, str | None]:
    if not os.getenv("GROQ_API_KEY"):
        return None, "GROQ_API_KEY is missing. Add it to .env and restart."
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
    try:
        response = get_client().chat.completions.create(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            temperature=temperature,
            max_tokens=4096,
        )
        text = strip_think(message_text(response.choices[0].message.content))
    except Exception as exc:
        return None, str(exc)
    if not text.strip():
        return None, "The model returned an empty response."
    return text, None


def spec_node(state: AgenticState):
    console.print("\n[bold]SPEC[/bold]  reading the I/O contract")
    text, err = complete(fill(SPEC_PROMPT, PROBLEM=state["problem_description"]), 0.1)
    if err or not text:
        console.print(f"[yellow]Defaulting to token comparison ({err or 'empty response'}).[/yellow]")
        return {"io_contract": clean_contract(None)}
    contract = clean_contract(extract_json_object(text))
    console.print(f"output comparison: {contract['output_mode']}")
    return {"io_contract": contract}


def test_generator_node(state: AgenticState):
    console.print("\n[bold]INPUTS[/bold]  drafting public and held-out stdin")
    prompt = fill(
        GEN_PROMPT,
        PROBLEM=state["problem_description"],
        CONTRACT=format_contract(state.get("io_contract")),
    )
    text, err = complete(prompt, 0.3)
    if err or not text:
        console.print(f"[red]Input draft failed: {err}[/red]")
        return {
            "candidate_public": [],
            "candidate_hidden": [],
            "draft_public_count": 0,
            "draft_hidden_count": 0,
            "generator_error": err or "The input generator returned an empty response.",
        }
    data = extract_json_object(text) or {}
    public, hidden = collect_inputs(data.get("public_inputs"), data.get("hidden_inputs"))
    console.print(f"drafted {len(public)} public, {len(hidden)} held-out")
    note = None if public else "The input generator returned no usable public inputs."
    return {
        "candidate_public": public,
        "candidate_hidden": hidden,
        "draft_public_count": len(public),
        "draft_hidden_count": len(hidden),
        "generator_error": note,
    }


def oracle_node(state: AgenticState):
    console.print("\n[bold]ORACLES[/bold]  keeping a case only when both agree")
    public_inputs = list(state.get("candidate_public") or [])
    hidden_inputs = list(state.get("candidate_hidden") or [])
    if not public_inputs:
        return {
            "public_tests": [],
            "hidden_tests": [],
            "unverifiable": [],
            "oracle_sources": [],
            "execution_status": "no_tests",
            "execution_logs": state.get("generator_error") or "No public inputs to grade.",
        }
    contract_text = format_contract(state.get("io_contract"))
    problem = state["problem_description"]
    text_a, err_a = complete(fill(ORACLE_A, PROBLEM=problem, CONTRACT=contract_text), 0.1)
    text_b, err_b = complete(fill(ORACLE_B, PROBLEM=problem, CONTRACT=contract_text), 0.4)
    if err_a or err_b or not text_a or not text_b:
        return {
            "public_tests": [],
            "hidden_tests": [],
            "oracle_sources": [],
            "execution_status": "api_error",
            "execution_logs": err_a or err_b or "An oracle response was empty.",
        }
    code_a = extract_python(text_a)
    code_b = extract_python(text_b)
    if "def oracle" not in code_a or "def oracle" not in code_b:
        return {
            "public_tests": [],
            "hidden_tests": [],
            "oracle_sources": [code_a, code_b],
            "execution_status": "no_tests",
            "execution_logs": "An oracle did not return a function named oracle.",
        }
    try:
        oracle_a, oracle_b = run_oracles([code_a, code_b], public_inputs + hidden_inputs)
    except SandboxError as exc:
        return {
            "public_tests": [],
            "hidden_tests": [],
            "oracle_sources": [code_a, code_b],
            "execution_status": "sandbox_error",
            "execution_logs": str(exc),
        }
    contract = clean_contract(state.get("io_contract"))
    split = partition_oracle_results(
        public_inputs,
        hidden_inputs,
        oracle_a,
        oracle_b,
        contract["output_mode"],
        contract["numeric_tolerance"],
    )
    summary = (
        f"Agreed public tests: {len(split['public_tests'])}. "
        f"Agreed held-out tests: {len(split['hidden_tests'])}. "
        f"Dropped: {len(split['unverifiable'])}."
    )
    console.print(summary)
    shared = {
        "hidden_tests": split["hidden_tests"],
        "unverifiable": split["unverifiable"],
        "oracle_sources": [code_a, code_b],
        "public_total": len(split["public_tests"]),
        "hidden_total": len(split["hidden_tests"]),
    }
    if not split["public_tests"]:
        return {
            **shared,
            "public_tests": [],
            "execution_status": "no_tests",
            "execution_logs": "No public input survived both oracles.\n" + summary,
        }
    return {**shared, "public_tests": split["public_tests"], "execution_status": None, "execution_logs": summary}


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
    text, err = complete(prompt, 0.2)
    if err or not text:
        return {
            "iteration_count": attempt,
            "current_code": "",
            "execution_status": "api_error",
            "execution_logs": err or "The coder returned an empty response.",
        }
    code = extract_cpp(text)
    if "int main" not in code:
        return {
            "iteration_count": attempt,
            "current_code": "",
            "execution_status": "api_error",
            "execution_logs": "The coder did not return a C++ program with main.",
        }
    console.print(Panel(Syntax(code, "cpp", theme="monokai", line_numbers=True), title=f"Attempt {attempt}"))
    return {"current_code": code, "iteration_count": attempt, "execution_status": None}


def _sanitizer_details(tests: list[dict], runs: list[dict]) -> str:
    parts = []
    for index, (test, run) in enumerate(zip(tests, runs), start=1):
        stderr = run.get("stderr") or ""
        tripped = run.get("status") != "success" or "Sanitizer" in stderr or "runtime error:" in stderr
        if not tripped:
            continue
        parts.append(f"Case {index}\nInput:\n{str(test.get('input', ''))[:800]}\n{stderr[:1500]}")
    return "\n".join(parts)[:4000] or "The sanitizer reported a failure."


def executor_node(state: AgenticState):
    console.print("\n[bold]SANDBOX[/bold]  compile once, run every public case")
    code = state.get("current_code") or ""
    public = list(state.get("public_tests") or [])
    hidden = list(state.get("hidden_tests") or [])
    contract = clean_contract(state.get("io_contract"))
    mode = contract["output_mode"]
    tolerance = contract["numeric_tolerance"]
    outcome = {
        "public_passed": 0,
        "public_total": len(public),
        "hidden_passed": 0,
        "hidden_total": len(hidden),
        "hidden_scored": False,
        "hidden_logs": "",
        "sanitizer": "skipped",
    }
    if "int main" not in code:
        return {**outcome, "execution_status": "compilation_error", "execution_logs": "The coder returned no C++ program."}
    try:
        with Sandbox(code) as sandbox:
            compiled = sandbox.compile()
            if not compiled["ok"]:
                status = "timeout" if compiled["status"] == "timeout" else "compilation_error"
                console.print(f"[red]{status}[/red]")
                return {**outcome, "execution_status": status, "execution_logs": compiled["log"]}
            graded = grade_cases(
                public,
                sandbox.run_all([test["input"] for test in public]),
                mode,
                tolerance,
                "Public tests",
            )
            outcome["public_passed"] = graded["passed"]
            outcome["public_total"] = graded["total"]
            if graded["status"] != "success":
                console.print(f"[red]{graded['status']} ({graded['passed']}/{graded['total']})[/red]")
                return {**outcome, "execution_status": graded["status"], "execution_logs": graded["log"]}

            san_note = ""
            san = sandbox.compile(sanitizer=True)
            if not san["ok"]:
                outcome["sanitizer"] = "unavailable"
                san_note = "\n\nSanitizer build was unavailable and was not used for repair:\n" + (san["log"] or "")[:1500]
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
            else:
                outcome["hidden_logs"] = "No held-out input had both oracles agree."
            outcome["hidden_scored"] = True
            status = final_status(
                "success",
                outcome["sanitizer"],
                outcome["hidden_passed"],
                outcome["hidden_total"],
                True,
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


def critic_node(state: AgenticState):
    console.print("\n[bold]CRITIC[/bold]  public failure log only")
    prompt = build_critic_prompt(
        state.get("problem_description") or "",
        state.get("current_code") or "",
        state.get("execution_logs") or "",
    )
    text, err = complete(prompt, 0.2)
    feedback = (text or err or "The critic returned an empty response.").strip()[:4000]
    console.print(Panel(Markdown(feedback), title="Critic", border_style="red"))
    return {"critic_feedback": feedback}
