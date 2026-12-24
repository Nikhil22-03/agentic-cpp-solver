# Benchmark design (fixed before any benchmark run)

Question: does the full pipeline solve more problems than the same model answering once?

## Model
`openai/gpt-oss-20b` (knowledge cutoff June 2024), served by vLLM 0.11.0, default reasoning effort.
Same server, same `max_tokens` = 16384 per call for every arm. The shipped pipeline asks for 4096; the
higher cap was chosen before the pilot because reasoning tokens count towards it. The cap is applied in
the client wrapper. No pipeline file is edited.

## Problems
LiveCodeBench `code_generation_lite`, revision `0fe84c3912ea0c4d4a78037083943e8f0c4dd505`, files test4-6.
Pool: every test is `stdin`, contest date >= 2024-07-01, and the statement does not match the
several-valid-answers regex in `prepare.py`. That leaves 271 AtCoder problems (65 easy, 65 medium, 141 hard).
Final list: 150 = 50 per difficulty, seed 20261224. Pilot: 2 easy, 2 medium, 1 hard, drawn from the rest,
so nothing learned in the pilot comes from a benchmark problem.
The dataset card says licence `cc` with no variant, so statements and tests are never committed.

## Arms
| Arm | Definition |
| --- | --- |
| A | One call. `CODER_PROMPT` without its Contract section, temperature 0.2. |
| B | Attempt 1 is A's program. Run the statement's sample tests; on failure send code + failure log back, up to 3 attempts in total. No critic, no contract. |
| C | `graph.app` exactly as shipped. |

B only changes programs that failed a sample, and samples are part of grading, so B should almost never
score below A, and B - A is repair gain. The exception: B checks samples in the pipeline's sandbox (3 s wall,
256 MB, 4,000 characters of output), which is stricter than the grader. `analyze.py` counts any program that
repair broke.
C is not given the samples as runnable tests, because the shipped pipeline does not extract them.

## Isolation
Hidden tests are read only by `grade.py` and `oracle_check.py`, after generation has finished.
The generation code loads problem files that contain only the statement and the samples.

## Scoring
A problem is solved when the arm's final program passes every sample and hidden test in `grade.py`:
g++ -O2 -std=c++17, 5 s CPU per test, 15 s wall guard, 1 GB, stack limited only by memory, no network.
Tokens are compared; a token whose expected value has a decimal point may differ by 1e-6 (absolute or relative).
The dataset has no time limits, so 5 s is our choice.
- C ends `no_tests`: unsolved, and reported separately with the reason.
- C ends with a program that failed its own checks: that program is graded, because A and B always submit.
- A reply with no program (including one cut off at the token cap): unsolved, a model failure.
- API, tunnel or Docker failure: not a result. The run is discarded, logged and repeated.

## Statistics
Primary: C - A, exact McNemar, two-sided, alpha 0.05. Secondary, not corrected: B - A, C - B.
Pass rates: 95% Wilson intervals, overall and by difficulty. Differences: paired bootstrap by problem
(10,000 resamples, stratified by difficulty). One run per problem per arm.
Also: tokens, model time, tokens per solved problem, how often C's `success` is right, and how often repair
turned a correct program into a wrong one or the reverse.

## Agreed oracle answers
1. On C's generated inputs: compare each agreed answer with a program that passed every benchmark test.
   Covers solved problems only, so it probably understates the error rate. Generated inputs can be invalid.
2. After generation: run the two saved oracle programs on up to 10 hidden inputs of at most 300 characters per
   problem and compare agreed answers with the official ones. No output goes back to the model.
