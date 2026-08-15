# How this project works

This file walks through the repository as it runs. The short setup guide is `README.md`.

## What the program is

A person pastes a programming problem. A LangGraph pipeline asks a Groq model to write a C++17 program, compiles that program in Docker, and scores it. The score is split on purpose.

Public tests are the only cases the coder and the critic see. If those fail, the critic reads the failure log and the coder tries again, up to three times. Held-out tests are scored once, after the public suite passes. Their expected outputs are not sent back into the repair loop. A drafted input is kept only when two oracles agree on the output. Agreement filters out a conflicting answer key. It does not prove the shared answer is right, because both oracles are the same model with different prompts.

## What a finished run means

| Status | Meaning |
| --- | --- |
| `success` | Every public test passed, and every agreed held-out test passed. |
| `hidden_mismatch` | The public suite passed. At least one held-out test failed. Repair stops. |
| `no_tests` | The two oracles agreed on no public input, so the coder never ran. |
| `test_failed`, `compilation_error`, `runtime_error`, `timeout`, `sanitizer_error` | The public suite was still failing at the attempt cap. |
| `sandbox_error` | Docker or the local image could not run. |
| `api_error` | A model call failed, or the model did not return a program. |

`python cli.py` exits 0 only for `success`.

The sample problem `examples/max_integer.txt` (print the maximum of n integers) was run after the input generator was told to keep cases short. That run agreed on 3 public and 3 held-out cases, passed all of them, passed the sanitizer rebuild, and used one coder attempt. The trace is local under `runs/` and is not committed. One easy problem is a smoke test of the pipeline, not a ranking of the model.

## Repository map

| Path | What it is |
| --- | --- |
| `app.py` | Streamlit page. Loads the sample, runs the graph, and shows public tests, held-out tests, dropped cases, code, and the four summary numbers. |
| `cli.py` | Same graph for one problem. Prints the headline and writes a trace. |
| `graph.py` | The LangGraph state machine and the three routing decisions. |
| `state.py` | `AgenticState` and `initial_state`. One dict carries the problem, the contract, both suites, the code, the logs, and the counters. |
| `agent_nodes.py` | The six model and sandbox steps: spec, input draft, oracles, coder, executor, critic. |
| `parsing.py` | Pulls JSON objects and fenced C++ or Python out of a model reply, including replies wrapped in `<think>` tags. Placeholders use `<<PROBLEM>>` so braces in the problem text are left alone. |
| `grading.py` | Stdin normalization, the four output comparators, oracle agreement, the public failure report, the repair decision, and the headline sentence. |
| `report.py` | Writes `runs/<utc-timestamp>.json` with the contract, both suites, dropped cases, code, critic text, and oracle source. |
| `docker_sandbox.py` | Builds the `docker run` command, compiles once, runs every case in one container, runs both oracles in a container, and kills a container whose client call times out. |
| `executor.py` | One-input wrapper around that sandbox so `graph.ipynb` can still import `run_cpp_code`. The app does not import it. |
| `Dockerfile` | `gcc:13-bookworm` with Python 3 available. Build it as `agentic-cpp-sandbox`. |
| `.dockerignore` | Keeps the virtualenv, git metadata, run traces, and the notebook out of the image build. |
| `examples/max_integer.txt` | A problem whose input, output, and bounds are written down. |
| `tests/` | Unit tests for comparison, agreement, routing, parsing, and the docker argument list. `tests/test_image.py` runs only when the local image exists. |
| `requirements.txt` | Python packages for the graph, the Groq client, Streamlit, dotenv, and Rich. |
| `.env.example` | Names `GROQ_API_KEY`, `GROQ_MODEL`, and `SANDBOX_IMAGE`. The real key belongs in `.env`, which is gitignored. |
| `graph.ipynb` | The original single-file draft. It still executes an oracle on the host. It is not the pipeline behind the app. |
| `runs/` | Local traces. JSON files are gitignored. |

## One run, step by step

`cli.py` or `app.py` builds `initial_state(problem)` and streams `graph.app`. Each node returns a partial dict. LangGraph merges it into the state. The default stream mode is `updates`, so the UI sees one node at a time.

```mermaid
flowchart TD
  spec[Spec] --> gen[Input draft]
  gen --> oracles[Two oracles]
  oracles -->|no agreed public case| stop[Stop]
  oracles -->|agreed public cases| coder[Coder]
  coder -->|no program| stop
  coder --> exec[Sandbox]
  exec -->|public or sanitizer failure, under 3 attempts| critic[Critic]
  critic --> coder
  exec -->|public pass, then held-out score| stop
```

### 1. Spec

`spec_node` asks the model for one JSON object: `output_mode`, `numeric_tolerance`, `input_notes`, and `constraints`. `output_mode` must be `exact`, `tokens`, `numeric`, or `unordered_lines`. Anything else becomes `tokens`. A failed model call also falls back to `tokens`, and the run continues. The contract is the comparison rule for the oracles and for the C++ program.

### 2. Input draft

`test_generator_node` asks for two arrays of stdin strings, `public_inputs` and `hidden_inputs`, and forbids expected outputs. Each side is capped at four strings. A hidden string that duplicates a public string is dropped, so it cannot pretend to be held out. A one-line string that contains a literal `\n` is turned into real newlines. A string that already has real newlines is not rewritten, because a backslash followed by `n` can be legal input.

