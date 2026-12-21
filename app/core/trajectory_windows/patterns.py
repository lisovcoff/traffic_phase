"""Summarise the sustained, recurring movement combinations without specifying a phase count."""

import pandas as pd


def intervals(a):
    prev = None
    start = None
    last = None
    for t, row in a.iterrows():
        key = tuple(tuple(sorted(row.index[row == x])) for x in (1, 0, -1))
        if key != prev or (last is not None and t != last + 1):
            if prev is not None:
                yield (start, last + 1, *[" ".join(z) for z in prev])
            start = t
            prev = key
        last = t
    if prev is not None:
        yield (start, last + 1, *[" ".join(z) for z in prev])


def patterns(a, min_seconds=6, min_repeats=3):
    runs = pd.DataFrame(
        intervals(a), columns=["start", "end", "served", "other", "unknown"]
    )
    runs["duration"] = runs.end - runs.start
    select = runs[(runs.duration >= min_seconds) & (runs.served != "")]
    summary = select.groupby("served", as_index=False).agg(
        count=("duration", "size"),
        median_s=("duration", "median"),
        min_s=("duration", "min"),
        max_s=("duration", "max"),
        first_s=("start", "min"),
    )
    return summary[summary["count"] >= min_repeats].sort_values("first_s")
