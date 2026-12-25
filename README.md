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

## Benchmark: does the pipeline beat one model call?

**No.** On 150 AtCoder problems with hidden tests, the full pipeline solved 104 and a single call to the same model solved 108. The difference is not statistically significant, and the pipeline used about 3.4 times as many tokens.

| Problems solved | A: one call | B: repair loop on the sample tests | C: full pipeline |
| --- | --- | --- | --- |
| Easy (50) | 50 | 50 | 49 |
| Medium (50) | 41 | 43 | 41 |
| Hard (50) | 17 | 18 | 14 |
| **All (150)** | **108 (72.0%)** | **111 (74.0%)** | **104 (69.3%)** |
| 95% interval (Wilson) | 64.3 to 78.6% | 66.4 to 80.4% | 61.5 to 76.2% |
| Mean tokens per problem | 4,873 | 6,248 | 16,351 |
| Mean time per problem | 197 s | 249 s | 572 s |

| Comparison | Difference | 95% interval | Exact McNemar p |
| --- | --- | --- | --- |
| C - A (primary) | -2.7 points | -8.0 to +2.7 | 0.48 |
| B - A | +2.0 points | 0.0 to +4.7 | 0.25 |
| C - B | -4.7 points | -10.7 to +0.7 | 0.17 |

- C stopped before writing any program on 32 problems, counted as unsolved. In 31 an oracle reply was empty or unusable. In 1 the oracles disagreed, because the generated inputs were malformed.
- When both oracles agreed, they were wrong on 11 of 631 generated inputs (1.7%, interval 0.3 to 3.8%) and on 24 of 937 small benchmark inputs (2.6%, interval 0.5 to 5.2%).
- When C reported `success`, the program was right 101 times out of 111 (91.0%, interval 84.2 to 95.0%).
- No API errors in the 450 final runs.

The problems, seed, arms and tests were fixed before the run in [bench/DESIGN.md](bench/DESIGN.md). The pipeline was not changed or tuned on these problems. The 11 problems that A solved and C lost are explained in [bench/FAILURES.md](bench/FAILURES.md).

### Benchmark limitations

- One model (`openai/gpt-oss-20b`), served with vLLM on one GPU rather than through Groq, and one run per problem per arm.
- A 16,384-token cap per reply for every arm. The pipeline ships with 4,096, so these numbers do not describe it at its default setting.
- Only AtCoder problems from LiveCodeBench, dated August 2024 to April 2025, after the model's stated June 2024 cutoff. The easy group is at the ceiling and cannot separate the arms.
- 150 problems cannot rule out a small real difference in either direction.
- The dataset has no time limits. The 5-second CPU limit per test is our choice.
- The first oracle check covers only problems that at least one arm solved, and some generated inputs may break the problem's rules.
- Arm B starts from A's program, so B and A are not independent samples. C is.
- vLLM needed a one-symbol compatibility patch for the cluster's older glibc (`bench/hpc/patch_glibc.py`).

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
- Each side is capped at four cases. The benchmark above uses an external hidden suite, which is not shipped here because its licence is unclear.
- If the sanitizer rebuild cannot be linked, the run continues and records `sanitizer: unavailable`. A crash in a sanitizer binary that did compile is sent back to the critic.
- The container has no network, a memory cap, a process cap, and dropped Linux capabilities. It runs as root and can write its temp mount.
- Three coder attempts. After that the public failure stands, and held-out tests are scored only when the public suite has already passed.
