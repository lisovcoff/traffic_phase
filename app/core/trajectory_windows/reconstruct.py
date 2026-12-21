"""Offline movement-service reconstruction. Only completed, timestamped trajectories enter.
Predictions describe observed service, not certified lamp states or controller programs."""

import json, sys, gzip
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.ndimage import gaussian_filter1d

from .events import features


def group(t, band=6.0):
    v = np.sort(np.array(t, float))
    if not len(v):
        return []
    result = []
    l = 0
    for j in range(1, len(v) + 1):
        if j == len(v) or v[j] - v[l] > band:
            result.append((float(np.median(v[l:j])), j - l))
            l = j
    return result


def estimate_period(e, low=40, high=200):
    if len(e) < 12:
        return None
    origin = e.cross.min() - 20
    # Positive autocorrelation of smoothed passages and capped queue-release pulses.
    L = int(np.ceil(e.cross.max() - origin)) + 4
    if L < 2 * low:
        return None
    high = min(high, int(L / 2.5))
    if high < low:
        return None
    signals = []
    weights = []
    for _, g in e.groupby("movement"):
        for data, sigma, weight in [
            (g.cross, 3.8, 1),
            (g.release[g.release > 0], 1.8, 2.4),
        ]:
            if len(data) < 3:
                continue
            y = np.bincount(
                np.clip(np.rint(data - origin).astype(int), 0, L - 1), minlength=L
            )
            y = gaussian_filter1d(y.astype(float), sigma)
            y = np.minimum(y, 1.7 / sigma)
            y -= y.mean()
            den = y @ y
            if den < 1.0e-8:
                continue
            ac = np.correlate(y, y, "full")[L - 1 :] / den
            signals.append(ac)
            weights.append(weight * min(8, np.sqrt(len(data))))
    if not signals:
        return None
    ac = np.average(signals, axis=0, weights=weights)
    lags = np.arange(low, high + 1)
    merit = ac[lags] + 0.23 * ac[2 * lags]
    j = np.argmax(merit)
    p = int(lags[j])
    r = ac[p - 1 : p + 2]
    p += float(
        np.clip(0.5 * (r[0] - r[2]) / (r[0] + r[2] - 2 * r[1] + 1e-12), -0.5, 0.5)
    )
    return dict(
        period=round(p, 3),
        strength=round(float(ac[lags[j]]), 3),
        cycles=round(L / p, 1),
    )


def signed(delta, p):
    return (delta + p / 2) % p - p / 2


