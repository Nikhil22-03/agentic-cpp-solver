import base64
import io
import json
import pickle
import random
import re
import zlib
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from bench.common import DATA, DIFFICULTIES, ROOT, SEED, read_json, digest, json_text, write_json

REVISION = "0fe84c3912ea0c4d4a78037083943e8f0c4dd505"
MULTIPLE = r"any of them|any one of them|multiple (solutions|answers|valid)|if there are multiple|any (valid|such)|print any|you may (print|output) any"
EXCLUDED = re.compile(MULTIPLE, re.IGNORECASE)


class RestrictedUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError(f"Disallowed global: {module}.{name}")


def test_cases(value):
    if isinstance(value, str):
        if value.lstrip().startswith("["):
            value = json.loads(value)
        else:
            payload = zlib.decompress(base64.b64decode(value, validate=True))
            decoded = RestrictedUnpickler(io.BytesIO(payload)).load()
            if not isinstance(decoded, str):
                raise ValueError("Expected a pickled JSON string")
            value = json.loads(decoded)
    if not isinstance(value, list):
        raise ValueError("Expected a list of test cases")
    return value


def scan(files):
    pool = {}
    for handle in files:
        print(f"Scanning {handle.name}", flush=True)
        while True:
            offset = handle.tell()
            line = handle.readline()
            if not line:
                break
            row = json.loads(line)
            if row["contest_date"][:10] < "2024-07-01" or EXCLUDED.search(row["question_content"]):
                continue
            samples = test_cases(row["public_test_cases"])
            if any(test["testtype"] != "stdin" for test in samples):
                continue
            private = test_cases(row["private_test_cases"])
            if any(test["testtype"] != "stdin" for test in private):
                continue
            problem_id = str(row["question_id"])
            assert problem_id not in pool, problem_id
            pool[problem_id] = (row["difficulty"], handle, offset)
    return pool


def choose(pool):
    assert len(pool) == 271, f"Expected 271 eligible problems, found {len(pool)}"
    groups = {
        difficulty: [i for i in sorted(pool) if pool[i][0] == difficulty]
        for difficulty in DIFFICULTIES
    }
    assert [len(group) for group in groups.values()] == [65, 65, 141]
    rng = random.Random(SEED)
    finals = {difficulty: set(rng.sample(group, 50)) for difficulty, group in groups.items()}
    selected = {problem_id: "final" for group in finals.values() for problem_id in group}
    for (difficulty, group), count in zip(groups.items(), (2, 2, 1)):
        remaining = [problem_id for problem_id in group if problem_id not in finals[difficulty]]
        selected.update(dict.fromkeys(rng.sample(remaining, count), "pilot"))
    # Everything version 1 never used. Not opened until version 2 was finished.
    selected.update((problem_id, "holdout") for problem_id in pool if problem_id not in selected)
    return selected


def materialize(row):
    samples = test_cases(row["public_test_cases"])
    private = test_cases(row["private_test_cases"])
    tests = {}
    for is_sample, cases in ((True, samples), (False, private)):
        for case in cases:
            test_input = case["input"]
            tests.setdefault(test_input, {"input": test_input, "output": case["output"], "sample": is_sample})
    tests = list(tests.values())
    visible = {"statement": row["question_content"], "samples": [test for test in tests if test["sample"]]}
    return visible, tests


def main():
    manifest = ROOT / "problems.json"
    data = DATA
    with ExitStack() as stack:
        paths = [data / "raw" / f"test{i}.jsonl" for i in (4, 5, 6)]
        files = [stack.enter_context(path.open(encoding="utf-8", newline="\n")) for path in paths]
        pool = scan(files)
        selected = choose(pool)
        rows = []
        # Spool one problem at a time so the existing manifest can be checked before publishing.
        with TemporaryDirectory(dir=data) as staging_dir:
            staging = Path(staging_dir)
            for problem_id, split in sorted(selected.items()):
                _, handle, offset = pool[problem_id]
                handle.seek(offset)
                raw = json.loads(handle.readline())
                visible, tests = materialize(raw)
                rows.append({
                    "id": problem_id, "title": raw["question_title"], "date": raw["contest_date"][:10],
                    "difficulty": raw["difficulty"], "split": split,
                    "num_tests": len(tests), "tests_sha256": digest(json_text(tests)),
                })
                write_json(staging / "visible" / f"{problem_id}.json", visible)
                write_json(staging / "hidden" / f"{problem_id}.json", tests)

            value = {"dataset_revision": REVISION, "seed": SEED, "regex": MULTIPLE, "problems": rows}
            old = read_json(manifest)
            kept = [row for row in rows if row["split"] != "holdout"]
            if {**value, "problems": kept} != {**old, "problems": [r for r in old["problems"] if r["split"] != "holdout"]}:
                raise SystemExit(f"Version 1 rows changed. Refusing to overwrite {manifest}")
            for kind in ("visible", "hidden"):
                target = data / kind
                target.mkdir(exist_ok=True)
                for path in (staging / kind).iterdir():
                    if not (target / path.name).exists():
                        path.replace(target / path.name)
            write_json(manifest, value)
    print(f"Prepared {len(rows)} problems")


if __name__ == "__main__":
    main()
