"""Conservative screening for four-leg through-movement research exports."""
from collections import Counter

def assess_coverage(tracks, period_s, green_sets, min_tracks=8, min_cycles=4):
    through = ("N->S", "S->N", "E->W", "W->E")
    counts = Counter()
    ts = []
    bins = {leg: set() for leg in through}
    for v in tracks:
        det = v.get("detections") or []
        if not det:
            continue
        leg = f"{v.get('zone_in')}->{(v.get('zone_out') or '').lstrip('_')}"
        if leg in bins:
            counts[leg] += 1
            ts.append((leg, det[-1]["millis"]/1000))
    if period_s and period_s > 0 and ts:
        origin = min(t for _,t in ts)
        for leg,t in ts:
            bins[leg].add(int((t-origin)//period_s))
    green = {leg for phase in green_sets for leg in phase}
    missing = [k for k in through if counts[k] < min_tracks or
               len(bins[k]) < min_cycles or k not in green]
    return {"status": "INSUFFICIENT" if missing else "REVIEW",
            "weak_or_absent": missing, "n": dict(counts),
            "occupied_periods": {k: len(v) for k,v in bins.items()}}
