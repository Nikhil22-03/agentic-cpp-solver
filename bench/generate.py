import argparse
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

from bench.common import ARMS, ROOT, SEED, SPLITS, V1, finished_record, problems


V1_COMMIT = "a496ffe"


def check_v1():
    """Arms A, B and C must be exactly the code version 1 was measured with."""
    paths = ["*.py", "bench/*.py", "Dockerfile", ":!bench/analyze.py"]
    diff = subprocess.run(["git", "-C", str(V1), "diff", "--quiet", V1_COMMIT, "--", *paths])
    if diff.returncode:
        raise SystemExit(f"{V1} differs from {V1_COMMIT}")


def plan(rows, arms, out):
    rng = random.Random(SEED)
    ids = sorted(row["id"] for row in rows)
    rng.shuffle(ids)
    done = {
        (arm, problem_id) for problem_id in ids for arm in set(arms) | {"A"}
        if finished_record(out, arm, problem_id) is not None
    }
    ordered = [(arm, problem_id) for problem_id in ids for arm in rng.sample(arms, len(arms))]
    return ordered, [job for job in ordered if job not in done], done


def next_ready(pending, done):
    for index, (arm, problem_id) in enumerate(pending):
        if arm != "B" or ("A", problem_id) in done:
            return pending.pop(index)
    return None


def launch(out, arm, problem_id):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    log = out / "logs" / f"{arm}_{problem_id}_{stamp}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8", newline="\n") as handle:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "bench.run_one", "--arm", arm,
             "--id", problem_id, "--out", str(out)],
            cwd=ROOT.parent if arm == "D" else V1,
            stdout=handle, stderr=subprocess.STDOUT,
        )
    return proc.returncode, log, time.monotonic()


def generate(out, rows, arms, workers):
    ordered, pending, done = plan(rows, arms, out)
    count = len(pending)
    start = time.monotonic()
    active = {}
    infra = Counter()
    completed = streak = 0
    stop = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while active or (pending and not stop):
            while not stop and len(active) < workers:
                job = next_ready(pending, done)
                if job is None:
                    break
                active[pool.submit(launch, out, *job)] = job
            if not active:
                break
            ready, _ = wait(active, return_when=FIRST_COMPLETED)
            results = sorted(((future, future.result()) for future in ready), key=lambda item: item[1][2])
            for future, (code, log, _) in results:
                job = active.pop(future)
                completed += 1
                if code == 0 and finished_record(out, *job):
                    done.add(job)
                    streak = 0
                    status = "finished"
                elif code == 2:
                    streak += 1
                    infra[job[0]] += 1
                    status = f"infra error ({log})"
                    if streak == 5 and not stop:
                        print("Five consecutive infrastructure errors. Pausing new launches.", flush=True)
                        stop = True
                else:
                    status = f"worker exit {code} ({log})"
                    stop = True
                eta = round((time.monotonic() - start) * (count - completed) / completed)
                print(f"{completed}/{count} {job[0]}/{job[1]} {status} | ETA {eta}s", flush=True)

    unfinished = 0
    for arm in arms:
        missing = sorted(problem_id for candidate, problem_id in ordered if candidate == arm and (arm, problem_id) not in done)
        unfinished += len(missing)
        print(f"{arm}: {len(rows) - len(missing)}/{len(rows)} finished, {infra[arm]} infra errors this run")
        if missing:
            print(f"  Missing: {', '.join(missing)}")
        if arm == "B":
            blocked = [problem_id for problem_id in missing if ("A", problem_id) not in done]
            if blocked:
                print(f"  Awaiting A: {', '.join(blocked)}")
    return unfinished == 0


def main():
    parser = argparse.ArgumentParser(description="Generate benchmark records")
    parser.add_argument("--split", required=True, choices=SPLITS)
    parser.add_argument("--arms", default="A,B,C,D")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    arms = args.arms.split(",")
    if any(arm not in ARMS for arm in arms) or len(arms) != len(set(arms)) or args.workers < 1:
        parser.error("--arms must list distinct members of A,B,C,D and --workers must be positive")
    out = (args.out or ROOT / "raw" / args.split).resolve()
    check_v1()
    return 0 if generate(out, problems(args.split), arms, args.workers) else 1


if __name__ == "__main__":
    raise SystemExit(main())