def infer(records):
    e, h = features(records)
    if e.empty:
        return {
            "status": "INSUFFICIENT",
            "reason": "NO_COMPLETE_PASSAGES",
            "movements": {},
        }
    lo = int(
        min(r["detections"][0]["millis"] for r in records if r.get("detections"))
        // 1000
    )
    hi = int(
        max(r["detections"][-1]["millis"] for r in records if r.get("detections"))
        // 1000
    )
    meta = estimate_period(e)
    result = {
        "status": "INSUFFICIENT",
        "from": lo,
        "to": hi,
        "movements": {},
        "anomalies": [],
        "timing": meta,
        "hardware": "UNVERIFIED",
        "method": "offline",
    }
    if not meta or meta["strength"] < 0.10:
        return result
    p = meta["period"]
    limit = max(9, 0.115 * p)
    pulses = {}
    stable = {}
    summary = result["movements"]
    alarm = result["anomalies"]
    for w, g in e.groupby("movement"):
        pairs = group(g.release[g.release > 0] + 0.25, 7)
        reliable = [x for x, n in pairs if n >= 2]
        times = np.array([x for x, _ in pairs])
        row = dict(n=int(len(g)), waves=len(times), status="INSUFFICIENT", windows=[])
        summary[w] = row
        if len(g) < 4:
            continue
        if len(times) < 3:
            # First crossings after a large circular gap suggest a possible start.
            # Do not fill the reciprocal channel just because a head is absent.
            if len(g) < 10 or meta["cycles"] < 4:
                continue
            u = np.sort(g.cross.values % p)
            gaps = np.diff(np.r_[u, u[0] + p])
            j = int(gaps.argmax())
            onset = u[(j + 1) % len(u)]
            first = g.cross.values[(g.cross.values - onset) % p < 8]
            if gaps[j] < 0.35 * p or len(group(first, 9)) < 3:
                continue
            if len(times) and np.median(abs(signed(times - onset, p))) < 9:
                onset = float(onset + np.median(signed(times - onset, p)))
            else:
                onset -= 2.0
            origin = lo + (onset - lo) % p
            grid = np.arange(origin, hi, p)
            if len(grid) >= 3:
                row.update(status="START_ONLY", origin="PASSAGE_GAP", observed=[])
                pulses[w] = grid
                stable[w] = True
            continue
        # A distinct start must recur across cycles. A stalled lane by itself creates no phase.
        near = np.abs(signed(times[:, None] - times, p)) <= 5
        votes = near.sum(axis=0)
        anchor = times[votes.argmax()]
        centre = anchor + np.median(signed(times[near[votes.argmax()]] - anchor, p))
        if len(reliable) >= 4 and len(reliable) >= len(times) * 0.52:
            # Allow phase shift, extension and schedule changes on supported waves.
            valid = np.array(
                [x for x, n in pairs if n >= 2 or abs(signed(x - centre, p)) <= 5]
            )
            stable[w] = False
        else:
            valid = times[np.abs(signed(times - centre, p)) <= 6]
            stable[w] = True
        cleaned = []
        for x in valid:
            if not cleaned or x - cleaned[-1] > 0.40 * p:
                cleaned.append(float(x))
        if len(cleaned) < 3:
            continue
        if stable[w] and len(cleaned) < 0.5 * len(times):
            continue
        vals = np.array(cleaned)
        pulses[w] = vals
        row.update(observed=[round(x, 2) for x in cleaned], status="START_ONLY")
    # Supplement missing cycles only for a stream already supported by repeated starts.
    for w, v in list(pulses.items()):
        gap = np.diff(v)
        dev = signed(v - v[0], p)
        if stable[w] or (len(v) >= 4 and abs(dev).max() < 4.5):
            c = v[0] + np.median(dev)
            grid = (
                c
                + np.arange(int(np.floor((lo - c) / p)), int(np.ceil((hi - c) / p)) + 1)
                * p
            )
            grid = grid[(grid >= lo - 2) & (grid <= hi)]
            if stable[w]:
                pulses[w] = grid
            else:
                extra = [x for x in grid if np.min(abs(x - v)) > p * 0.42]
                pulses[w] = np.sort(np.r_[v, extra])
        for a, b in zip(v, v[1:]):
            if 0.56 * p < b - a < 1.46 * p and abs(b - a - p) > limit:
                alarm.append(
                    dict(
                        kind="INTERVAL_CHANGE",
                        movement=w,
                        from_s=round(a, 2),
                        to_s=round(b, 2),
                        deviation=round(b - a - p, 2),
                    )
                )
    all_starts = np.array(
        [x for x, _ in group([x for t in pulses.values() for x in t], 7)]
    )
    if len(all_starts) < 3:
        return result
    # Only observed departures and repeated arrival bursts determine movement groups.
    for w, seq in pulses.items():
        v = e[e.movement == w].cross.values
        on = np.unique([all_starts[np.argmin(abs(all_starts - x))] for x in seq])
        if len(on) < 3:
            continue
        # Choose the next release boundary, skipping it when flow repeatedly continues past it.
        intervals = []
        past = []
        lags = []
        for t in on:
            z = all_starts[(all_starts > t + 8) & (all_starts < t + 0.93 * p)]
            if not len(z):
                continue
            intervals.append((t, z))
            own = v[(v >= t - 2) & (v < t + 0.86 * p)] - t
            if len(own):
                lags.extend(own.tolist())
            if len(z) > 1:
                past.append(np.sum((own > z[0] - t + 2) & (own < z[1] - t - 1)) > 0)
        if len(intervals) < 2 or len(lags) < 3:
            continue
        overlap = len(past) >= 3 and np.mean(past) > 0.58
        resolved = [
            (t, z[1 if overlap and len(z) > 1 else 0] - t) for t, z in intervals
        ]
        length = float(np.median([d for _, d in resolved]))
        if length > p * 0.8:
            continue
        # A 5 s nominal transition prior is not an observed yellow/all-red duration.
        # Passage tails can support a different end, particularly for overlaps.
        delta = 5.0
        if len(lags) >= 30:
            tail = np.percentile(lags, 99)
            if 1 < length - tail < 11:
                delta = float(np.clip(length - tail + 0.1, 3, 9))
        spans = []
        dur = dict(resolved)
        for t in on:
            span = dur.get(t, length)
            if span > 1.8 * length or span < 0.52 * length:
                span = length
            if span < delta + 4:
                continue
            spans.append([round(float(t), 2), round(float(t + span - delta), 2)])
        row = summary[w]
        row.update(
            windows=spans,
            nominal_gap=round(delta, 1),
            overlap_candidate=bool(overlap),
            status="TENTATIVE" if (len(v) < 10 or row["waves"] < 4) else "ESTIMATE",
        )
    if not h.empty:
        for i in h[
            (h.wait > 1.2 * p) | ((h.position == "after") & (h.wait > 0.25 * p))
        ].itertuples():
            alarm.append(
                dict(
                    kind="LONG_STOP",
                    position=i.position,
                    movement=i.movement,
                    from_s=round(i.begin, 2),
                    to_s=round(i.end, 2),
                    duration=round(i.wait, 2),
                )
            )
    if any(v["windows"] for v in summary.values()):
        result["status"] = "REVIEW"
    return result


def predict(model, times, strict=False):
    a = pd.DataFrame(index=np.array(times))
    for k, r in model.get("movements", {}).items():
        a[k] = -1
        if not r["windows"] or (strict and r["status"] != "ESTIMATE"):
            continue
        t = a.index.to_numpy()
        start, end = r["windows"][0][0], r["windows"][-1][1]
        known = (t >= max(model["from"], start)) & (t < min(model["to"], end))
        a.loc[known, k] = 0
        for x, y in r["windows"]:
            a.loc[known & (t >= round(x)) & (t < round(y)), k] = 1
        if strict:
            for x, y in r["windows"]:
                a.loc[(abs(t - x) < 2) | (abs(t - y) < 3), k] = -1
            for z in model["anomalies"]:
                if z["movement"] == k and z["kind"] == "LONG_STOP":
                    a.loc[(t >= z["from_s"]) & (t < z["to_s"]), k] = -1
    return a


if __name__ == "__main__":
    infile, out = sys.argv[1:]
    with gzip.open(infile, "rt") if infile.endswith(".gz") else open(infile) as f:
        tracks = json.load(f)
    model = infer(tracks)
    Path(out).write_text(
        json.dumps(model, ensure_ascii=False, indent=2, allow_nan=False)
    )
