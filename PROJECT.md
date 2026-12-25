# How version 2 works

The LangGraph pipeline takes a programming problem, asks a Groq model for a C++17 solution, compiles it in Docker, and scores it against public and held-out tests. The coder gets up to three attempts.

## One run

1. **Spec.** The pipeline extracts samples from the statement and asks the model for an I/O contract. The contract sets the output comparator, tolerance, input notes, and constraints. An empty or unusable spec reply leaves the default token comparison.
2. **Test generator.** The model drafts short stdin strings for public and held-out tests. Each drafted suite is capped at four inputs. Duplicates are removed, including drafted cases that match a sample after stdin normalization. An escaped newline in a one-line draft becomes a real newline. Existing multiline input is preserved.
3. **Oracles.** The graph asks A, then B, for Python functions named `oracle`. An unusable reply is requested once more. Docker checks each function on the statement samples. A wrong sample answer or an exception disqualifies the source. A sample timeout is allowed if another sample passed. The graph asks a third oracle if fewer than two usable sources remain or there is no agreement on a drafted public input. Any two usable oracles can agree on a case under the contract. The graph uses samples alone when no drafted public case is agreed and skips oracle calls when there are no eligible drafted public inputs. The report gives the status of each requested oracle.
4. **Coder and executor.** The coder writes a C++17 program and the sandbox compiles it once at `-O2`. Statement samples are run first and every public failure identifies the source of its expected output. If the public suite passes, the executor rebuilds with AddressSanitizer and UndefinedBehaviorSanitizer and checks the same public inputs. A failed sanitizer rebuild is recorded as `unavailable`, or `inconclusive` if it timed out or was killed. A sanitizer run that times out, is killed, or exceeds the output limit is inconclusive. Sanitizer reports and other crashes can trigger repair. The normal binary is scored on the held-out suite once the public tests pass and the sanitizer has reported no failure.
5. **Critic and repair.** A repairable public or sanitizer failure goes to the critic if attempts remain. The critic receives the problem, current code, and public failure report. The next coder call also receives the critic feedback. If feedback is unavailable, the coder uses the public failure report. Held-out inputs and outputs stay in the sandbox results and trace, outside coder, critic, and oracle prompts. A held-out mismatch ends the run.
6. **Finish.** A compiled program ranks ahead of one that did not compile. Within that group, the pipeline selects by number of samples passed, then number of agreed public cases passed, then earliest attempt. The returned code, metrics, and grade logs describe the selected attempt. The trace also records all graded attempts and why the graph stopped. A provider error keeps status `api_error`, identifies the failed stage, and includes the selected attempt when available.

Public test dicts carry `input`, `expected`, and `source` (`sample` or `oracles`). Sample outputs come from the first paragraph or fenced block under a sample output heading. Numbered headings are paired by number. General input and output format sections are outside sample extraction.

Calls use `GROQ_MODEL` (default `openai/gpt-oss-20b`) and `MODEL_MAX_TOKENS` (default 4096). Empty replies and replies cut off before a usable fenced block get one retry. Provider exceptions end the run at the stage where they occur, including a missing API key. Provider error text never enters repair prompts.

## What a finished run means

| Status | Meaning |
| --- | --- |
| `success` | Every public test and at least one held-out test passed, with no held-out failures or sanitizer failure. |
| `public_only` | Every public test passed and there were no agreed held-out tests. |
| `hidden_mismatch` | The public suite passed and a held-out test failed. |
| `no_tests` | There were no statement samples or agreed public tests. |
| `no_program` | The coder produced no usable program before any attempt was graded. |
| `test_failed`, `compilation_error`, `runtime_error`, `timeout`, `output_limit`, `sanitizer_error` | The selected attempt recorded a build, public test, or sanitizer failure. |
| `sandbox_error` | The sandbox could not run or return the required results. |
| `api_error` | A model provider call failed. |

`python cli.py` exits 0 only for `success`.

## How outputs are compared

- `tokens` compares whitespace-separated tokens.
- `exact` compares lines, preserving leading spaces and ignoring trailing whitespace and final blank lines.
- `numeric` accepts identical tokens. Different tokens must both be finite floats and their absolute difference must be at most the tolerance times the larger of 1 and the expected magnitude.
- `unordered_lines` applies the same line normalization as `exact` and compares the sorted lines.

Agreement and grading both use the contract comparator. Oracles use different prompts with the same model and can agree on an incorrect answer.

## Docker and traces

The sandbox image is `agentic-cpp-sandbox` (override with `SANDBOX_IMAGE`). Containers use `--pull=never`, no network, a memory cap with swap disabled, a PID cap, one CPU, dropped capabilities, and `no-new-privileges`. The process runs as root in the container with its temporary working directory mounted at `/work`.

The C++ runner writes child stdout and stderr to temporary files and reads at most one character past the 1,000,000-character stdout limit. Oversized output fails the case. Oracle return values have the same cap. Program stderr is capped at 4000 characters. Exit codes -9 and 137 are reported as probable memory-limit kills unless the harness killed the process for its own timeout.

`report.save_trace` writes a uniquely named JSON file in `runs/`. It includes the model name, I/O contract, samples, oracle sources and screening report, both test suites, dropped cases, attempt history, best attempt, stop reason, code, and grade logs.

## Repository map

| Path | Role |
| --- | --- |
| `app.py`, `cli.py` | Run the graph, show its result, and save a trace. |
| `graph.py`, `state.py` | Route the run and retain the selected attempt and its metrics. |
| `agent_nodes.py` | Model calls, oracle screening, execution, and repair. |
| `parsing.py`, `grading.py` | Statement and reply parsing, stdin normalization, output comparison, oracle agreement, and failure reports. |
| `report.py` | JSON run traces. |
| `docker_sandbox.py`, `Dockerfile` | Container runners and the local GCC/Python image. |
| `executor.py`, `graph.ipynb` | One-case sandbox wrapper and the original notebook draft. |
| `examples/max_integer.txt` | Sample problem for the CLI and Streamlit. |
| `tests/` | Offline unit tests and optional local-image integration tests. |

## Run locally

Start Docker Desktop and set `GROQ_API_KEY` in `.env` for live model calls.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
docker build -t agentic-cpp-sandbox .
streamlit run app.py
python cli.py --file examples/max_integer.txt
python -X utf8 -m unittest discover -s tests
```
