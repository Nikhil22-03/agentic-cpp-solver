# C++ sandbox

## What it does

A local pipeline that writes a C++ program, compiles it in Docker, and scores it with two different test sets.

Public tests are what the coder is repaired against. Held-out tests are scored once, after those public tests pass, and are not given to the critic. A drafted input is kept only when two oracles agree on the output. Agreement is a filter for a conflicting answer key. It is not a proof that the output is right.

## What a result means

| Status | Meaning |
| --- | --- |
| `success` | The public tests passed, and every agreed held-out test passed. |
| `hidden_mismatch` | The public tests passed. At least one held-out test failed. The repair loop never saw those cases. |
| `no_tests` | The oracles did not agree on any public input, so nothing was graded. |
| `test_failed`, `compilation_error`, `runtime_error`, `timeout`, `sanitizer_error` | The public suite still failed. The coder gets at most three attempts. |
| `sandbox_error` | Docker or the local image could not run the program. |
| `api_error` | A model call failed, or the model did not return a program. |

`runs/<timestamp>.json` stores the contract, both suites, the dropped cases, the code, and the logs. The Streamlit page shows the same split.

Output is compared with the contract the spec step extracts:

- `tokens` — whitespace-separated values, spacing ignored
- `exact` — line by line, trailing whitespace on a line ignored
- `numeric` — token-wise floats within the stated tolerance
- `unordered_lines` — the same lines in any order

A one-line input that contains the two characters `\` and `n` is treated as escaped newlines. A real multiline input is left unchanged.

## Pipeline

```mermaid
flowchart TD
  spec[Spec: I/O contract] --> gen[Draft public and held-out inputs]
  gen --> oracles[Two oracles, Docker only]
  oracles -->|no agreed public case| stop[Stop]
  oracles -->|agreed public cases| coder[Coder]
  coder --> exec[Compile once, run every public case]
  exec -->|public failure, under 3 attempts| critic[Critic sees the public log only]
  critic --> coder
  exec -->|public pass| san[Rebuild with ASan and UBSan]
  san -->|sanitizer crash| critic
  san -->|clean or toolchain missing| hidden[Score held-out cases]
  hidden --> stop
```

Every model call uses `GROQ_MODEL` (default `openai/gpt-oss-20b`). The two oracles differ by prompt, not by a second provider.

## Setup

Docker Desktop needs to be running. Python 3.10 or newer.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Put a Groq key in `.env`. Then build the sandbox image. The pipeline does not pull `gcc:latest` at run time.

```powershell
docker build -t agentic-cpp-sandbox .
python -m unittest discover -s tests -v
streamlit run app.py
python cli.py --file examples/max_integer.txt
```

On macOS or Linux, activate the venv with `source venv/bin/activate` and copy the env file with `cp .env.example .env`.

The sample problem states the input layout, the output, and the constraints. Vague statements mostly die at the oracle step, which is the point of refusing to grade a case the two oracles do not agree on.

## Layout

| File | Role |
| --- | --- |
| `app.py` | Streamlit UI |
| `cli.py` | One problem, one trace, exit 0 only on `success` |
| `graph.py` | LangGraph wiring |
| `agent_nodes.py` | Spec, inputs, oracles, coder, sandbox, critic |
| `grading.py` | Comparison, agreement, and the repair decision |
| `docker_sandbox.py` | Compile once, run every case, kill a container on timeout |
| `Dockerfile` | `gcc:13-bookworm` plus Python 3, tagged `agentic-cpp-sandbox` |
| `examples/max_integer.txt` | A problem with an explicit I/O contract |
| `PROJECT.md` | Walkthrough of every file and of one run |
| `graph.ipynb` | Original draft. Not the pipeline the app runs |

`executor.py` is a one-case wrapper so that old notebook import still reaches this sandbox.

## Limits

- Both oracles, the input draft, and the coder are the same model. A mistake they share can still agree, and that case will be graded.
- Each side is capped at four cases. This is not a contest benchmark, and the repo does not ship a hidden external suite.
- If the sanitizer rebuild cannot be linked, the run continues and records `sanitizer: unavailable`. A crash in a sanitizer binary that did compile is sent back to the critic.
- The container has no network, a memory cap, a process cap, and dropped Linux capabilities. It runs as root and can write its temp mount.
- Three coder attempts. After that the public failure stands, and held-out tests are scored only when the public suite has already passed.
