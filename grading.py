OUTPUT_MODES = ("exact", "tokens", "numeric", "unordered_lines")
MAX_ATTEMPTS = 3
REPAIR_STATUSES = frozenset(
    {"compilation_error", "runtime_error", "timeout", "test_failed", "sanitizer_error"}
)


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
    except (TypeError, ValueError):
        tolerance = 1e-4
    if tolerance < 0:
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
    actual_text = str(actual).replace("\r\n", "\n").replace("\r", "\n").strip()
    expected_text = str(expected).replace("\r\n", "\n").replace("\r", "\n").strip()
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
    if not text:
        return []
    return [line.rstrip() for line in text.split("\n")]


def _numeric_tokens(actual: str, expected: str, tolerance: float) -> bool:
    actual_tokens = actual.split()
    expected_tokens = expected.split()
    if len(actual_tokens) != len(expected_tokens):
        return False
    for got, want in zip(actual_tokens, expected_tokens):
        try:
            if abs(float(got) - float(want)) > tolerance:
                return False
        except ValueError:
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
            "total": len(tests),
            "log": f"{label}: sandbox returned {len(runs)} results for {len(tests)} cases.",
        }
    rows = []
    passed = 0
    for index, (test, run) in enumerate(zip(tests, runs), start=1):
        run_status = run.get("status") or "runtime_error"
        actual = run.get("stdout") or ""
        if run_status == "success" and compare_output(actual, test.get("expected", ""), mode, tolerance):
            passed += 1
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
        else:
            status = "test_failed"
    return {
        "status": status,
        "passed": passed,
        "total": len(tests),
        "log": _render_grade(label, passed, len(tests), bad),
    }


def _render_grade(label: str, passed: int, total: int, failures: list[dict]) -> str:
    lines = [f"{label}: {passed}/{total} passed."]
    for row in failures:
        lines.append("")
        lines.append(f"Test {row['index']} ({row['status']})")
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
    text = "\n".join(lines)
    if len(text) <= 6000:
        return text
    return text[:6000] + "\n...[truncated]"


def partition_oracle_results(
    public_inputs: list[str],
    hidden_inputs: list[str],
    oracle_a: list[dict],
    oracle_b: list[dict],
    mode: str,
    tolerance: float,
) -> dict:
    def align(results: list[dict], count: int) -> list[dict]:
        rows = []
        for index in range(count):
            if index < len(results) and isinstance(results[index], dict):
                rows.append(results[index])
            else:
                rows.append({"ok": False, "error": "missing oracle result"})
        return rows

    def take(inputs: list[str], left: list[dict], right: list[dict], split: str):
        agreed = []
        dropped = []
        for test_input, first, second in zip(inputs, left, right):
            if not first.get("ok") or not second.get("ok"):
                error = first.get("error") if not first.get("ok") else second.get("error")
                dropped.append(
                    {
                        "split": split,
                        "input": test_input,
                        "reason": "oracle_error",
                        "detail": _clip(error or "oracle failed", 300),
                    }
                )
                continue
            output_a = str(first.get("output", ""))
            output_b = str(second.get("output", ""))
            if not compare_output(output_a, output_b, mode, tolerance):
                dropped.append(
                    {
                        "split": split,
                        "input": test_input,
                        "reason": "disagreement",
                        "oracle_a": _clip(output_a, 300),
                        "oracle_b": _clip(output_b, 300),
                    }
                )
                continue
            agreed.append({"input": test_input, "expected": output_a.strip()})
        return agreed, dropped

    public_count = len(public_inputs)
    agreed_public, dropped_public = take(
        public_inputs,
        align(oracle_a, public_count),
        align(oracle_b, public_count),
        "public",
    )
    hidden_start = public_count
    agreed_hidden, dropped_hidden = take(
        hidden_inputs,
        align(oracle_a[hidden_start:], len(hidden_inputs)),
        align(oracle_b[hidden_start:], len(hidden_inputs)),
        "hidden",
    )
    return {
        "public_tests": agreed_public,
        "hidden_tests": agreed_hidden,
        "unverifiable": dropped_public + dropped_hidden,
    }


def sanitizer_tripped(runs: list[dict]) -> bool:
    for run in runs:
        stderr = run.get("stderr") or ""
        if run.get("status") != "success":
            return True
        if "AddressSanitizer" in stderr or "UndefinedBehaviorSanitizer" in stderr or "runtime error:" in stderr:
            return True
    return False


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
    if hidden_scored and hidden_total and hidden_passed < hidden_total:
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
    if status == "success" and state.get("hidden_scored") and state.get("hidden_total"):
        lead = "Passed public tests and held-out tests."
    elif status == "success":
        lead = "Passed public tests. No agreed held-out tests to score."
    elif status == "hidden_mismatch":
        lead = "Passed public tests. Failed held-out tests the repair loop never saw."
    elif status == "no_tests":
        lead = "No public test had both oracles agree. Nothing was graded."
    elif status == "api_error":
        lead = "The model call failed."
    elif status == "sandbox_error":
        lead = "The Docker sandbox could not run."
    elif status == "sanitizer_error":
        lead = "Public tests passed, then the sanitizer build failed."
    else:
        lead = f"Stopped with status {status}."
    return f"{lead} {public}, {held}, sanitizer {sanitizer}, attempts {attempts}."
