import math
import re
from itertools import combinations


INTEGER = re.compile(r"[+-]?\d{1,4000}")
OUTPUT_MODES = ("exact", "tokens", "numeric", "unordered_lines")
MAX_ATTEMPTS = 3
REPAIR_STATUSES = frozenset(
    {"compilation_error", "runtime_error", "timeout", "test_failed", "sanitizer_error", "output_limit"}
)
TEST_SOURCES = {"sample": "from the problem statement", "oracles": "agreed by two oracles"}


def normalize_stdin(raw: str) -> str:
    """Return stdin text with a trailing newline.

    Unescape literal \\n only when the whole input is one line. A real
    multiline input can legally contain a backslash followed by n.
    """
    text = str(raw).replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in text and "\\n" in text:
        text = text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
    if text and not text.endswith("\n"):
        text += "\n"
    return text


def clean_contract(data: dict | None) -> dict:
    data = data or {}
    mode = data.get("output_mode", "tokens")
    if mode not in OUTPUT_MODES:
        mode = "tokens"
    try:
        tolerance = float(data.get("numeric_tolerance", 1e-4))
    except (TypeError, ValueError, OverflowError):
        tolerance = 1e-4
    if not math.isfinite(tolerance) or tolerance < 0:
        tolerance = 1e-4
    return {
        "output_mode": mode,
        "numeric_tolerance": tolerance,
        "input_notes": str(data.get("input_notes") or "").strip(),
        "constraints": str(data.get("constraints") or "").strip(),
    }


def format_contract(contract: dict | None) -> str:
    cleaned = clean_contract(contract)
    lines = [f"Output comparison: {cleaned['output_mode']}"]
    if cleaned["output_mode"] == "numeric":
        lines.append(f"Numeric tolerance: {cleaned['numeric_tolerance']}")
    lines.append(f"Input format: {cleaned['input_notes'] or 'Follow the problem statement.'}")
    lines.append(f"Constraints: {cleaned['constraints'] or 'Not specified.'}")
    return "\n".join(lines)


def _coerce_input(item) -> str | None:
    if isinstance(item, str):
        return item
    if isinstance(item, dict) and isinstance(item.get("input"), str):
        return item["input"]
    return None


def collect_inputs(public_items, hidden_items, limit: int = 4) -> tuple[list[str], list[str]]:
    def normalize_many(items) -> list[str]:
        found = []
        if not isinstance(items, list):
            return found
        for item in items:
            raw = _coerce_input(item)
            if raw is None:
                continue
            text = normalize_stdin(raw)
            if text.strip():
                found.append(text)
        return found

    public = []
    seen = set()
    for text in normalize_many(public_items):
        if text in seen:
            continue
        seen.add(text)
        public.append(text)
        if len(public) >= limit:
            break
    hidden = []
    for text in normalize_many(hidden_items):
        if text in seen:
            continue
        seen.add(text)
        hidden.append(text)
        if len(hidden) >= limit:
            break
    return public, hidden


def compare_output(actual: str, expected: str, mode: str = "tokens", tolerance: float = 1e-4) -> bool:
    actual_text = str(actual).replace("\r\n", "\n").replace("\r", "\n")
    expected_text = str(expected).replace("\r\n", "\n").replace("\r", "\n")
    if mode not in OUTPUT_MODES:
        mode = "tokens"
    if mode == "exact":
        return _exact_lines(actual_text) == _exact_lines(expected_text)
    if mode == "unordered_lines":
        return sorted(_exact_lines(actual_text)) == sorted(_exact_lines(expected_text))
    if mode == "numeric":
        return _numeric_tokens(actual_text, expected_text, tolerance)
    return actual_text.split() == expected_text.split()


