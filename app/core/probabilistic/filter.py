"""Trajectory only. Bayesian filter on (candidate period, clock offset).
A stored template represents possible green intervals per movement, never lamp truth.
"""

from collections import defaultdict
import numpy as np
from scipy.special import expit

from .period import ranking


def difference(x, p):
    return (x + p / 2) % p - p / 2


def onset(g, p):
    c = np.array([r["cross"] for r in g])
    rel = np.array([r["release"] for r in g if r["release"] is not None])
    if len(c) < 3 or np.ptp(c) < 0.95 * p:
        return None

    # Prefer bursts after a real stop. Multiple cars in a burst count once.
    def peak(a, width):
        d = difference(a[:, None] - a, p)
        support = np.exp(-0.5 * (d / width) ** 2).sum(axis=0)
        anchor = a[support.argmax()]
        local = difference(a - anchor, p)
        return (anchor + np.median(local[abs(local) <= width * 1.6])) % p

    if len(rel) >= 2 and np.ptp(rel) > 0.6 * p:
        start = peak(rel, 4.0)
        if np.mean(abs(difference(rel - start, p)) < 7) < 0.52:
            return None
        certainty = min(0.98, 0.72 + 0.04 * len(rel))
    else:
        if len(c) < 4:
            return None
        u = np.sort(c % p)
        gaps = np.diff(np.r_[u, u[0] + p])
        if max(gaps) < 0.30 * p:
            return None
        start = (u[(np.argmax(gaps) + 1) % len(u)] - 3.0) % p
        if len(rel) and abs(difference(rel[0] - start, p)) < 7:
            start = rel[0] % p
        certainty = min(0.88, 0.52 + 0.03 * len(c))
    return float(start), float(certainty)


def build(events, p):
    by = defaultdict(list)
    for r in events:
        by[r["move"]].append(r)
    raw = {}
    for m, g in by.items():
        val = onset(g, p)
        if val:
            raw[m] = val
    if not raw:
        return {}
    # Repeated starts close together support a shared boundary. No auto-fill of an unseen movement.
    centers = []
    for m, (x, w) in sorted(raw.items(), key=lambda z: -z[1][1]):
        if any(abs(difference(a - x, p)) < 9 for a in centers):
            continue
        support = [
            (difference(a - x, p), b * b)
            for a, b in raw.values()
            if abs(difference(a - x, p)) < 7
        ]
        centers.append(
            float(
                (
                    x
                    + np.average(
                        [v[0] for v in support], weights=[v[1] for v in support]
                    )
                )
                % p
            )
        )
    if len(centers) < 2:
        return {}
    templates = {}
    for m, (x, w) in raw.items():
        start = min(centers, key=lambda a: abs(difference(a - x, p)))
        candidates = sorted((a - start) % p for a in centers if (a - start) % p > 8)
        if not candidates:
            continue
        c = np.array([r["cross"] for r in by[m]])
        lag = (c - start + 4) % p - 4
        stop = candidates[0]
        for j, v in enumerate(candidates[1:]):
            cont = (lag > stop + 1) & (lag < v - 1)
            if cont.sum() >= max(3, len(c) * 0.16) and np.ptp(c[cont]) > p * 0.7:
                stop = v
            else:
                break
        supported = (lag <= stop + 2).mean()
        if supported < 0.55:
            continue
        gap = 5.0
        if len(c) >= 25 and 2 < stop - np.quantile(lag, 0.97) < 10:
            gap = np.clip(0.5 * gap + 0.5 * (stop - np.quantile(lag, 0.97)), 3, 8)
        width = stop - gap
        if width < 5 or width > 0.87 * p:
            continue
        templates[m] = dict(
            start=round(start, 3),
            width=round(float(width), 3),
            strength=round(float(w * min(1, supported + 0.06)), 3),
            n=len(c),
        )
    return templates


def learn(events):
    if len(events) < 12:
        return []
    ordered = ranking(events)
    result = []
    for p, s in ordered:
        if s < 0.20 or s < ordered[0][1] - 0.23:
            continue
        if any(abs(p - t["period"]) <= 3 for t in result):
            continue
        if (
            max(r["available"] for r in events) - min(r["available"] for r in events)
            < 2.35 * p
        ):
            continue
        profiles = build(events, p)
        if len(profiles) < 2:
            continue
        supported = sum(v["n"] * v["strength"] for v in profiles.values()) / len(events)
        # Prefer explanations that retain repeated held-out-like passages, not a short harmonic.
        # Each observed movement contributes even when candidate lacks a template.
        hit = 0.0
        for r in events:
            fit = profiles.get(r["move"])
            if fit is not None:
                hit += float(service(r["cross"], fit, p, 1.8)) - 0.35 * fit["width"] / p
        result.append(
            dict(
                period=p,
                score=round(0.67 * s + supported * 0.38 + 0.45 * hit / len(events), 5),
                profiles=profiles,
            )
        )
    return sorted(result, key=lambda r: -r["score"])[:3]


def service(t, fit, p, blur):
    d = np.abs(difference(t - fit["start"] - fit["width"] / 2, p))
    return expit((fit["width"] / 2 - d) / blur)


