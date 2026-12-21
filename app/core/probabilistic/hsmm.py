"""Trajectory-only explicit-duration semi-Markov forward recursion (one-second grid)."""

from copy import deepcopy
from collections import defaultdict
import numpy as np
from .filter import learn, difference, PhaseFilter

THROUGH = ("NS", "SN", "EW", "WE")


def topology(events, *, candidates=None):
    if candidates is None:
        candidates = learn(events)
    if not candidates:
        return None
    d = deepcopy(candidates[0])
    p = d["period"]
    f = d["profiles"]
    starts = sorted({v["start"] for v in f.values()})
    if len(starts) < 2:
        return None
    support = {}
    weak = []
    for m in THROUGH:
        if m not in f:
            continue
        pos = starts.index(f[m]["start"])
        a = starts[pos]
        b = starts[(pos + 1) % len(starts)]
        c = starts[(pos + 2) % len(starts)]
        gap = (b - a) % p
        # A later release of the opposite approach need not terminate this one.
        if len(starts) < 3 or m[::-1] not in f or f[m[::-1]]["start"] != b:
            continue
        if any(w in f and f[w]["start"] == b for w in THROUGH if w[0] not in m):
            continue
        late = [
            r["cross"]
            for r in events
            if r["move"] == m and -2 <= difference(r["cross"] - b, p) < (c - b) % p - 3
        ]
        repeat = len(set(round((t - b) / p) for t in late))
        deep = sum(difference(t - b, p) > 3 for t in late)
        extended = repeat >= 3 and deep >= 1
        support[m] = dict(nearby_cycles=repeat, inside=deep, extended=extended)
        f[m]["width"] = round(gap + ((c - b) % p if extended else 0) - 5, 3)
    # A two-stage topology allows a weak proxy if we actually saw the movement
    # and turns from the same approach in multiple cycles. Never fill an empty arm.
    for m in THROUGH:
        if len(starts) != 2 or m in f or m[::-1] not in f:
            continue
        peer = f[m[::-1]]
        a = peer["start"]
        obs = [r for r in events if r["move"][0] == m[0]]
        ok = [r for r in obs if -2 <= (r["cross"] - a + 2) % p - 2 <= peer["width"] + 2]
        if (
            len(ok) >= 3
            and len(ok) >= 0.8 * len(obs)
            and any(r["move"] == m for r in ok)
            and len({int((r["cross"] - a + 2) // p) for r in ok}) >= 2
        ):
            f[m] = dict(peer, strength=0.38, n=sum(r["move"] == m for r in ok))
            weak.append(m)
    stages = []
    for i, a in enumerate(starts):
        span = (starts[(i + 1) % len(starts)] - a) % p
        gap = min(5, round(span / 3))
        for shift, duration, kind in [
            (0, span - gap, "service"),
            (span - gap, gap, "clearance"),
        ]:
            mid = a + shift + duration / 2
            active = sorted(
                m for m, v in f.items() if (mid - v["start"]) % p < v["width"]
            )
            stages.append(
                dict(
                    start=round((a + shift) % p, 3),
                    duration=round(duration, 3),
                    active=active,
                    kind=kind,
                )
            )
    d.update(stages=stages, support=support, indirect=weak)
    return d


def duration_law(phase):
    mu = phase["duration"]
    normal = phase["kind"] == "service"
    durations = np.arange(1, int(np.ceil(mu)) + (37 if normal else 4))

    def bell(center, sd):
        w = np.exp(-0.5 * ((durations - center) / sd) ** 2)
        return w / w.sum()

    law = (
        0.94 * bell(mu, 1.35) + 0.04 * bell(mu + 10, 6) + 0.02 * bell(mu * 0.70, 2.2)
        if normal
        else bell(mu, 0.72)
    )
    law[durations < max(1, int(mu * 0.4))] = 0
    return law / law.sum()


class HSMM:
    """Posterior over phase and elapsed time. Old published answers never change."""

    def __init__(self, history=()):
        self.events = list(history)
        self.time = max((r["available"] for r in history), default=None)
        self.plan = None
        self.last_fit = None
        self.last = {}
        self.tick = None
        if history:
            self.plan = topology(history)
        if self.plan:
            self.configure()

    def configure(self):
        plan = self.plan
        self.period = plan["period"]
        self.stages = plan["stages"]
        self.starts = np.array([v["start"] for v in self.stages])
        laws = [duration_law(s) for s in self.stages]
        n = max(map(len, laws))
        self.age = np.arange(n)
        self.survive = np.zeros((len(laws), n))
        self.end = np.ones_like(self.survive)
        for i, q in enumerate(laws):
            tail = q[::-1].cumsum()[::-1]
            self.survive[i, : len(q)] = tail
            self.end[i, : len(q)] = np.divide(
                q, tail, out=np.ones_like(q), where=tail > 0
            )
        self.stay = 1 - self.end
        self.mask = {
            m: np.array([float(m in s["active"]) for s in self.stages])
            for m in plan["profiles"]
        }
        self.tick = None
        self.trace = {}
        self.likelihood = {}

    def initial(self, t):
        dt = difference(t - self.starts[:, None] - self.age, self.period)
        a = self.survive * (np.exp(-0.5 * (dt / 2.5) ** 2) + 0.002)
        return a / a.sum()

    def advance(self, a, t):
        # Hazard is P(D=e+1|D>e). The next stage is cyclic. A soft clock
        # prior on new boundaries limits diffusion during long empty gaps.
        b = np.empty_like(a)
        b[:, 1:] = a[:, :-1] * self.stay[:, :-1]
        drift = difference(t - self.starts, self.period)
        anchor = 0.16 + 0.84 * np.exp(-0.5 * (drift / 3.5) ** 2)
        b[:, 0] = np.roll((a * self.end).sum(axis=1), 1) * anchor
        return b / b.sum()

    def observe(self, r, t):
        m = r["move"]
        if m not in self.mask:
            return t
        w = self.plan["profiles"][m]["strength"]
        if r["cross"] - self.last.get(m, -1e10) < 2:
            w *= 0.25
        self.last[m] = max(r["cross"], self.last.get(m, -1e10))
        if r["wait"] > self.period * 1.2:
            w *= 0.15
        green = self.mask[m][:, None]
        terms = [(r["cross"], (0.23 + green) ** w)]
        if r["release"] is not None:
            onset = green * (1 - np.roll(green, 1, axis=0))
            terms.append(
                (
                    r["release"] + 1,
                    (0.22 + onset * np.exp(-0.5 * ((self.age - 1) / 2.8) ** 2)) ** w,
                )
            )
        start = t
        for stamp, factor in terms:
            k = min(t, round(stamp))
            if k - 1 not in self.trace and k <= self.tick:
                continue
            u = self.likelihood.get(k, 1.0) * factor
            self.likelihood[k] = np.maximum(u / u.max(), 1.0e-12)
            start = min(start, k)
        return start

    def step(self, t, new=()):
        if not np.isfinite(t) or (self.time is not None and t <= self.time):
            raise ValueError("non-monotone time")
        new = list(new)
        for r in new:
            if not (
                r["cross"] <= r["available"] <= t
                and (self.time is None or r["available"] > self.time)
                and (r["release"] is None or r["release"] <= r["available"])
            ):
                raise ValueError("unavailable event")
        self.events.extend(new)
        self.time = t
        if self.last_fit is None:
            self.last_fit = t
        if t - self.last_fit >= 30:
            self.last_fit = t
            self.events = [e for e in self.events if e["available"] >= t - 1000]
            if not self.plan or (
                len(self.events) >= 40
                and self.events[-1]["available"] - self.events[0]["available"] > 420
            ):
                candidate = topology(self.events)
                if candidate and (
                    not self.plan
                    or (
                        candidate["score"] > 0.75
                        and abs(candidate["period"] - self.period) > 4
                    )
                ):
                    self.plan = candidate
                    self.configure()
        if not self.plan:
            return {}
        now = round(t)
        if self.tick is None or now - self.tick > 60:
            self.tick = now - 40
            self.trace = {self.tick: self.initial(self.tick)}
            self.likelihood = {}
        start = self.tick + 1
        for r in sorted(new, key=lambda z: z["available"]):
            start = min(start, self.observe(r, now))
        for k in range(start, now + 1):
            a = self.advance(self.trace[k - 1], k)
            if k in self.likelihood:
                a *= self.likelihood[k]
                a /= a.sum()
            self.trace[k] = a
        self.tick = now
        for k in list(self.trace):
            if k < now - 45:
                del self.trace[k]
                self.likelihood.pop(k, None)
        return self.read(t)

    def state(self, t):
        if self.tick is None:
            return None
        if t < self.time or t > self.time + 300:
            raise ValueError("forecast horizon")
        a = self.trace[self.tick]
        for k in range(self.tick + 1, round(t) + 1):
            a = self.advance(a, k)
        return a.sum(axis=1)

    def read(self, t):
        z = self.state(t)
        if z is None:
            return {}
        return {
            m: round(
                float(0.5 + (v @ z - 0.5) * self.plan["profiles"][m]["strength"]), 6
            )
            for m, v in self.mask.items()
        }

    def groups(self):
        if self.tick is None:
            return []
        return [
            dict(stage=i, active=s["active"], kind=s["kind"], weight=round(float(w), 7))
            for i, (s, w) in enumerate(zip(self.stages, self.state(self.time)))
        ]


def fixed_with_topology(events):
    base = PhaseFilter(events)
    plan = topology(events)
    if plan:
        for h in base.filters:
            if h["period"] == plan["period"]:
                h["profiles"] = deepcopy(plan["profiles"])
    return base
