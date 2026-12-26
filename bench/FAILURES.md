# Problems that one call solved and the pipeline lost

## Version 1: 11 problems

These are all the problems A solved and C (version 1) did not. Statements and test data are not reproduced.

| Problem | Level | What happened | Cause |
| --- | --- | --- | --- |
| abc371_c | medium | Both oracles charged edge costs using G's numbering instead of H's. C's first program passed every benchmark test but failed a wrong generated test. The critic said the test was wrong; nothing could act on it. The third reply hit the token cap and was empty. | Shared oracle mistake |
| abc394_b | easy | The input generator put a space before every string. One oracle stripped it and the other did not, so all six cases "disagreed". Both oracles pass the statement's samples. | Malformed test input |
| abc396_g | hard | One oracle was written as a whole program instead of a function called `oracle`. | Unusable oracle reply |
| abc389_f | hard | One oracle reasoned for 14,804 tokens and then declined. The other returned a function. | Unusable oracle reply |
| abc381_d | hard | One oracle repeated the same sentence until the token cap. The other returned a function. | Unusable oracle reply |
| abc391_g | hard | Both oracles hit the token cap. | Unusable oracle reply |
| arc194_b | hard | Both oracles hit the token cap. | Unusable oracle reply |
| abc367_e | hard | The program assumes X is a permutation. It fails 2 of the 3 samples, but passed the 3 generated tests. | Tests too weak; samples never run |
| abc385_e | hard | Counts only neighbours that are already leaves, although others can be trimmed into leaves. Passes all samples and 3 generated tests. | Tests too weak |
| abc392_d | medium | `int` overflow in a product. Needs large input, and generated inputs have at most about 20 values. | Tests too small |
| abc399_d | medium | Misses pairs that appear in the opposite order. Passes the sample and 5 generated tests. | Tests too weak |

### Grouped

| Cause | Problems | Would running the samples have caught it? |
| --- | --- | --- |
| An oracle gave nothing usable, so the coder never ran | 5 | The run could have continued on the samples |
| Generated tests too weak or too small, so a wrong program got `success` | 4 | Only abc367_e |
| Malformed generated input | 1 | The run could have continued on the samples |
| Both oracles wrong in the same way | 1 | Yes: both fail 4 of the 5 samples |

Across all 150 problems, 10 programs were reported as `success` and were wrong. Samples would have caught
2 of them (abc367_e, arc182_d). The other 8 pass every sample, so better tests, not only samples, are needed there.

The reverse also happened: C solved 7 problems that A did not, all on C's first attempt. The repair loop fixed
3 programs, on problems A had already solved.

## Version 2: 5 problems

These are all the problems A solved and D (version 2) did not, out of 116. All five are hard.

| Problem | What happened | Cause |
| --- | --- | --- |
| abc375_f | Passed all samples and generated tests, then ran out of time on a large input. | Tests too small |
| abc389_e | Passed all samples and generated tests, then failed 1 benchmark test. The oracles had agreed on a wrong answer for 3 of the 5 generated inputs, and the program gave those same wrong answers. | Shared oracle mistake |
| arc195_b | Passed the samples and the public generated tests. No held-out test was available. Failed 4 benchmark tests. | Tests too weak |
| abc386_f | The first program failed some public tests, and both repair replies hit the token cap. | Reply cut off |
| abc396_f | Both coder replies hit the token cap, so there was no program. | Reply cut off |

Version 1's largest cause, an unusable oracle reply that stops the run, no longer appears. Weak or small tests and shared oracle mistakes remain.
