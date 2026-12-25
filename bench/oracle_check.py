import argparse
from collections import Counter
from itertools import combinations
from pathlib import Path

from bench.common import ARMS, SPLITS, digest, json_text, problems, read_json, write_json
from bench.compare import compare_output
from bench.grade import compiled_program, official_tests, require_records
from bench.stats import problem_ratio_interval
from docker_sandbox import SandboxError, run_oracles
from grading import clean_contract, compare_output as compare_contract


def reference(out, problem_id, records):
    for arm in ARMS:
        record = records[arm, problem_id]
        if record["outcome"] != "program":
            continue
        path = out / "grades" / f"{arm}_{problem_id}.json"
        if not path.exists():
            raise SystemExit(f"Missing grade {path}. Run bench.grade first.")
        grade = read_json(path)
        if grade["record_sha256"] != digest(json_text(record)):
            raise SystemExit(f"Stale grade {path}. Run bench.grade again.")
        if grade["final"]["verdict"] == "solved":
            return arm, record["final_code"]
    return None, None


def generated_check(state, code, contract):
    counts = Counter()
    tests = (state.get("public_tests") or []) + (state.get("hidden_tests") or [])
    tests = [test for test in tests if test.get("source") != "sample"]  # samples are not oracle answers
    if not code or not tests:
        return counts
    with compiled_program(code) as (session, log):
        if session is None:
            raise SandboxError(f"Previously solved reference did not compile: {log}")
        for test in tests:
            status, output = session.execute(test["input"])
            if status != "success":
                counts["reference_failure"] += 1
            elif compare_contract(output, test["expected"], *contract):
                counts["correct"] += 1
            else:
                counts["incorrect"] += 1
    return counts


def official_check(state, tests, contract):
    counts = Counter()
    sources = state.get("oracle_sources") or []
    chosen = [row for row in tests if not row["sample"] and len(row["input"]) <= 300][:10]
    if len(sources) < 2 or any("def oracle" not in source for source in sources) or not chosen:
        return counts
    results = run_oracles(sources, [row["input"] for row in chosen])
    for index, row in enumerate(chosen):
        answers = [result[index]["output"] for result in results if result[index]["ok"]]
        agreed = next((a for a, b in combinations(answers, 2) if compare_contract(b, a, *contract)), None)
        if len(answers) < 2:
            counts["oracle_error"] += 1
        elif agreed is None:
            counts["disagreement"] += 1
        else:
            counts["correct" if compare_output(agreed, row["output"]) else "incorrect"] += 1
    return counts


def totals(rows, key):
    total = Counter()
    counts = []
    for row in rows:
        current = Counter(row[key])
        if current:
            total.update(current)
            counts.append((current["incorrect"], current["correct"] + current["incorrect"]))
    compared = total["correct"] + total["incorrect"]
    return {
        "problems_checked": len(counts), "cases_checked": sum(total.values()),
        "cases_compared": compared, "counts": total,
        "error_rate": total["incorrect"] / compared if compared else None,
        "95_ci": problem_ratio_interval(counts),
    }


def main():
    parser = argparse.ArgumentParser(description="Audit agreed oracle outputs")
    parser.add_argument("--in", dest="out", type=Path, required=True)
    parser.add_argument("--split", choices=SPLITS)
    args = parser.parse_args()
    rows = problems(args.split or args.out.name)
    records = require_records(args.out, rows, False)
    references = {row["id"]: reference(args.out, row["id"], records) for row in rows}
    results = []
    for problem in rows:
        problem_id = problem["id"]
        state = records["D", problem_id].get("final_state") or {}
        arm, code = references[problem_id]
        contract = clean_contract(state.get("io_contract"))
        mode = (contract["output_mode"], contract["numeric_tolerance"])
        results.append({
            "id": problem_id, "reference_arm": arm,
            "generated": generated_check(state, code, mode),
            "official": official_check(state, official_tests(problem), mode),
        })
        print(f"Checked {problem_id}", flush=True)
    write_json(args.out / "oracle_check.json", {
        "problems": results, "totals": {key: totals(results, key) for key in ("generated", "official")},
    })


if __name__ == "__main__":
    main()
