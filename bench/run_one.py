import argparse
import os
import re
import time
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from platform import python_version

from bench.common import ARMS, DATA, MODEL, finished_record, read_json, write_json
from bench.compare import decimal_token
from bench.llm import InfraError, Recorder
from docker_sandbox import Sandbox, SandboxError, image_name
from grading import MAX_ATTEMPTS, grade_cases
from parsing import extract_cpp, has_main
from state import initial_state

CONTRACT = "\nContract:\n<<CONTRACT>>\n\n"
CRITIC = "\nCritic:\n<<FEEDBACK>>\n\n"
PLACEHOLDER = re.compile(r"<<([A-Z]+)>>")


def prompt(template, *, repair=False, **parts):
    sections = (CONTRACT, CRITIC) if repair else (CONTRACT,)
    for section in sections:
        assert template.count(section) == 1, f"Missing or repeated prompt section: {section!r}"
        template = template.replace(section, "\n", 1)
    return PLACEHOLDER.sub(lambda match: parts[match[1]], template)


def sample_result(code, samples):
    tests = [{"input": row["input"], "expected": row["output"]} for row in samples]
    mode = "numeric" if any(decimal_token(token) for row in samples for token in row["output"].split()) else "tokens"
    with Sandbox(code) as sandbox:
        compiled = sandbox.compile()
        if not compiled["ok"]:
            result = {"status": compiled["status"], "passed": 0, "total": len(tests), "log": compiled["log"]}
        else:
            result = grade_cases(tests, sandbox.run_all([row["input"] for row in tests]), mode, 1e-6, "Samples")
    if result["status"] == "sandbox_error":
        raise SandboxError(result["log"])
    return result


def add_attempt(row, code):
    attempt = {"index": len(row["attempts"]) + 1, "code": code, "result": None}
    row["attempts"].append(attempt)
    return attempt


def program(text):
    code = extract_cpp(text or "")
    return code if has_main(code) else ""


def baseline(row, visible, nodes, complete, prior=None):
    statement = visible["statement"]
    if prior is None:
        reply, error = complete(prompt(nodes.CODER_PROMPT, PROBLEM=statement), 0.2)
        attempt = add_attempt(row, program(reply))
        if attempt["code"]:
            attempt["result"] = sample_result(attempt["code"], visible["samples"])
        else:
            attempt["result"] = {"status": "no_program", "log": error or "Missing int main"}
    else:
        attempt = add_attempt(row, prior["final_code"])
        row["reused_from_A"] = True
        attempt["result"] = prior["attempts"][0]["result"]
        while attempt["code"]:
            if attempt["result"] is None:
                attempt["result"] = sample_result(attempt["code"], visible["samples"])
            result = attempt["result"]
            if result["status"] == "success" or attempt["index"] == MAX_ATTEMPTS:
                break
            repair = prompt(
                nodes.CODER_REPAIR, repair=True, PROBLEM=statement,
                CODE=attempt["code"], LOGS=result["log"],
            )
            reply, error = complete(repair, 0.2)
            attempt = add_attempt(row, program(reply))
            if not attempt["code"]:
                attempt["result"] = {"status": "no_program", "log": error or "Missing int main"}
    row.update(final_code=attempt["code"], outcome="program" if attempt["code"] else "no_program")


def map_pipeline(state, status_node):
    status = state.get("execution_status")
    if status == "sandbox_error" or (status == "api_error" and state.get("stop_reason") == "provider_error"):
        return {"outcome": "infra_error", "infra_error": state.get("execution_logs")}
    if status == "api_error":
        if status_node == "oracles":
            return {"outcome": "no_tests", "no_tests_reason": "oracle_empty_reply"}
        return {"outcome": "no_program"}
    if status == "no_tests":
        if not state.get("candidate_public"):
            reason = "generator_no_inputs"
        elif any("def oracle" not in source for source in state.get("oracle_sources", [])):
            reason = "oracle_missing_function"
        elif any(
            case["split"] == "public" and case["reason"] == "disagreement"
            for case in state.get("unverifiable", [])
        ):
            reason = "disagreement"
        else:
            reason = "oracle_error"
        return {"outcome": "no_tests", "no_tests_reason": reason}
    code = state.get("current_code") or ""
    return {"outcome": "program", "final_code": code} if has_main(code) else {"outcome": "no_program"}


