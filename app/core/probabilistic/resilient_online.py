"""Trajectory-only streaming adapters for the two v2 posteriors."""

from .online import Session
from .discharge import Discharge
from .resilient import Resilient


class DelayedFit:
    # Fit on the same prefix as the comparison service. Session.reset creates a new prefix.
    method = "bayes_v2"
    delay = True

    def __init__(self):
        self.origin = None
        self.history = []
        self.pair = None

    def step(self, t, events):
        if self.origin is None:
            self.origin = t
        if self.pair is None:
            if t - self.origin < 720:
                self.history.extend(events)
                return {}
            self.pair = Resilient(self.history, delay=self.delay)
            self.history.clear()
        return self.pair.step(t, events)[self.method]

    def read(self, t):
        return self.pair.read(t)[self.method] if self.pair else {}


class DurationFit(DelayedFit):
    method = "hsmm_v2"


class BayesV2Session(Session):
    extractor_type = Discharge
    model_type = DelayedFit

    def describe(self, stale):
        repairs = len(self.extractor.changed)
        self.extractor.changed.clear()
        engine = self.engine.pair
        result = dict(
            model=self.engine.method + ("" if self.engine.delay else "_raw"),
            periods=[],
            template_groups=[],
            long_crossings=repairs,
            last_update=None,
            restart_adjustment_s={},
        )
        if stale or engine is None or engine.base is None:
            return result
        result.update(
            periods=[dict(seconds=engine.p, weight=1.0)],
            last_update=engine.updates[-1],
            restart_adjustment_s={
                m: engine.lag.get(f["start"], 0.0)
                for m, f in engine.base["profiles"].items()
            },
            stages=engine.plan["stages"],
            indirect=engine.plan["indirect"],
        )
        if self.engine.method == "hsmm_v2":
            result["template_groups"] = engine.h.groups()
        else:
            from .groups import hypotheses

            result["template_groups"] = hypotheses(engine.b, self.last / 1000)
        return result


class HSMMV2Session(BayesV2Session):
    model_type = DurationFit


class RawBayesFit(DelayedFit):
    delay = False


class RawDurationFit(DurationFit):
    delay = False


class RawBayesSession(BayesV2Session):
    model_type = RawBayesFit


class RawHSMMSession(BayesV2Session):
    model_type = RawDurationFit


V2_SESSIONS = {
    "bayes_v2": BayesV2Session,
    "hsmm_v2": HSMMV2Session,
    "bayes_v2_raw": RawBayesSession,
    "hsmm_v2_raw": RawHSMMSession,
}


if __name__ == "__main__":
    import argparse, json, sys

    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=list(V2_SESSIONS), default="bayes_v2")
    session = V2_SESSIONS[parser.parse_args().model]()
    for line in sys.stdin:
        if line.strip():
            print(
                json.dumps(session.push(json.loads(line)), allow_nan=False), flush=True
            )
