"""Trajectory-only online refitting. Inputs are Discharge events in seconds."""

from collections import defaultdict
from copy import deepcopy
import numpy as np
from .filter import PhaseFilter, difference, learn
from .hsmm import HSMM, topology
from .period import ranking


def cycles(events):
    """One vote per start burst and movement. De-emphasize a queue's tail."""
    by = defaultdict(list)
    for e in events:
        if e["release"] is not None and e["wait"] >= 2:
            by[e["move"]].append(e["release"])
    result = []
    for m, ts in by.items():
        group = []
        for u in sorted(ts):
            if group and u - group[0] > 13:
                result.append((m, float(np.quantile(group, 0.25)), len(group)))
                group = []
            group.append(u)
        if group:
            result.append((m, float(np.quantile(group, 0.25)), len(group)))
    return sorted(result, key=lambda a: a[1])


def intervals(waves):
    last = {}
    out = []
    for m, u, n in waves:
        if m in last:
            out.append((m, u - last[m]))
        last[m] = u
    return out


def harmonic_allowed(candidate, prior, waves):
    # A true halving must show starts on consecutive shorter cycles, across approaches.
    ratio = candidate / prior
    if 0.65 < ratio < 1.65:
        return True
    pairs = [
        (m, dt)
        for m, dt in intervals(waves)
        if abs(dt - candidate) <= max(4, 0.07 * candidate)
    ]
    return len(pairs) >= 5 and len({m[0] for m, _ in pairs}) >= 2


def select_period(events, prior):
    if (
        len(events) < 6
        or events[-1]["available"] - events[0]["available"] < 1.7 * prior
    ):
        return None
    waves = cycles(events)
    gaps = intervals(waves)
    ranked = ranking(events)
    candidates = set(p for p, _ in ranked)
    candidates.add(prior)
    for m, dt in gaps:
        if 40 <= dt <= 180:
            candidates.add(round(dt))
    # Compare both harmonics even if the top five spectral peaks are adjacent.
    for p in list(candidates):
        if 2 * p <= 180:
            candidates.add(2 * p)
        if p >= 80:
            candidates.add(round(p / 2))
    peak = ranked[0][1]
    if peak < 0.23:
        return None
    rates = {p: s for p, s in ranked}
    best = None
    for p in sorted(candidates):
        if not harmonic_allowed(p, prior, waves):
            continue
        matching = [(m, dt) for m, dt in gaps if abs(dt - p) <= max(4, 0.06 * p)]
        arms = len({m[0] for m, dt in matching})
        # The prior can survive a temporary loss of evidence. A new period needs support.
        if (
            p != prior
            and (arms < 2 or len(matching) < 3)
            and (len(events) < 12 or rates.get(p, 0) < 0.60)
        ):
            continue
        vote = sum(np.exp(-0.5 * ((dt - p) / 3.3) ** 2) for _, dt in matching)
        value = rates.get(p, 0) + 0.32 * min(vote / 6, 1) + (0.025 if p == prior else 0)
        if best is None or value > best[0]:
            best = (value, p, arms, len(matching))
    if best is None or best[0] < 0.48:
        return None
    return best[1:]


def initial_plan(events):
    candidates = learn(events)
    if not candidates:
        return None
    original = candidates[0]["period"]
    vote = select_period(events, original)
    if vote and vote[1] >= 2 and vote[2] >= 5 and not 0.65 < vote[0] / original < 1.65:
        alt = [v for v in candidates if abs(v["period"] - vote[0]) <= 3]
        if alt:
            candidates = alt
    return topology(events, candidates=candidates)


def lag_model(plan, events):
    """Robust early-vs-typical restart gap. No external timing information."""
    pp = plan["period"]
    residuals = defaultdict(list)
    for e in events:
        f = plan["profiles"].get(e["move"])
        if f and e["release"] is not None and 2 <= e["wait"] < 1.2 * pp:
            d = difference(e["release"] - f["start"], pp)
            if abs(d) < 9:
                residuals[f["start"]].append(d)
    return {
        start: round(float(np.clip(0.4 - np.quantile(ds, 0.20), 0.25, 3.0)), 3)
        for start, ds in residuals.items()
        if len(ds) >= 5
    }


