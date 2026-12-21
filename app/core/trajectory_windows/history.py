"""Exploratory offline imputation from an earlier recording of the SAME site.
Lamp/color streams are deliberately not accepted. Never marks imputed states as observed."""

from .reconstruct import infer, group, features, signed
import numpy as np
from pathlib import Path
import json, sys, gzip


def transfer(earlier, now):
    old = infer(earlier)
    new = infer(now)
    times = new.get("timing")
    prior = old.get("timing")
    out = dict(
        status="INSUFFICIENT",
        movements={},
        anomalies=[],
        hardware="UNVERIFIED",
        method="history_imputation",
        **{"from": new.get("from", 0), "to": new.get("to", 0)},
    )
    if (
        old.get("status") != "REVIEW"
        or not times
        or not prior
        or old.get("to", 0) >= new.get("from", 0)
    ):
        return out
    p = prior["period"]
    q = times["period"]
    if (
        min(prior["strength"], times["strength"]) < 0.14
        or abs(q - p) > 0.05 * p
        or min(prior["cycles"], times["cycles"]) < 3.8
    ):
        return out
    if sum(x["kind"] == "INTERVAL_CHANGE" for x in new["anomalies"]) >= 2:
        return out
    e, _ = features(now)
    for k, r in old["movements"].items():
        if new["movements"].get(k, {}).get("windows"):
            continue
        if r["status"] != "ESTIMATE" or len(r["windows"]) < 4:
            continue
        g = e[e.movement == k]
        pulses = np.array([v for v, _ in group(g.release[g.release > 0] + 0.25, 7)])
        if len(pulses) < 2 or len(g) < 3:
            continue
        length = np.array([b - a for a, b in r["windows"]])
        med = np.median(length)
        if np.ptp(length) > 7 or med > p * 0.7:
            continue
        base = pulses[0]
        if np.max(abs(signed(pulses - base, q))) > 6:
            continue
        # Interpolate sparse starts using only recent vehicle releases.
        ref = base + np.median(signed(pulses - base, q))
        phase = (g.cross.to_numpy() - ref + 3) % q - 3
        if (phase <= med + 3).mean() < 0.8:
            continue
        if any(x["movement"] == k for x in new["anomalies"]):
            continue
        starts = np.arange(ref + np.ceil((out["from"] - ref) / q) * q, out["to"], q)
        out["movements"][k] = dict(
            status="HISTORY_ONLY",
            windows=[[round(a, 2), round(a + med, 2)] for a in starts],
            anchor_count=len(pulses),
            support_prior=len(r["windows"]),
            median_duration=float(med),
        )
    if out["movements"]:
        out["status"] = "HISTORY_ONLY"
    return out


if __name__ == "__main__":

    def load(f):
        with gzip.open(f, "rt") if f.endswith(".gz") else open(f) as h:
            return json.load(h)

    a, b, dest = sys.argv[1:]
    out = transfer(load(a), load(b))
    Path(dest).write_text(json.dumps(out, indent=2))