def pipeline(row, statement, app):
    state = initial_state(statement)
    row.update(updates=[], final_state=state)
    status_node = None
    for chunk in app.stream(state.copy(), stream_mode="updates"):
        for node, update in chunk.items():
            row["updates"].append({"node": node, "update": update})
            state.update(update)
            if "execution_status" in update:
                status_node = node
            if node == "coder":
                add_attempt(row, update.get("current_code") or "")
                if update.get("execution_status"):
                    row["attempts"][-1]["result"] = {
                        "status": update["execution_status"], "log": update["execution_logs"],
                    }
            if node == "executor":
                row["attempts"][-1]["result"] = update
    row.update(map_pipeline(state, status_node))


def versions():
    result = {"python": python_version(), "vllm_expected": "0.11.0", "sandbox_image": image_name()}
    for package in ("openai", "langgraph", "groq"):
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            result[package] = None
    return result


def run(arm, problem_id, out):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", problem_id):
        raise SystemExit(f"Invalid problem ID: {problem_id!r}")
    prior = finished_record(out, "A", problem_id) if arm == "B" else None
    if arm == "B" and prior is None:
        raise SystemExit(f"B requires the finished A record at {out / 'A' / (problem_id + '.json')}")
    visible = read_json(DATA / "visible" / f"{problem_id}.json")
    started = datetime.now(timezone.utc)
    start = time.monotonic()
    row = {
        "arm": arm, "id": problem_id, "final_code": "", "attempts": [], "calls": [],
        "start_time_utc": started.isoformat(), "model": MODEL, "versions": versions(),
    }
    try:
        if arm == "B" and prior["outcome"] != "program":
            row.update(outcome="no_program", reused_from_A=True, attempts=prior["attempts"])
        else:
            if not os.environ.get("GROQ_API_KEY"):
                os.environ["GROQ_API_KEY"] = "benchmark"
            os.environ["GROQ_MODEL"] = MODEL
            import agent_nodes

            recorder = None
            original = agent_nodes._client

            def install():
                nonlocal recorder
                if recorder is None:
                    recorder = Recorder(arm, problem_id)
                    row["calls"] = recorder.calls
                    agent_nodes._client = recorder

            def complete(text, temperature):
                install()
                try:
                    return agent_nodes.complete(text, temperature)
                finally:
                    if recorder.calls:
                        recorder.calls[-1]["node"] = "coder"

            try:
                if arm in ("C", "D"):
                    from graph import app
                    install()
                    pipeline(row, visible["statement"], app)
                else:
                    baseline(row, visible, agent_nodes, complete, prior)
                if recorder and recorder.infra_error:
                    raise InfraError(recorder.infra_error)
            finally:
                agent_nodes._client = original
    except (InfraError, SandboxError) as exc:
        row.update(outcome="infra_error", infra_error=str(exc))
    row["wall_seconds"] = time.monotonic() - start
    if row["outcome"] == "infra_error":
        stamp = started.strftime("%Y%m%dT%H%M%S.%fZ")
        write_json(out / "infra" / f"{arm}_{problem_id}_{stamp}.json", row)
    else:
        write_json(out / arm / f"{problem_id}.json", row)
    return row["outcome"]


def main():
    parser = argparse.ArgumentParser(description="Generate one benchmark result")
    parser.add_argument("--arm", required=True, choices=ARMS)
    parser.add_argument("--id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.arm != "D":
        parser.error("Arms A, B and C run from the version 1 folder. Use bench.generate.")
    return 2 if run(args.arm, args.id, args.out) == "infra_error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