def mapped(base, p, shift, lag):
    """Preserve overlap, phase order and clearance under an affine clock change."""
    plan = deepcopy(base)
    ratio = p / base["period"]
    plan["period"] = p
    for s in plan["stages"]:
        s["start"] = (s["start"] * ratio + shift) % p
        s["duration"] *= ratio
    for f in plan["profiles"].values():
        f["start"] = (f["start"] * ratio + shift) % p
        f["width"] *= ratio
    # Advance only a start, never advance an ending transition.
    for i, s in enumerate(plan["stages"]):
        if s["kind"] != "service":
            continue
        prev = plan["stages"][i - 1]
        lead = min(
            lag.get(base["stages"][i]["start"], 0), max(0, prev["duration"] - 1.6)
        )
        s["start"] = (s["start"] - lead) % p
        s["duration"] += lead
        prev["duration"] -= lead
        for m in set(s["active"]) - set(prev["active"]):
            f = plan["profiles"][m]
            f["start"] = (f["start"] - lead) % p
            f["width"] += lead
    return plan


def align(base, p, events, t):
    recent = []
    for m, u, n in cycles(events):
        f = base["profiles"].get(m)
        if not f or u < t - 1.35 * p or f["strength"] < 0.5:
            continue
        recent.append(((u - f["start"] * p / base["period"]) % p, m, n, u))
    if len(recent) < 2:
        return None
    xs = np.array([v[0] for v in recent])
    w = np.array(
        [min(1.7, 0.7 + 0.3 * n) * np.exp((u - t) / p) for _, m, n, u in recent]
    )
    dist = difference(xs[:, None] - xs, p)
    origin = xs[(np.exp(-0.5 * (dist / 5) ** 2) @ w).argmax()]
    err = difference(xs - origin, p)
    mask = abs(err) < min(12, 0.12 * p)
    if (
        len({v[1][0] for v, ok in zip(recent, mask) if ok}) < 2
        or w[mask].sum() < 0.52 * w.sum()
    ):
        return None
    return float((origin + np.average(err[mask], weights=w[mask])) % p)


