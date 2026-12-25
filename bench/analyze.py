import argparse
from collections import Counter
from pathlib import Path

from bench.common import ARMS, DIFFICULTIES, SPLITS, digest, finished_record, json_text, problems, read_json, write_json
from bench.llm import TOKEN_CAP
from bench.stats import mcnemar, paired_interval, wilson

METRICS = ("prompt_tokens", "completion_tokens", "model_seconds", "wall_seconds")


def load(out, rows):
    records, grades = {}, {}
    for problem in rows:
        problem_id = problem["id"]
        for arm in ARMS:
            key = (arm, problem_id)
            record = finished_record(out, *key)
            if record is None:
                continue
            records[key] = record
            path = out / "grades" / f"{arm}_{problem_id}.json"
            if path.exists():
                grade = read_json(path)
                if grade["record_sha256"] != digest(json_text(record)):
                    raise SystemExit(f"Stale grade {path}. Run bench.grade again.")
                grades[key] = grade
    return records, grades


def final_result(record, grade):
    if record["outcome"] != "program":
        return False
    return grade["final"]["verdict"] == "solved" if grade else None


def rate(values):
    n = len(values)
    solved = sum(values)
    return {"n": n, "solved": solved, "rate": solved / n if n else None, "95_ci": wilson(solved, n)}


def difference(rows, results, left, right):
    strata = {level: [] for level in DIFFICULTIES}
    for row in rows:
        a = results.get((left, row["id"]))
        b = results.get((right, row["id"]))
        if a is not None and b is not None:
            strata[row["difficulty"]].append(int(a) - int(b))
    paired = [value for group in strata.values() for value in group]
    wins, losses = paired.count(1), paired.count(-1)
    return {
        "n": len(paired), "left_only": wins, "right_only": losses,
        "difference": (wins - losses) / len(paired) if paired else None,
        "95_ci": paired_interval(list(strata.values())),
        "mcnemar_p": mcnemar(wins, losses) if paired else None,
    }


def costs(record, a_record):
    if record["arm"] == "B" and a_record is None:
        return dict.fromkeys(METRICS)
    related = [a_record, record] if record["arm"] == "B" else [record]
    calls = [call for row in related for call in row["calls"]]
    result = {"wall_seconds": sum(row["wall_seconds"] for row in related)}
    for metric, field in zip(METRICS[:3], ("prompt_tokens", "completion_tokens", "seconds")):
        values = [call.get(field) for call in calls]
        result[metric] = sum(values) if all(value is not None for value in values) else None
    return result


def repair_stats(record, grade, final):
    attempts = record["attempts"]
    if len(attempts) < 2:
        return None
    if final is None or (attempts[0]["code"] and not grade):
        return "unscored"
    first = bool(attempts[0]["code"] and grade["attempts"][0]["verdict"] == "solved")
    return {(False, True): "rescued", (True, False): "broken"}.get((first, final), "unchanged")


def arm_summary(arm, rows, records, grades, results):
    available = {problem_id: row for (name, problem_id), row in records.items() if name == arm}
    arm_costs = {i: costs(row, records.get(("A", i))) for i, row in available.items()}
    measures = {}
    for metric in METRICS:
        known = [row[metric] for row in arm_costs.values() if row[metric] is not None]
        measures[metric] = {"n": len(known), "total": sum(known), "mean": sum(known) / len(known) if known else None}
    graded = {i: results[arm, i] for i in available if results[arm, i] is not None}
    token_rows = [
        arm_costs[i]["prompt_tokens"] + arm_costs[i]["completion_tokens"]
        for i in graded if all(arm_costs[i][metric] is not None for metric in METRICS[:2])
    ]
    solved = sum(graded.values())
    own_calls = [call for row in available.values() for call in row["calls"]]
    cutoffs = sum(
        call.get("finish_reason") == "length"
        and (call.get("completion_tokens") is None or call["completion_tokens"] >= TOKEN_CAP)
        for call in own_calls
    )
    repairs = Counter(repair_stats(row, grades.get((arm, i)), results[arm, i]) for i, row in available.items())
    repairs.pop(None, None)
    return {
        "n_expected": len(rows), "n_generated": len(available), "n_scored": len(graded),
        "missing_records": [row["id"] for row in rows if row["id"] not in available],
        "missing_grades": [i for i in available if results[arm, i] is None],
        "outcomes": Counter(row["outcome"] for row in available.values()),
        "no_tests_reasons": Counter(
            row["no_tests_reason"] for row in available.values() if row["outcome"] == "no_tests"
        ),
        "own_replies": sum(call["finish_reason"] is not None for call in own_calls),
        "own_cutoffs": cutoffs,
        "cost": measures, "tokens_per_solved_n": len(token_rows),
        "tokens_per_solved": sum(token_rows) / solved if solved and len(token_rows) == len(graded) else None,
        "repairs": repairs,
    }


