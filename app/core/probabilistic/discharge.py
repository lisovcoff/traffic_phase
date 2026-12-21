"""Repair early boundary timestamps when the queue extends into the central zone."""

from collections import defaultdict, deque
from .events import Extractor


class Discharge:
    def __init__(self):
        self.base = Extractor()
        self.samples = defaultdict(lambda: deque(maxlen=1500))
        self.changed = []

    def feed(self, t, obs):
        out = []
        for ident, zone, speed in obs:
            self.samples[ident].append((t, zone, speed))
        for ident in list(self.samples):
            if t - self.samples[ident][-1][0] > 2.1:
                del self.samples[ident]
        # Capture the event's track ID at confirmation, without passing it to the model.
        ids = [
            i
            for i, z, s in obs
            if i in self.base.state and not self.base.state[i]["done"]
        ]
        events = self.base.feed(t, obs)
        emitted = [i for i in ids if self.base.state[i]["done"]]
        assert len(emitted) == len(events)
        for i, e in zip(emitted, events):
            if t - e["cross"] > 20:
                stop = None
                last = None
                for tm, z, v in self.samples[i]:
                    if tm < e["cross"] or z:
                        continue
                    if v <= 1.1:
                        if stop is None:
                            stop = tm
                    else:
                        if stop is not None and tm - stop >= 3:
                            last = (tm, tm - stop)
                        stop = None
                repair = None
                if last is not None and 1.5 <= t - last[0] <= 16:
                    repair = dict(
                        e,
                        release=round(last[0] - 0.55, 3),
                        wait=round(last[1], 3),
                        cross=round(last[0] + 1.5, 3),
                    )
                    out.append(repair)
                self.changed.append([e, repair])
            else:
                out.append(e)
        return out
