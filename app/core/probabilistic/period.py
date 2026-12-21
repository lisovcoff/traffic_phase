import numpy as np
from collections import defaultdict


def ranking(events):
    by = defaultdict(list)
    for e in events:
        by[e["move"]].append(e)
    P = np.arange(40, 181)
    scores = np.zeros_like(P, dtype=float)
    n = 0
    for v in by.values():
        for key, weight in [("release", 1.35), ("cross", 1)]:
            times = np.array([row[key] for row in v if row[key] != None])
            if len(times) < 3:
                continue
            # Thin correlated platoons before estimating the clock.
            times = np.sort(times)
            times = times[np.r_[True, np.diff(times) > 2.0]]
            if len(times) < 3:
                continue
            a = np.exp(2j * np.pi * times[:, None] / P).mean(axis=0)
            q = (abs(a) ** 2 - 1 / len(times)) / (1 - 1 / len(times))
            k = weight * min(8, len(times) ** 0.65)
            scores += k * q
            n += k
    return [
        (int(P[i]), round(float(scores[i] / max(n, 1)), 4))
        for i in np.argsort(-scores)[:5]
    ]