class Resilient:
    """Shared causal plan selection with distinct Bayesian and HSMM posteriors."""

    def __init__(self, history=(), *, delay=True):
        self.events = list(history)
        self.time = self.events[-1]["available"] if self.events else None
        self.last_check = None
        self.base = None
        self.delay = delay
        self.pending = None
        self.last_discovery = None
        self.proposed = None
        self.updates = []
        self.last_seen = {}
        self.last_pass = None
        for r in self.events:
            self.last_seen[r["move"]] = max(
                self.last_seen.get(r["move"], -1e20), r["available"]
            )
            self.last_pass = r["available"]
        if history:
            self._bootstrap()

    def _bootstrap(self):
        plan = initial_plan(self.events)
        if not plan:
            return
        self.base = plan
        self.lag = lag_model(plan, self.events) if self.delay else {}
        self._install(plan["period"], 0.0, "initial")

    def _install(self, p, shift, reason):
        self.p, self.shift = p, shift
        self.plan = mapped(self.base, p, shift, self.lag)
        self.b = PhaseFilter()
        h = deepcopy(self.plan)
        x = np.arange(p)
        w = np.exp(-0.5 * (difference(x, p) / 2.6) ** 2)
        h.update(offset=x, prob=0.92 * w / w.sum() + 0.08 / p)
        self.b.filters = [h]
        self.h = HSMM()
        self.h.plan = self.plan
        self.h.configure()
        self.pending = None
        self.updates.append(
            dict(time=self.time, period=p, reason=reason, shift=round(shift, 3))
        )
        del self.updates[:-128]

    def _discover(self, t):
        """Require two successive checks a cycle apart before replacing the stage set."""
        if self.last_discovery is not None and t - self.last_discovery < self.p:
            return False
        self.last_discovery = t
        data = [r for r in self.events if r["available"] >= t - 6 * self.p]
        straight = {"SN", "NS", "WE", "EW"}
        known = straight.intersection(self.base["profiles"])
        if not (straight.intersection(e["move"] for e in data) - known):
            return False
        plan = initial_plan(data)
        if not plan or abs(plan["period"] - self.p) > 3:
            self.proposed = None
            return False
        # A silent approach must not be deleted just because other movements changed.
        new = straight.intersection(plan["profiles"])
        if not known < new or any(plan["profiles"][m]["n"] < 5 for m in new - known):
            self.proposed = None
            return False
        if self.proposed != new:
            self.proposed = new
            return False
        self.proposed = None
        self.base = plan
        self.lag = lag_model(plan, data) if self.delay else {}
        self._install(plan["period"], 0.0, "discovery")
        return True

    def _refit(self, t):
        self.events = [e for e in self.events if e["available"] >= t - 950]
        if self.base is None:
            if (
                len(self.events) >= 20
                and self.events[-1]["available"] - self.events[0]["available"] > 360
            ):
                self._bootstrap()
            return
        if self._discover(t):
            return
        short = [e for e in self.events if e["available"] >= t - 3.15 * self.p]
        proposal = select_period(short, self.p)
        p = self.p
        exact = False
        if proposal and 0 < abs(proposal[0] - self.p) < 4:
            matches = [
                m for m, dt in intervals(cycles(short)) if abs(dt - proposal[0]) < 0.7
            ]
            exact = len(matches) >= 4 and len({m[0] for m in matches}) >= 2
        if proposal and (abs(proposal[0] - self.p) >= 4 or exact):
            candidate, arms, n = proposal
            if (
                self.pending
                and t - self.pending[1] < 55
                and abs(self.pending[0] - candidate) <= 3
            ):
                if t - self.pending[1] >= 16:
                    p = candidate
            else:
                self.pending = (candidate, t)
        else:
            self.pending = None
        offset = align(self.base, p, short, t)
        if offset is None:
            return
        if p != self.p:
            self._install(p, offset, "period")
        elif abs(difference(offset - self.shift, p)) >= 4.0:
            self._install(p, offset, "offset")

    def step(self, t, new=()):
        new = list(new)
        if not np.isfinite(t) or (self.time is not None and t <= self.time):
            raise ValueError("non-monotone time")
        for r in new:
            if not (
                r["cross"] <= r["available"] <= t
                and (self.time is None or r["available"] > self.time)
                and (r["release"] is None or r["release"] <= r["available"])
            ):
                raise ValueError("unavailable event")
        self.time = t
        new.sort(key=lambda e: e["available"])
        self.events.extend(new)
        for r in new:
            self.last_seen[r["move"]] = max(
                self.last_seen.get(r["move"], -1e20), r["available"]
            )
            self.last_pass = max(r["available"], self.last_pass or r["available"])
        if self.last_check is None or t - self.last_check >= 10:
            self.last_check = t
            self._refit(t)
        if not self.base:
            return self.read(t)
        corrected = []
        for r in new:
            f = self.base["profiles"].get(r["move"])
            if f and r["release"] is not None:
                r = dict(r, release=r["release"] - self.lag.get(f["start"], 0))
            corrected.append(r)
        for model in (self.b, self.h):
            # External refitting owns the template. Subfilters only update the posterior.
            model.last_fit = t
            model.events.clear()
            model.step(t, corrected)
        return self.read(t)

    def read(self, t):
        if self.time is None or not self.time <= t <= self.time + 300:
            raise ValueError("forecast horizon")
        if not self.base or self.last_pass is None or self.time - self.last_pass > 180:
            return {"bayes_v2": {}, "hsmm_v2": {}}
        ans = {}
        for name, model in [("bayes_v2", self.b), ("hsmm_v2", self.h)]:
            out = {}
            for m, prob in model.read(t).items():
                age = max(0, t - self.last_seen.get(m, -1e20) - 2 * self.p)
                if age < 4 * self.p:
                    out[m] = round(0.5 + (prob - 0.5) * float(np.exp(-age / self.p)), 6)
            ans[name] = out
        return ans
