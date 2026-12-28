# C++ sandbox

## What it does

A local pipeline that writes a C++ program, compiles it in Docker, and scores it with two different test sets.

Public tests start with samples from the statement. Drafted inputs are graded when two oracles that survived sample screening agree. The critic and coder use public failures for up to three attempts. The pipeline returns the best attempt: one that compiles, then the most samples passed, then the most agreed public cases passed, then no sanitizer failure, then the earliest. Held-out cases are scored after the public tests pass and stay out of model prompts. The oracles can still share a wrong answer.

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

## Benchmark: does the pipeline beat one model call?

**Version 1: no. Version 2: yes, at about 6.5 times the tokens.** On 116 AtCoder problems that neither version had been run on, version 2 solved 68 and a single call to the same model solved 56 (+10.3 points, exact McNemar p = 0.017).

### Version 2 test (116 problems, 464 runs)

| Problems solved | A: one call | B: repair loop on the sample tests | C: version 1 | D: version 2 |
| --- | --- | --- | --- | --- |
| Easy (13) | 12 | 12 | 13 | 12 |
| Medium (13) | 12 | 12 | 12 | 12 |
| Hard (90) | 32 | 36 | 29 | 44 |
| **All (116)** | **56 (48.3%)** | **60 (51.7%)** | **54 (46.6%)** | **68 (58.6%)** |
| 95% interval (Wilson) | 39.4 to 57.3% | 42.7 to 60.6% | 37.7 to 55.6% | 49.5 to 67.2% |
| Mean tokens per problem | 8,582 | 10,581 | 22,907 | 56,045 |

| Comparison | Difference | 95% interval | Exact McNemar p |
| --- | --- | --- | --- |
| D - A (primary) | +10.3 points | +2.6 to +18.1 | 0.017 |
| D - B | +6.9 points | -0.9 to +14.7 | 0.12 |
| D - C | +12.1 points | +5.2 to +19.0 | 0.001 |
| C - A | -1.7 points | -8.6 to +5.2 | 0.80 |
| B - A | +3.4 points | +0.9 to +6.9 | 0.13 |

Only D - A was the planned test. The other p-values are not corrected for multiple comparisons.

Where the gain came from (looked at after the result, so treat it as a lead and not as proof):

- Version 2's first reply solved 56 problems, the same number as one call. Retrying cut-off replies added 2 and the repair loop added 10.
- Of the 10 repaired programs, 9 had failed at least one of the statement's own samples and 1 did not compile. The oracle tests were not needed to notice any of them.
- The oracles used 61% of version 2's output tokens. Version 2 is not shown to beat the much cheaper repair loop on samples (D - B, p = 0.12).
- The oracle tests did help to say how far to trust a program. `success` was right 59 times out of 65 (90.8%, interval 81.3 to 95.7%). `public_only`, which means no held-out test was available, was right 9 times out of 17.
- When at least two oracles agreed, they were wrong on 3 of 335 generated inputs (0.9%, interval 0.0 to 2.8%) and on 4 of 461 small benchmark inputs (0.9%, interval 0.0 to 2.1%).
- Version 1 stopped before writing a program on 45 of the 116 problems. Version 2 never stopped at that stage, but ended without a program on 27 because the replies were cut off or unusable.

### Version 1 test (150 problems, 450 runs)

| Problems solved | A: one call | B: repair loop on the sample tests | C: version 1 |
| --- | --- | --- | --- |
| Easy (50) | 50 | 50 | 49 |
| Medium (50) | 41 | 43 | 41 |
| Hard (50) | 17 | 18 | 14 |
| **All (150)** | **108 (72.0%)** | **111 (74.0%)** | **104 (69.3%)** |
| 95% interval (Wilson) | 64.3 to 78.6% | 66.4 to 80.4% | 61.5 to 76.2% |
| Mean tokens per problem | 4,873 | 6,248 | 16,351 |

C - A was -2.7 points (interval -8.0 to +2.7, p = 0.48). When both oracles agreed, they were wrong on 11 of 631 generated inputs (1.7%) and 24 of 937 small benchmark inputs (2.6%).

The two tables use different problems, and the second set is mostly hard, so their scores cannot be compared with each other. Problems, arms, tests and the planned comparison were fixed before each run in [bench/DESIGN.md](bench/DESIGN.md) and [bench/DESIGN_V2.md](bench/DESIGN_V2.md). Neither version was tuned on the problems it was tested on. [bench/FAILURES.md](bench/FAILURES.md) explains every problem that one call solved and the pipeline lost.

### Benchmark limitations

- Version 2 was written after version 1's results were known. It was tested on different problems.
- Version 2 gets more model calls than one-shot. We did not test one-shot with the same token budget, for example several attempts with the best one picked on the samples, so the gain may come from extra attempts and not from the pipeline's design.
- One model (`openai/gpt-oss-20b`), served with vLLM on one GPU rather than through Groq, and one run per problem per arm.
- A 16,384-token cap per reply for every arm. The pipeline ships with 4,096, so these numbers do not describe it at its default setting. In the version 2 test, 36 of A's 116 replies hit the cap.
- Only AtCoder problems from LiveCodeBench, dated August 2024 to April 2025, after the model's stated June 2024 cutoff. All of version 2's net gain over one call is on hard problems; easy and medium problems are near the ceiling.
- The dataset has no time limits. The 5-second CPU limit per test is our choice.
- Run times are not reported for the version 2 test. The GPU was shared and its speed varied about twofold, and the laptop running the pipeline slept for 5.6 hours.
- In the version 2 test, 9 runs failed when the internet connection dropped and were rerun from the start, and 20 model calls succeeded only after a retry. None were counted as wrong answers. The token means leave out those discarded runs, which used at least 125,111 tokens for D (about 1,080 per problem) and 926 for C.
- The check on generated oracle answers covers only problems that at least one arm solved, and some generated inputs may break the problem's rules.
- Arm B starts from A's program, so B's first attempt is not a fresh sample. C and D generate their own programs. All arms are compared on the same problems.
- vLLM needed a one-symbol compatibility patch for the cluster's older glibc (`bench/hpc/patch_glibc.py`).

### Rerunning the benchmark

The app does not need any of this. The scripts in `bench/` also need `pip install openai`, the LiveCodeBench files named in [bench/DESIGN.md](bench/DESIGN.md) (read by `bench/prepare.py`), a model server (`bench/hpc/`), and a second checkout beside this one, named `agentic-cpp-solver`, at commit `a496ffe` for arms A, B and C. Keep results in `bench/raw/`, which git ignores: they contain problem statements and test excerpts. Delete `grades/` before grading again if you change the limits or the sandbox image.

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
- If any sample answer contains a decimal number, all answers are compared as numbers, even when the exact text matters.
- Sample parsing drops an empty expected answer, and cuts an unfenced answer at a blank line inside it.
- Unusual forms of `main`, such as `int main() noexcept(true)`, are not recognised as a program.
- A provider failure at any step, including the first, ends the run with `api_error`.
- The coder gets up to three attempts. A program that compiles ranks ahead of one that fails to compile. The trace records every evaluated attempt and the reason the run stopped.

## License

The code is released under the [MIT License](LICENSE). AtCoder problem statements and tests are not included in this repository and are not covered by it.
