"""Joint template-state mass, prior to motion noise and per-direction confidence smoothing."""

from collections import defaultdict
import numpy as np


def hypotheses(model, sec):
    mass = defaultdict(float)
    for h in model.filters:
        names = sorted(h["profiles"])
        mask = np.zeros(len(h["offset"]), dtype=int)
        for j, k in enumerate(names):
            fit = h["profiles"][k]
            inside = (sec - h["offset"] - fit["start"]) % h["period"] < fit["width"]
            mask += inside.astype(int) << j
        for ix in np.unique(mask):
            active = tuple(k for j, k in enumerate(names) if ix & (1 << j))
            mass[(tuple(names), active)] += h["prob"][mask == ix].sum()
    return [
        dict(observed_movements=names, active=active, weight=round(float(val), 8))
        for (names, active), val in sorted(mass.items(), key=lambda x: -x[1])
    ]
