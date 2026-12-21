"""Trajectory event extraction. No clock program, image or lamp input."""

import numpy as np
import pandas as pd


def features(rows):
    events = []
    disruptions = []
    for q in rows:
        a = q.get("zone_in")
        b = (q.get("zone_out") or "").lstrip("_")
        if not a or a.startswith("_") or not b or a == b:
            continue
        samples = q.get("detections") or []
        if len(samples) < 4:
            continue
        t = np.array([v["millis"] * 0.001 for v in samples])
        if np.any(np.diff(t) <= 0) or np.any(np.diff(t) > 2.1):
            continue
        z = np.array([v.get("zone") == a for v in samples])
        if not z.any():
            continue
        ix = np.where(z)[0][-1] + 1
        if ix == len(samples) or ix < 2:
            continue
        speed = np.array([float(v.get("speed") or 0) for v in samples]) / 3.6
        if not np.isfinite(speed).all():
            continue
        tc = (t[ix] + t[ix - 1]) / 2
        stopped = (speed <= 0.8) & z
        starts = np.where(np.diff(np.r_[0, stopped]) > 0)[0]
        ends = np.where(np.diff(np.r_[stopped, 0]) < 0)[0]
        hold = [(i, j) for i, j in zip(starts, ends) if t[j] - t[i] >= 1.5]
        start = wait = lag = 0.0
        if hold:
            i, j = hold[-1]
            wait = t[j] - t[i]
            lag = tc - t[j]
            if lag < 14:
                start = t[j] - 0.25 - max(0.0, lag - 2.0) * 0.85
            for i, j in hold:
                disruptions.append(
                    (a + b, t[i], t[j], t[j] - t[i], q.get("id"), "before")
                )
        # Stoppage beyond the entry line must not be used as evidence for red.
        after = (speed <= 0.8) & (np.arange(len(t)) >= ix)
        for i, j in zip(
            np.where(np.diff(np.r_[0, after]) > 0)[0],
            np.where(np.diff(np.r_[after, 0]) < 0)[0],
        ):
            if t[j] - t[i] >= 8:
                disruptions.append(
                    (a + b, t[i], t[j], t[j] - t[i], q.get("id"), "after")
                )
        events.append([a + b, tc, start, wait, lag, q.get("id")])
    e = pd.DataFrame(
        events, columns=["movement", "cross", "release", "wait", "lag", "vehicle"]
    )
    h = pd.DataFrame(
        disruptions, columns=["movement", "begin", "end", "wait", "vehicle", "position"]
    )
    return e, h
