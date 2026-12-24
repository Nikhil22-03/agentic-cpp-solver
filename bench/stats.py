import math
import random

from bench.common import SEED


def wilson(successes, n, z=1.959963984540054):
    if not n:
        return None
    p = successes / n
    scale = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / scale
    radius = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / scale
    return (0.0 if successes == 0 else mid - radius, 1.0 if successes == n else mid + radius)


def mcnemar(left_only, right_only):
    n = left_only + right_only
    if not n:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(left_only, right_only) + 1))
    return min(1.0, 2 * tail / (1 << n))


def percentile_interval(values):
    if not values:
        return None
    ordered = sorted(values)

    def quantile(p):
        position = (len(ordered) - 1) * p
        lo = int(position)
        return ordered[lo] + (position - lo) * (ordered[math.ceil(position)] - ordered[lo])

    return quantile(0.025), quantile(0.975)


def paired_interval(strata, draws=10_000):
    n = sum(map(len, strata))
    if not n:
        return None
    rng = random.Random(SEED)
    return percentile_interval([
        sum(sum(rng.choices(group, k=len(group))) for group in strata if group) / n
        for _ in range(draws)
    ])


def problem_ratio_interval(counts, draws=10_000):
    if not counts:
        return None
    rng = random.Random(SEED)
    values = []
    for _ in range(draws):
        sample = rng.choices(counts, k=len(counts))
        num, denom = map(sum, zip(*sample))
        if denom:
            values.append(num / denom)
    return percentile_interval(values)
