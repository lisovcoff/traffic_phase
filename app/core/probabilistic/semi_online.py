"""Line-delimited JSON adapter for a cold-start semi-Markov stream."""

from .hsmm import HSMM
from .online import Session
from .discharge import Discharge


class SemiSession(Session):
    extractor_type = Discharge
    model_type = HSMM

    def describe(self, stale):
        plan = self.engine.plan
        changes = len(self.extractor.changed)
        self.extractor.changed.clear()
        return dict(
            model="hsmm",
            template_groups=[] if stale else self.engine.groups(),
            periods=[dict(seconds=plan["period"], weight=1.0)] if plan else [],
            indirect=plan["indirect"] if plan and not stale else [],
            long_crossings=changes,
            stages=plan["stages"] if plan and not stale else [],
        )


if __name__ == "__main__":
    import json, sys

    s = SemiSession()
    for line in sys.stdin:
        if line.strip():
            print(json.dumps(s.push(json.loads(line)), allow_nan=False), flush=True)
