"""One-way point association. A frame is a list of car-marker positions, not pixels."""

import numpy as np
from scipy.optimize import linear_sum_assignment

GEO = {
    "len_eng": ([822, 387], [[11, 10], [-3.65, 4.1]]),
    "len_sverdl": ([883, 361], [[-10, -10], [-3.7, 5.9]]),
    "len_ent": ([606, 363], [[11, 11], [4.0, -4.8]]),
}


def approach(x, y):
    if abs(x) > abs(y) and abs(x) > 15:
        return "W" if x < 0 else "E"
    if abs(y) > abs(x) and abs(y) > 18:
        return "S" if y < 0 else "N"
    return None


class Tracker:
    def __init__(self, site):
        self.center, m = GEO[site]
        self.matrix = np.linalg.inv(m)
        self.active = {}
        self.counter = 0
        self.t = -1

    def feed(self, t, points):
        if t <= self.t:
            raise ValueError("frame time must increase")
        self.t = t
        self.active = {j: l for j, l in self.active.items() if t - l[-1][0] < 0.85}
        if not points:
            return []
        xy = (np.asarray(points) - self.center) @ self.matrix.T
        use = {}
        if self.active:
            ids = list(self.active)
            ls = list(self.active.values())
            cur = np.array([l[-1] for l in ls])
            old = np.array([l[-min(len(l), 4)] for l in ls])
            gap = t - cur[:, 0]
            speed = (cur[:, 1:] - old[:, 1:]) / np.maximum(
                cur[:, 0:1] - old[:, 0:1], 0.10
            )
            pred = cur[:, 1:] + gap[:, None] * speed
            err = np.linalg.norm(xy[None, :, :] - pred[:, None, :], axis=2)
            dist = np.linalg.norm(xy[None, :, :] - cur[:, None, 1:], axis=2)
            cost = err + 0.07 * dist + 0.25 * gap[:, None]
            cost[
                (dist > gap[:, None] * 23 + 0.55)
                | (
                    err
                    > (
                        0.68
                        + gap[:, None]
                        * np.where(np.array([len(l) for l in ls]) < 3, 21, 6)[:, None]
                    )
                )
            ] = 1.0e3
            r, c = linear_sum_assignment(cost)
            use = {j: ids[i] for i, j in zip(r, c) if cost[i, j] < 1000}
        obs = []
        for j, (x, y) in enumerate(xy):
            if j in use:
                ident = use[j]
            else:
                self.counter += 1
                ident = self.counter
                self.active[ident] = []
            l = self.active[ident]
            l.append((t, x, y))
            del l[:-5]
            v = np.hypot(x - l[0][1], y - l[0][2]) / max(0.05, t - l[0][0])
            obs.append((ident, approach(x, y), float(v)))
        return obs