The larger case is limited to about 20 values. An earlier sample run asked for a case at the constraint `n = 1000`, the reply was cut off mid-JSON, and the run stopped with `no_tests`. Model replies also request up to 4096 tokens so a normal program is less likely to be truncated.

### 3. Oracles

`oracle_node` asks for two Python functions named `oracle(test_input) -> str`. The first prompt asks for direct simulation. The second asks for different control flow. Both run in Docker through `run_oracles`, not with `exec` on the host. Each case has a three-second alarm inside the container.

`partition_oracle_results` keeps a case only when both calls succeed and `compare_output` says the two strings match under the contract. The stored expected value is the first oracle's stripped text. Crashes and disagreements are stored on `unverifiable` with the input and, for a disagreement, both outputs. If no public case survives, the status is `no_tests` and the coder is skipped. Held-out cases that survive are stored, but they are not shown to the coder or the critic.

### 4. Coder

`coder_node` asks for a C++17 program with `main`, stdin in and stdout out, compiled later with `g++ -O2 -std=c++17`. The prompt includes the contract and the problem. It does not include the tests. On a later attempt the prompt also includes the previous source, the critic note, and the public failure log. The attempt counter increments here. An empty or non-program reply sets `api_error` and the graph stops.

### 5. Sandbox

`executor_node` opens one `Sandbox` for the attempt.

1. Compile `solution` at `-O2` with warnings. A compiler timeout kills that container.
2. Run every public case in one container. A small Python harness starts `./solution` per input with its own timeout, so container startup is paid once.
3. If any public case fails, return one report that lists every failure, not only the first. Status is `timeout` when every failure timed out, `runtime_error` when every failure crashed, and `test_failed` when the failures are mixed or are wrong answers. A crash is a failure even if stdout happens to match.
4. If the public suite passes, compile `solution_san` with AddressSanitizer and UndefinedBehaviorSanitizer. If that binary crashes or prints a sanitizer error, status is `sanitizer_error` and the critic sees the public inputs plus the sanitizer stderr. If the sanitizer binary cannot be linked, the run records `sanitizer: unavailable` and continues.
5. Run the held-out inputs on the normal binary. `final_status` returns `hidden_mismatch` when any held-out case fails. That status is not in the repair set, so the critic does not see those cases.

The docker command is built in `run_args`: image `agentic-cpp-sandbox` (override with `SANDBOX_IMAGE`), `--pull=never`, `--network=none`, a memory cap with swap disabled, a pid cap, one CPU, `--cap-drop=ALL`, and `no-new-privileges`. The work directory is bind-mounted at `/work`. On Windows the bind path uses forward slashes. The process still runs as root inside the container and can write that mount.

### 6. Critic and the routes

`critic_node` calls `build_critic_prompt(problem, code, logs)`. The only log passed in is `execution_logs`, which the executor fills from public failures or the sanitizer. The function has no parameter for held-out tests.

`graph.py` routes:

- After oracles: go to the coder when there is at least one public test and the status is not `no_tests`, `api_error`, or `sandbox_error`. Otherwise stop.
- After the coder: stop when the status is `api_error` or the text has no `int main`. Otherwise compile.
- After the executor: go to the critic only when `should_repair` is true. That is a public or sanitizer failure and `iteration_count` is still below 3. `success` and `hidden_mismatch` both end the graph.

## How an answer is compared

`compare_output` normalizes newlines, then:

- `tokens` splits on whitespace, so spacing does not matter.
- `exact` compares lines after stripping trailing whitespace on each line.
- `numeric` compares tokens as floats within `numeric_tolerance` (default `0.0001`).
- `unordered_lines` sorts the lines and compares.

The same function decides whether the two oracles agree and whether the C++ stdout matches the stored expected text.

## What is saved

`report.save_trace` writes one JSON file per run. It includes the headline, the problem, the contract, both suites, the unverifiable cases, the code, the critic text, truncated oracle source, the pass counts, the sanitizer flag, and whether held-out tests were scored. The API key is not written. `runs/*.json` is gitignored.

## Metrics these traces already support

Across a set of problems, each trace can contribute:

- Gradeable rate: the run produced at least one agreed public test.
- Oracle agreement: agreed cases divided by drafted cases, with drops split into crashes and disagreements.
- Held-out pass rate: the primary score. A run counts when every agreed held-out case passes.
- Public-held gap: the public suite passed and the held-out suite did not. That is the repair loop fitting cases it was allowed to see.
- Sanitizer pass rate, among runs whose public tests passed.
- Attempts until the public suite passed.

Critic lift, the held-out pass rate with the repair loop minus the rate with the coder stopped after one shot, needs a second configuration. Token cost is not in the trace yet.

## How to run it

Docker Desktop has to be running, and `.env` needs `GROQ_API_KEY`.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
docker build -t agentic-cpp-sandbox .
streamlit run app.py
python cli.py --file examples/max_integer.txt
python -m unittest discover -s tests -v
```

## Limits that the score does not remove

Both oracles, the input draft, and the coder call the same model (`GROQ_MODEL`, default `openai/gpt-oss-20b`). A mistake they share can agree, and that case is graded. Each side keeps at most four cases. There is no fixed external benchmark in the repo. Three coder attempts is the cap. The container has no network and dropped capabilities, and it can still write its temp mount as root.