class PhaseFilter:
    """Use only previously available events. A discontinuity in a recording needs a fresh session."""

    def __init__(self, history=(), adapt=True):
        self.adapt = adapt
        self.events = list(history)
        self.time = max((v["available"] for v in history), default=None)
        self.filters = []
        self.last_event = {}
        self.last_fit = None
        self.buffers = {}
        if history:
            self._fit(self.events)

    def _fit(self, events):
        designs = learn(events)
        if not designs:
            return
        self.filters = []
        for d in designs:
            p = d["period"]
            off = np.arange(p)
            prior = np.exp(-0.5 * (difference(off, p) / 2.75) ** 2)
            weight = np.exp(16 * (d["score"] - designs[0]["score"]))
            d.update(offset=off, prob=weight * (0.88 * prior / prior.sum() + 0.12 / p))
            self.filters.append(d)
        self._normalize()

    def _normalize(self):
        z = sum(h["prob"].sum() for h in self.filters)
        for h in self.filters:
            h["prob"] /= z

    def _advance(self, t):
        elapsed = 0 if self.time is None else t - self.time
        if elapsed < 0:
            raise ValueError("time reversal")
        if self.filters and self.adapt and elapsed > 0:
            dt = min(elapsed, 60.0)
            for h in self.filters:
                a = h["prob"]
                p = h["period"]
                # Ordinary jitter, delay of the program and a low-probability jump.
                diffusion = min(0.34, 0.032 * dt)
                delayed = min(0.14, 0.0025 * dt)
                jump = min(0.12, 0.0009 * dt)
                b = (1 - diffusion - delayed - jump) * a + 0.5 * diffusion * (
                    np.roll(a, 1) + np.roll(a, -1)
                )
                b += (
                    delayed * (np.roll(a, 4) + np.roll(a, 10) + np.roll(a, 20)) / 3
                    + jump * a.sum() / p
                )
                h["prob"] = b
        self.time = t

    def step(self, t, new=(), forecast=0):
        if not np.isfinite(t) or not np.isfinite(forecast) or forecast < 0:
            raise ValueError("invalid time")
        if self.time is not None and t <= self.time:
            raise ValueError("non-monotone input")
        new = list(new)
        for e in new:
            if not (
                (self.time is None or self.time < e["available"])
                and e["cross"] <= e["available"] <= t
            ):
                raise ValueError("late or future event")
            if e["release"] is not None and e["release"] > e["available"]:
                raise ValueError("future release")
        self._advance(t)
        for e in sorted(new, key=lambda r: r["available"]):
            m = e["move"]
            self.events.append(e)
            if not self.adapt:
                continue
            last = self.last_event.get(m, -1e20)
            burst = 0.24 if e["cross"] - last < 2 else 1.0
            self.last_event[m] = max(last, e["cross"])
            for h in self.filters:
                fit = h["profiles"].get(m)
                if fit is None:
                    continue
                off = h["offset"]
                p = h["period"]
                q = fit["strength"]
                c = service(e["cross"] - off, fit, p, 1.9)
                green = 0.23 + 0.77 * c / max(0.15, fit["width"] / p)
                if e["release"] is not None:
                    d = difference(e["release"] - off - fit["start"], p)
                    release = 0.16 + 0.84 * p / (3.5 * np.sqrt(2 * np.pi)) * np.exp(
                        -0.5 * (d / 3.5) ** 2
                    )
                    like = green**0.28 * release**0.72
                else:
                    like = green
                if e["wait"] > 1.2 * p:
                    like = 0.9 + 0.1 * like
                h["prob"] *= like ** (q * burst)
            self._normalize()
        if self.last_fit is None:
            self.last_fit = t
        if t - self.last_fit >= 30:
            self.last_fit = t
            recent = [r for r in self.events if r["available"] >= t - 840]
            if not self.filters:
                self._fit(recent)
            elif (
                self.adapt
                and len(recent) >= 35
                and recent[-1]["available"] - recent[0]["available"] > 380
            ):
                proposals = learn(recent)
                if (
                    proposals
                    and proposals[0]["score"] > 0.67
                    and abs(proposals[0]["period"] - self.filters[0]["period"]) > 4
                ):
                    self._fit(recent)
            self.events = recent
        return self.read(t + forecast)

    def read(self, t):
        out = defaultdict(float)
        mass = defaultdict(float)
        for h in self.filters:
            p = h["period"]
            a = h["prob"]
            for m, fit in h["profiles"].items():
                pr = service(t - h["offset"], fit, p, 1.5)
                out[m] += float(a @ pr) * fit["strength"] + 0.5 * a.sum() * (
                    1 - fit["strength"]
                )
                mass[m] += float(a.sum())
        return {
            k: round(float(v + 0.5 * (1 - mass[k])), 6)
            for k, v in out.items()
            if mass[k] >= 0.35
        }

    def describe(self):
        return [
            dict(
                period=h["period"],
                probability=float(h["prob"].sum()),
                profiles=h["profiles"],
            )
            for h in self.filters
        ]