def summarize(out, rows, records, grades):
    results = {key: final_result(row, grades.get(key)) for key, row in records.items()}
    rates = {
        arm: {
            label: rate([
                results[arm, row["id"]] for row in rows
                if (label == "overall" or row["difficulty"] == label)
                and results.get((arm, row["id"])) is not None
            ])
            for label in ("overall", *DIFFICULTIES)
        }
        for arm in ARMS
    }
    differences = {
        f"{left} - {right}": difference(rows, results, left, right)
        for left, right in (("D", "A"), ("D", "B"), ("D", "C"), ("C", "A"), ("B", "A"))
    }
    by_status = {"C": {}, "D": {}}
    for (arm, problem_id), record in records.items():
        if arm not in by_status:
            continue
        state = record.get("final_state") or {}
        status = state.get("execution_status") or "unknown"
        result = results[arm, problem_id]
        verdict = "unscored" if result is None else "solved" if result else "unsolved"
        by_status[arm].setdefault(status, Counter())[verdict] += 1
    success = {arm: groups.get("success", Counter()) for arm, groups in by_status.items()}
    infra = Counter()
    ids = {row["id"] for row in rows}
    for path in (out / "infra").glob("*.json"):
        record = read_json(path)
        if record["id"] in ids:
            infra[record["arm"]] += 1
    return {
        "pass_rates": rates, "paired_differences": differences, "primary_alpha": 0.05,
        "arms": {arm: arm_summary(arm, rows, records, grades, results) for arm in ARMS},
        "status_vs_true": by_status,
        "success_precision": {
            arm: rate([True] * row["solved"] + [False] * row["unsolved"]) for arm, row in success.items()
        },
        "infra_errors": {arm: infra[arm] for arm in ARMS},
    }


def table(title, headings, rows):
    print(f"\n### {title}\n")
    print("| " + " | ".join(headings) + " |")
    print("| " + " | ".join(["---"] * len(headings)) + " |")
    for row in rows:
        print("| " + " | ".join(str(value) for value in row) + " |")


def display(summary):
    def pct(value):
        return "—" if value is None else f"{value:.2%}"

    def interval(value):
        return "—" if value is None else " to ".join(map(pct, value))

    def number(value):
        return "—" if value is None else f"{value:,.4g}"

    table("Pass rates", ("Arm", "Difficulty", "Solved", "n", "Rate", "95% Wilson CI"), [
        (arm, difficulty, row["solved"], row["n"], pct(row["rate"]), interval(row["95_ci"]))
        for arm, groups in summary["pass_rates"].items() for difficulty, row in groups.items()
    ])
    table("Paired comparisons", ("Contrast", "n", "Left only", "Right only", "Difference", "95% bootstrap CI", "Exact McNemar p"), [
        (key, row["n"], row["left_only"], row["right_only"], pct(row["difference"]),
         interval(row["95_ci"]), number(row["mcnemar_p"]))
        for key, row in summary["paired_differences"].items()
    ])
    if any(row["n"] != summary["arms"]["A"]["n_expected"] for row in summary["paired_differences"].values()):
        print("\nINCOMPLETE: some results are missing. These comparisons are not the planned analysis.")
    print("\nPrimary contrast D - A, alpha 0.05. Secondary p-values are unadjusted.")
    arms = summary["arms"]
    table("Outcomes", ("Arm", "Expected", "Generated", "Scored", "Program", "No program", "No tests", "Infra errors"), [
        (arm, row["n_expected"], row["n_generated"], row["n_scored"], row["outcomes"]["program"],
         row["outcomes"]["no_program"], row["outcomes"]["no_tests"], summary["infra_errors"][arm])
        for arm, row in arms.items()
    ])
    table("No-tests reasons", ("Arm", "Reason", "Count"), [
        (arm, reason, count) for arm, row in arms.items() for reason, count in sorted(row["no_tests_reasons"].items())
    ])
    table("Model and wall cost", ("Arm", "Metric", "n", "Total", "Mean"), [
        (arm, metric, row["n"], number(row["total"]), number(row["mean"]))
        for arm, data in arms.items() for metric, row in data["cost"].items()
    ])
    table("Tokens per solved problem and capped replies", ("Arm", "Scored runs with usage", "Tokens / solved", "Own replies", "Own cutoffs"), [
        (arm, row["tokens_per_solved_n"], number(row["tokens_per_solved"]), row["own_replies"], row["own_cutoffs"])
        for arm, row in arms.items()
    ])
    table("Internal status vs official result", ("Arm", "Status", "Solved", "Unsolved", "Unscored"), [
        (arm, status, row["solved"], row["unsolved"], row["unscored"])
        for arm, groups in summary["status_vs_true"].items() for status, row in sorted(groups.items())
    ])
    for arm, row in summary["success_precision"].items():
        print(f"\n{arm} success precision: {row['solved']}/{row['n']} ({pct(row['rate'])}).")
    repairs = [(arm, arms[arm]["repairs"]) for arm in ("B", "C", "D")]
    table("Repair results from attempt 1 to final", ("Arm", "n", "Rescued", "Broken", "Unchanged", "Unscored"), [
        (arm, sum(row.values()) - row["unscored"], row["rescued"], row["broken"], row["unchanged"], row["unscored"])
        for arm, row in repairs
    ])


def main():
    parser = argparse.ArgumentParser(description="Summarize benchmark results")
    parser.add_argument("--in", dest="out", type=Path, required=True)
    parser.add_argument("--split", choices=SPLITS)
    args = parser.parse_args()
    rows = problems(args.split or args.out.name)
    summary = summarize(args.out, rows, *load(args.out, rows))
    write_json(args.out / "summary.json", summary)
    display(summary)


if __name__ == "__main__":
    main()
