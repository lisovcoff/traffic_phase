"""Public streaming interface. Never accept a planned route, final destination or lamp state."""

from collections import defaultdict
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .events import Extractor
from .filter import PhaseFilter
from .groups import hypotheses


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    millis: int = Field(ge=0, strict=True)
    zone: Literal["N", "S", "E", "W", "_N", "_S", "_E", "_W"] | None
    speed: float = Field(ge=0, le=500, strict=True)
    lat: float | None = None
    lng: float | None = None
    centroid_x: float | None = None
    centroid_y: float | None = None


class Vehicle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int | str
    zone_in: Literal["N", "S", "E", "W"] | None = None
    detections: list[Sample] = Field(min_length=1, max_length=250)


class Packet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timestamp_ms: int = Field(ge=0, strict=True)
    sequence: int | None = None
    vehicles: list[Vehicle] = Field(max_length=1000)

    @model_validator(mode="after")
    def validate_time(self):
        if len(set(str(v.id) for v in self.vehicles)) != len(self.vehicles):
            raise ValueError("duplicate IDs")
        if sum(len(v.detections) for v in self.vehicles) > 10000:
            raise ValueError("oversized packet")
        for v in self.vehicles:
            ts = [d.millis for d in v.detections]
            if ts[-1] > self.timestamp_ms or any(y <= x for x, y in zip(ts, ts[1:])):
                raise ValueError("future or out-of-order detection")
        return self


def classify(p):
    if p is None:
        return "UNKNOWN"
    if p >= 0.8:
        return "LIKELY_GREEN"
    if p <= 0.2:
        return "LIKELY_NOT_GREEN"
    return "UNCERTAIN"


class Session:
    extractor_type = Extractor
    model_type = PhaseFilter

    def describe(self, stale):
        return dict(
            template_groups=[]
            if stale
            else hypotheses(self.engine, self.last / 1000.0),
            periods=[
                dict(seconds=d["period"], weight=round(float(d["prob"].sum()), 6))
                for d in self.engine.filters
            ],
        )

    def __init__(self):
        self.last = None
        self.extractor = self.extractor_type()
        self.engine = self.model_type()
        self.last_passage = None

    def push(self, packet):
        if not isinstance(packet, Packet):
            packet = Packet.model_validate(packet)
        now = packet.timestamp_ms
        if self.last is not None and (
            now <= self.last
            or any(v.detections[0].millis <= self.last for v in packet.vehicles)
        ):
            raise ValueError("already processed timestamp")
        if self.last is not None and now - self.last > 30000:
            self.__init__()
        groups = defaultdict(list)
        for v in packet.vehicles:
            for d in v.detections:
                groups[d.millis].append((str(v.id), d.zone, d.speed / 3.6))
        events = []
        for t in sorted(groups):
            events.extend(self.extractor.feed(t / 1000.0, groups[t]))
        if events:
            self.last_passage = events[-1]["available"]
        probs = self.engine.step(now / 1000.0, events)
        self.last = now
        pred = self.engine.read(now / 1000.0 + 10)
        stale = self.last_passage is None or now / 1000.0 - self.last_passage > 180
        if stale:
            probs = {}
            pred = {}
        return dict(
            timestamp_ms=now,
            forecast_ms=now + 10000,
            status="STALE"
            if stale and self.last_passage is not None
            else "WARMUP"
            if not probs
            else "ESTIMATE",
            evidence=len(events),
            **self.describe(stale),
            directions={
                m: dict(
                    p_green=probs.get(m),
                    decision=classify(probs.get(m)),
                    p_green_10s=pred.get(m),
                )
                for m in sorted(set(probs) | {"NS", "SN", "EW", "WE"})
            },
        )
