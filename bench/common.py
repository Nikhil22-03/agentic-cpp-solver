import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parent
# Version 2 reuses version 1's downloaded dataset and runs version 1's arms from its folder.
V1 = Path(os.environ.get("BENCH_V1_DIR", ROOT.parents[1] / "agentic-cpp-solver")).resolve()
DATA = V1 / "bench" / "data"
MODEL = "openai/gpt-oss-20b"
SEED = 20261224
ARMS = ("A", "B", "C", "D")
SPLITS = ("pilot", "final", "holdout")
DIFFICULTIES = ("easy", "medium", "hard")
FINISHED = {"program", "no_program", "no_tests"}


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(json_text(value), encoding="utf-8", newline="\n")
        if exclusive:
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def problems(split):
    if split not in SPLITS:
        raise ValueError(f"Invalid split {split!r}; name the directory after a split or pass --split.")
    return [row for row in read_json(ROOT / "problems.json")["problems"] if row["split"] == split]


def finished_record(out, arm, problem_id):
    path = out / arm / f"{problem_id}.json"
    try:
        row = read_json(path)
    except FileNotFoundError:
        return None
    if row.get("outcome") not in FINISHED or (row.get("arm"), row.get("id")) != (arm, problem_id):
        raise ValueError(f"Invalid finished record: {path}")
    return row
