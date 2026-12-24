import argparse
import json
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Lock, Thread

from bench.common import ARMS, ROOT, digest, finished_record, json_text, problems, read_json, write_json
from bench.compare import compare_output
from docker_sandbox import SandboxError, _cleanup, image_name, run_args

LIMIT = 64 * 1024 * 1024
RUN_STATUSES = {"success", "runtime_error", "timeout"}


def require_records(out, rows, partial):
    records = {}
    missing = []
    for row in rows:
        problem_id = row["id"]
        for arm in ARMS:
            record = finished_record(out, arm, problem_id)
            if record is None:
                missing.append(f"{arm}/{problem_id}")
            else:
                records[arm, problem_id] = record
    if missing and not partial:
        raise SystemExit(f"{len(missing)} missing generation records. Complete generation or use --partial. "
                         f"First missing: {', '.join(missing[:10])}")
    if missing:
        print(f"Partial grading: {len(missing)} missing generation records.")
    return records


def official_tests(problem):
    tests = read_json(ROOT / "data" / "hidden" / f"{problem['id']}.json")
    if len(tests) != problem["num_tests"] or digest(json_text(tests)) != problem["tests_sha256"]:
        raise ValueError(f"Official tests do not match the manifest for {problem['id']}")
    return tests


class Session:
    def __init__(self, proc):
        self.proc = proc
        self.rows = Queue()
        Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            while header := self.proc.stdout.readline(100):
                status, size = header.decode("ascii").split()
                size = int(size)
                if not 0 <= size <= LIMIT:
                    raise ValueError("Payload size out of bounds")
                payload = self.proc.stdout.read(size)
                if len(payload) != size:
                    raise ValueError("Incomplete payload")
                self.rows.put((status, payload.decode("utf-8", errors="surrogateescape")))
        except (OSError, ValueError) as exc:
            self.rows.put(SandboxError(f"Invalid Docker runner response: {exc}"))
        finally:
            self.rows.put(SandboxError("Docker runner closed its output"))

    def receive(self, timeout):
        try:
            item = self.rows.get(timeout=timeout)
        except Empty as exc:
            raise SandboxError("Docker runner timed out") from exc
        if isinstance(item, SandboxError):
            raise item
        return item

    def execute(self, test_input):
        self.proc.stdin.write((json.dumps(test_input) + "\n").encode("ascii"))
        self.proc.stdin.flush()
        status, output = self.receive(30)
        if status not in RUN_STATUSES:
            raise SandboxError(f"Unexpected Docker runner status: {status}")
        return status, output


@contextmanager
def compiled_program(code):
    name = f"bench-{uuid.uuid4().hex[:16]}"
    with TemporaryDirectory() as work, TemporaryFile() as stderr:
        directory = Path(work)
        (directory / "solution.cpp").write_text(code, encoding="utf-8", newline="\n")
        runner = (ROOT / "case_runner.py").read_text(encoding="utf-8")
        (directory / "case_runner.py").write_text(runner, encoding="utf-8", newline="\n")
        args = run_args(name, work, ["python3", "case_runner.py"], image_name(), "1g")
        args.insert(2, "-i")
        args[args.index("-v") + 1] += ":ro"
        proc = None
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
            session = Session(proc)
            status, log = session.receive(100)
            if status not in {"ready", "compile_error"}:
                raise SandboxError(f"Unexpected Docker compile status: {status}")
            yield (session if status == "ready" else None), log
            proc.stdin.close()
            if proc.wait(timeout=20):
                raise SandboxError(f"Docker exited with code {proc.returncode}")
        except (SandboxError, OSError, subprocess.TimeoutExpired) as exc:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
                _cleanup([name])
            stderr.seek(0)
            detail = stderr.read(2000).decode("utf-8", errors="replace").strip()
            raise SandboxError(f"{exc}\n{detail}".strip()) from exc
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                    _cleanup([name])
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.stdout.close()


def grade_code(code, tests):
    verdict = "solved"
    first = None
    passed = run = failures = 0
    with compiled_program(code) as (session, log):
        if session is None:
            verdict, first = "compile_error", log[:1000]
        else:
            for run, test in enumerate(tests, 1):
                status, output = session.execute(test["input"])
                if status == "success":
                    if compare_output(output, test["output"]):
                        passed += 1
                        continue
                    status = "wrong_answer"
                    detail = f"Expected: {test['output'][:300]}\nActual: {output[:300]}"
                else:
                    detail = output[:700]
                failures += 1
                if first is None:
                    verdict = status
                    first = f"Test {run} ({status})\nInput: {test['input'][:250]}\n{detail}"[:1000]
                    first = first.encode("utf-8", errors="replace").decode("utf-8")
                if failures == 5:
                    break
    return {
        "verdict": verdict, "tests_passed": passed, "tests_run": run,
        "tests_total": len(tests), "first_failure": first,
    }


class GradeCache:
    def __init__(self, out):
        self.directory = out / "grades" / "cache"
        self.lock = Lock()
        self.locks = {}

    def grade(self, code, tests, tests_hash):
        key = digest(code + tests_hash)
        path = self.directory / f"{key}.json"
        with self.lock:
            lock = self.locks.setdefault(key, Lock())
        with lock:
            if path.exists():
                return read_json(path)
            result = grade_code(code, tests)
            write_json(path, result)
            return result


def grade_problem(out, problem, records, cache):
    problem_id = problem["id"]
    if not any((arm, problem_id) in records for arm in ARMS):
        return
    tests = official_tests(problem)
    for arm in ARMS:
        record = records.get((arm, problem_id))
        if record is None:
            continue
        attempts = []
        for attempt in record["attempts"]:
            code = attempt["code"]
            result = cache.grade(code, tests, problem["tests_sha256"]) if code else {"verdict": None}
            attempts.append({"index": attempt["index"], **result})
        final = record["final_code"]
        result = cache.grade(final, tests, problem["tests_sha256"]) if final else {"verdict": None}
        write_json(out / "grades" / f"{arm}_{problem_id}.json", {
            "arm": arm, "id": problem_id, "attempts": attempts, "final": result,
            "record_sha256": digest(json_text(record)),
        })
    print(f"Graded {problem_id}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Grade attempts against the official benchmark tests")
    parser.add_argument("--in", dest="out", type=Path, required=True)
    parser.add_argument("--split", choices=("pilot", "final"))
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    rows = problems(args.split or args.out.name)
    records = require_records(args.out, rows, args.partial)
    cache = GradeCache(args.out)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for _ in pool.map(lambda row: grade_problem(args.out, row, records, cache), rows):
            pass


if __name__ == "__main__":
    main()
