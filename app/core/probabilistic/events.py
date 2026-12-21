"""Only time, ephemeral ID, current road zone and speed are consumed."""

from collections import defaultdict


class Extractor:
    def __init__(self):
        self.state = {}
        self.t = -1

    def feed(self, t, obs):
        if t <= self.t:
            raise ValueError("non-monotonic timestamps")
        self.t = t
        self.state = {j: r for j, r in self.state.items() if t - r["last"] <= 2.1}
        out = []
        for ident, z, speed in obs:
            z = (z or "").lstrip("_")
            if ident not in self.state:
                self.state[ident] = dict(
                    first=t,
                    last=t,
                    zone=z,
                    enter=t,
                    stop=None,
                    restart=None,
                    wait=0.0,
                    n=0,
                    done=False,
                    tail=0.0,
                )
            r = self.state[ident]
            a = r["zone"]
            r["last"] = t
            r["n"] += 1
            if not a or r["done"]:
                continue
            if z == a:
                r["enter"] = t
                r["exit"] = None
                if speed <= 0.8:
                    if r["stop"] is None:
                        r["stop"] = t
                else:
                    if r["stop"] is not None and t - r["stop"] >= 1.55:
                        r["restart"] = t
                        r["wait"] = t - r["stop"]
                    r["stop"] = None
            else:
                if z != r.get("exit"):
                    r["exit"] = z
                    r["since"] = t
                if not z or t - r["since"] < 0.45 or r["n"] < 6 or t - r["first"] < 1.1:
                    continue
                # The destination becomes observable at this sample. Earlier predictions never change.
                if r["enter"] == r["first"]:
                    continue
                cross = r["enter"]
                lag = cross - r["restart"] if r["restart"] is not None else None
                start = (
                    None
                    if lag is None or lag > 14
                    else r["restart"] - 0.55 - max(0.0, lag - 2.0) * 0.85
                )
                out.append(
                    dict(
                        available=t,
                        move=a + z,
                        cross=cross,
                        release=start,
                        wait=round(r["wait"], 2),
                    )
                )
                r["done"] = True
        return out
