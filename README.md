# C++ sandbox

## What it does

A local pipeline that writes a C++ program, compiles it in Docker, and scores it with two different test sets.

Public tests start with samples from the statement. Drafted inputs are graded when two oracles that survived sample screening agree. The critic and coder use public failures for up to three attempts. The pipeline returns the attempt with the most samples passed, then the most agreed public cases passed, then the earliest attempt. Held-out cases are scored after the public tests pass and stay out of model prompts. The oracles can still share a wrong answer.

## What a result means

| Status | Meaning |
| --- | --- |
| `success` | The public tests passed, at least one held-out test was scored, all held-out tests passed, and the sanitizer reported no failure. |
| `public_only` | The public tests passed and there were no agreed held-out tests. |
| `hidden_mismatch` | The public tests passed. At least one held-out test failed. The repair loop never saw those cases. |
| `no_tests` | No statement samples or agreed public tests were available. |
| `test_failed`, `compilation_error`, `runtime_error`, `timeout`, `output_limit`, `sanitizer_error` | The selected attempt failed a build, public test, or sanitizer check. |
| `sandbox_error` | Docker or the local image could not run the program. |
| `api_error` | A model provider call failed. An earlier graded program is still returned when available. |
| `no_program` | The coder returned no usable program before any attempt could be graded. |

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
  gen --> oracles[Screen oracles on samples, ask a third if needed]
  oracles -->|no public cases| stop[Finish and select best attempt]
  oracles -->|samples or agreed public cases| coder[Coder]
  coder --> exec[Compile once, run every public case]
  exec -->|public failure, under 3 attempts| critic[Critic sees the public log only]
  critic --> coder
  exec -->|public pass| san[Rebuild with ASan and UBSan]
  san -->|sanitizer crash| critic
  san -->|no sanitizer failure| hidden[Score held-out cases]
  hidden --> stop
```

Every model call uses `GROQ_MODEL` (default `openai/gpt-oss-20b`) and `MODEL_MAX_TOKENS` (default 4096). Empty and cut-off replies get one retry. The oracles use different prompts with the same model.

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

The sample problem states the input layout, the output, the constraints, and one example.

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

- Each drafted suite is capped at four inputs. Statement samples are kept in addition to that cap.
- A sanitizer timeout or kill is recorded as `inconclusive`. A failed rebuild is usually `unavailable`. Sanitizer reports and other crashes can trigger repair.
- The container has no network, a memory cap, a process cap, and dropped Linux capabilities. It runs as root and can write its temp mount.
- The coder gets up to three attempts. A program that compiles ranks ahead of one that fails to compile. The trace records every evaluated attempt and the reason the run stopped.