def _exact_lines(text: str) -> list[str]:
    lines = [line.rstrip() for line in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _numeric_tokens(actual: str, expected: str, tolerance: float) -> bool:
    actual_tokens = actual.split()
    expected_tokens = expected.split()
    if len(actual_tokens) != len(expected_tokens):
        return False
    for got, want in zip(actual_tokens, expected_tokens):
        if got == want:
            continue
        if INTEGER.fullmatch(got) and INTEGER.fullmatch(want):
            if int(got) != int(want):
                return False
            continue
        try:
            a, b = float(got), float(want)
        except ValueError:
            return False
        if not (math.isfinite(a) and math.isfinite(b) and abs(a - b) <= tolerance * max(1, abs(b))):
            return False
    return True


def _clip(text: str, limit: int = 800) -> str:
    text = str(text or "")
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


def grade_cases(tests: list[dict], runs: list[dict], mode: str, tolerance: float, label: str) -> dict:
    if len(tests) != len(runs):
        return {
            "status": "sandbox_error",
            "passed": 0,
            "samples_passed": 0,
            "total": len(tests),
            "log": f"{label}: sandbox returned {len(runs)} results for {len(tests)} cases.",
        }
    rows = []
    passed = 0
    samples_passed = 0
    for index, (test, run) in enumerate(zip(tests, runs), start=1):
        run_status = run.get("status") or "runtime_error"
        actual = run.get("stdout") or ""
        if run_status == "success" and compare_output(actual, test.get("expected", ""), mode, tolerance):
            passed += 1
            samples_passed += test.get("source") == "sample"
            rows.append({"index": index, "ok": True, "status": "passed"})
            continue
        status = run_status if run_status != "success" else "wrong_answer"
        rows.append(
            {
                "index": index,
                "ok": False,
                "status": status,
                "input": test.get("input", ""),
                "expected": test.get("expected", ""),
                "actual": actual,
                "stderr": run.get("stderr") or "",
                "source": TEST_SOURCES.get(test.get("source")),
            }
        )
    bad = [row for row in rows if not row["ok"]]
    if not bad:
        status = "success"
    else:
        kinds = {row["status"] for row in bad}
        if kinds == {"timeout"}:
            status = "timeout"
        elif kinds == {"runtime_error"}:
            status = "runtime_error"
        elif kinds == {"output_limit"}:
            status = "output_limit"
        else:
            status = "test_failed"
    return {
        "status": status,
        "passed": passed,
        "samples_passed": samples_passed,
        "total": len(tests),
        "log": _render_grade(label, passed, len(tests), bad),
    }


def _render_grade(label: str, passed: int, total: int, failures: list[dict]) -> str:
    lines = [f"{label}: {passed}/{total} passed."]
    for row in failures:
        lines.append("")
        source = f", {row['source']}" if row.get("source") else ""
        lines.append(f"Test {row['index']} ({row['status']}{source})")
        lines.append("Input:")
        lines.append(_clip(row.get("input", "")))
        lines.append("Expected:")
        lines.append(_clip(row.get("expected", "")))
        if row.get("actual"):
            lines.append("Got:")
            lines.append(_clip(row.get("actual", "")))
        if row.get("stderr"):
            lines.append("Stderr:")
            lines.append(_clip(row["stderr"]))
    return _clip("\n".join(lines), 6000)


def partition_oracle_results(
    public_inputs: list[str],
    hidden_inputs: list[str],
    oracle_a: list[dict],
    oracle_b: list[dict],
    mode: str,
    tolerance: float,
    *,
    oracle_c: list[dict] | None = None,
) -> dict:
    results = [oracle_a, oracle_b]
    if oracle_c is not None:
        results.append(oracle_c)

    def take(inputs: list[str], offset: int, split: str):
        agreed = []
        dropped = []
        for index, test_input in enumerate(inputs, start=offset):
            rows = [result[index] if index < len(result) else {} for result in results]
            outputs = [str(row.get("output", "")) for row in rows if row.get("ok")]
            match = next(
                (first for first, second in combinations(outputs, 2)
                 if compare_output(second, first, mode, tolerance)),
                None,
            )
            if match is not None:
                agreed.append({"input": test_input, "expected": match.rstrip()})
            elif len(outputs) < 2:
                error = next((row["error"] for row in rows if row.get("error")), "missing oracle result")
                dropped.append(
                    {
                        "split": split,
                        "input": test_input,
                        "reason": "oracle_error",
                        "detail": _clip(error, 300),
                    }
                )
            else:
                dropped.append(
                    {
                        "split": split,
                        "input": test_input,
                        "reason": "disagreement",
                        "oracle_a": _clip(outputs[0], 300),
                        "oracle_b": _clip(outputs[1], 300),
                    }
                )
        return agreed, dropped

    agreed_public, dropped_public = take(public_inputs, 0, "public")
    agreed_hidden, dropped_hidden = take(hidden_inputs, len(public_inputs), "hidden")
    return {
        "public_tests": agreed_public,
        "hidden_tests": agreed_hidden,
        "unverifiable": dropped_public + dropped_hidden,
    }


def sanitizer_result(run: dict) -> str:
    stderr = run.get("stderr") or ""
    if run.get("status") == "timeout" or run.get("killed") or stderr.startswith("Killed: probably out of memory"):
        return "inconclusive"
    if any(marker in stderr for marker in ("AddressSanitizer:", "UndefinedBehaviorSanitizer:", "runtime error:")):
        return "failed"
    if run.get("status") == "output_limit":
        return "inconclusive"
    return "passed" if run.get("status") == "success" else "failed"


def sanitizer_tripped(runs: list[dict]) -> bool:
    return any(sanitizer_result(run) == "failed" for run in runs)


def final_status(
    public_status: str,
    sanitizer: str,
    hidden_passed: int,
    hidden_total: int,
    hidden_scored: bool,
) -> str:
    if public_status != "success":
        return public_status
    if sanitizer == "failed":
        return "sanitizer_error"
    if not hidden_total:
        return "public_only"
    if not hidden_scored or hidden_passed != hidden_total:
        return "hidden_mismatch"
    return "success"


def should_repair(status: str, attempt: int, max_attempts: int = MAX_ATTEMPTS) -> bool:
    if attempt >= max_attempts:
        return False
    return status in REPAIR_STATUSES


def build_critic_prompt(problem: str, code: str, logs: str) -> str:
    return (
        "A C++17 program failed the public tests. "
        "You do not have the held-out tests. Do not invent extra cases.\n"
        "Explain the failure in a few sentences and name the specific change to make.\n"
        "If an expected output conflicts with the problem statement, say the public test may be wrong.\n\n"
        f"Problem:\n{problem}\n\n"
        f"Code:\n{code}\n\n"
        f"Public failure report:\n{logs}"
    )


def headline(state: dict) -> str:
    status = state.get("execution_status") or "unknown"
    public = f"{state.get('public_passed', 0)}/{state.get('public_total', 0)} public"
    if not state.get("hidden_scored"):
        held = "held-out not scored"
    elif not state.get("hidden_total"):
        held = "held-out n/a"
    else:
        held = f"{state.get('hidden_passed', 0)}/{state.get('hidden_total')} held-out"
    sanitizer = state.get("sanitizer") or "n/a"
    attempts = state.get("iteration_count") or 0
    if status == "success":
        lead = "Passed public tests and held-out tests."
    elif status == "public_only":
        lead = "Passed public tests. No agreed held-out tests to score."
    elif status == "hidden_mismatch":
        lead = "Passed public tests. Failed held-out tests the repair loop never saw."
    elif status == "no_tests":
        lead = "No statement samples or agreed public tests. Nothing was graded."
    elif status == "no_program":
        lead = "The coder returned no usable program."
    elif status == "api_error":
        lead = "The model call failed."
    elif status == "sandbox_error":
        lead = "The Docker sandbox could not run."
    elif status == "sanitizer_error":
        lead = "Public tests passed, then the sanitizer run failed."
    elif status == "compilation_error":
        lead = "The program did not compile."
    elif status == "runtime_error":
        lead = "The program crashed on public tests."
    elif status == "timeout":
        lead = "Compilation or public tests timed out."
    elif status == "output_limit":
        lead = "The program exceeded the public test output limit."
    elif status == "test_failed":
        lead = "Some public tests failed."
    else:
        lead = f"Stopped with status {status}."
    best = state.get("best_attempt")
    attempt_info = f"selected attempt {best} of {len(state.get('attempts') or [])}" if best else f"attempts {attempts}"
    return f"{lead} {public}, {held}, sanitizer {sanitizer}, {attempt_info}."
