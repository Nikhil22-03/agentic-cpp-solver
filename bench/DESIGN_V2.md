# Version 2: what changed and how it is tested (written before any version 2 run)

Version 1 did not beat a single model call: A 108, B 111, C 104 of 150 (see README). Version 2 fixes flaws
listed in an architecture review that was finished before version 1 was graded. No fix was chosen by
trying it on the 150 version 1 problems, and those problems are not used to test version 2.
Disclosure: version 1's results were known when version 2 was written, so they influenced its priorities.

## Changes
1. The statement's sample tests are extracted and run. They are trusted, count as public tests, and are never dropped.
   If a sample answer is a decimal number, answers are compared as numbers, as arm B already does.
2. An oracle must reproduce the samples. One that gets a sample wrong or crashes on it is rejected.
   Running out of time on a sample is allowed if another sample passes, because oracles may be slow and simple.
3. An unusable oracle reply is retried once. If fewer than two oracles are usable, or no public input is agreed,
   a third oracle is asked. A generated case is kept when at least two usable
   oracles agree. With no agreed case, the run continues on the samples alone.
4. The best attempt is returned, not the last: one that compiles, then most samples passed, then most agreed public tests, then a clean
   sanitizer run, then the earliest. (As built, an inconclusive or unavailable sanitizer run ranks the same as a clean one.)
5. An empty or cut-off reply is retried once and is named as such. A provider error is always `api_error`,
   and its text never becomes critic feedback.
6. `success` needs at least one held-out test. Without one the status is `public_only`.
7. Bug fixes: `nan` and `inf` in numeric mode, identical non-numeric tokens, relative tolerance, leading spaces in
   exact mode, silent 4,000-character truncation, `signed main()` and similar, choosing the block that holds the
   full program, slow sanitizer runs counted as bugs, and the out-of-memory message.

Not changed: prompts for the coder and for oracles A and B, three attempts, input sizes, and the rule that held-out
tests never reach the critic or the coder.

## Test
Problems: all 116 eligible problems that version 1 never used (split `holdout`). They are mostly hard, so scores are
not comparable with version 1's 150.
Arms, same server, same 16,384-token cap, one shared randomised queue:
A one call, B sample repair loop, C version 1 (code at commit a496ffe), D version 2.
Primary: D - A, exact McNemar, two-sided, alpha 0.05. Secondary, uncorrected: D - B, D - C, C - A, B - A.
Grading, statistics and failure rules are those in DESIGN.md. If D does not beat A, that is the result.
Version 2 is developed only on hand-written problems and the 5 pilot problems.
