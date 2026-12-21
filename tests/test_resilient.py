import pytest
import numpy as np
from app.core.probabilistic.resilient import (
    Resilient,
    harmonic_allowed,
    cycles,
    select_period,
    lag_model,
    mapped,
)
from app.core.probabilistic.hsmm import topology


def events(p=110, n=7, start=0, skip=()):
    return [
        dict(available=t + 6, cross=t + 3, release=t, move=m, wait=20)
        for i in range(n)
        for offset, m in [(0, "NS"), (29, "SN"), (55, "EW")]
        if m not in skip
        for t in [i * p + offset + start]
    ]


def test_half():
    assert not harmonic_allowed(55, 110, cycles(events()))
    assert not harmonic_allowed(55, 110, cycles(events(55, skip=("SN", "EW"))))
    assert harmonic_allowed(60, 120, cycles(events(60)))
    assert select_period(events(), 110)[0] == 110


def test_delay():
    base = topology(events())
    lag = lag_model(base, events())
    plan = mapped(base, 100, 12, lag)
    assert abs(sum(s["duration"] for s in plan["stages"]) - 100) < 1e-6
    assert min(s["duration"] for s in plan["stages"]) >= 1
    assert all(0 < d <= 3 for d in lag.values())
    assert plan["profiles"]["NS"]["start"] < 12


def test_change():
    a = Resilient(events(p=120))
    assert a.p == 120
    stream = events(p=100, n=10, start=840, skip=("SN",))
    states = []
    for t in range(790, 1800, 2):
        v = a.step(t, [r for r in stream if t - 2 < r["available"] <= t])
        states.append(a.p)
        assert all("WE" not in pr for pr in v.values())
        if t == 1020:
            assert all("SN" in pr for pr in v.values())
        if t == 1700:
            assert all("SN" not in pr for pr in v.values())
    assert a.p == 100 and min(states) > 90
    assert all(
        sum(x["weight"] for x in a.h.groups()) == pytest.approx(1, abs=1e-5)
        for _ in range(1)
    )
    assert all(not x for x in a.step(2100).values())


def test_immutable():
    a = Resilient(events())
    result = a.step(730)
    for k in ("available", "cross", "release"):
        with pytest.raises(ValueError):
            a.step(732, [dict(events()[-1], **{k: 900})])
    with pytest.raises(ValueError):
        a.step(730)
    assert a.read(730) == result
    a.read(740)
    assert a.read(730) == result


@pytest.mark.parametrize(
    "model", ["bayes_v2", "hsmm_v2", "bayes_v2_raw", "hsmm_v2_raw"]
)
def test_resilient_api(model):
    from app.main import app
    from fastapi.testclient import TestClient

    c = TestClient(app)
    path = "/api/probabilistic/sessions"
    key = c.post(path + "?model=" + model).json()["session"]
    route = path + "/" + key + "/packets"
    assert (
        c.post(route, json=dict(timestamp_ms=0, vehicles=[], lamp=1)).status_code == 422
    )
    for s in range(0, 760, 10):
        r = c.post(route, json=dict(timestamp_ms=s * 1000, vehicles=[])).json()
        assert r["model"] == model and r["status"] == "WARMUP"
        assert all(m["p_green"] is None for m in r["directions"].values())
    assert c.post(route, json=dict(timestamp_ms=1000, vehicles=[])).status_code == 422
    assert c.delete(path + "/" + key).json()["closed"]


@pytest.mark.parametrize(
    "model", ["bayes_v2", "hsmm_v2", "bayes_v2_raw", "hsmm_v2_raw"]
)
def test_trajectory_api(model):
    from app.core.probabilistic.resilient_online import V2_SESSIONS
    import json

    a = V2_SESSIONS[model]()
    for t in range(751):
        cars = []
        for start, m in [(0, "NS"), (50, "EW")]:
            offset = (t - start) % 100
            if offset > 10:
                continue
            zone = m[0] if offset <= 5 else None if offset < 8 else m[1]
            cars.append(
                dict(
                    id=f"{m}{t - offset}",
                    detections=[
                        dict(
                            millis=t * 1000,
                            zone=zone,
                            speed=0.0 if offset <= 3 else 15.0,
                        )
                    ],
                )
            )
        answer = a.push(dict(timestamp_ms=t * 1000, vehicles=cars))
        json.dumps(answer, allow_nan=False)
        if t < 720:
            assert answer["status"] == "WARMUP"
    assert answer["model"] == model
    assert (max(answer["restart_adjustment_s"].values()) == 0) == model.endswith("_raw")
    assert answer["status"] == "ESTIMATE"
    assert answer["periods"][0]["seconds"] == 100
    assert answer["directions"]["WE"]["decision"] == "UNKNOWN"
    assert answer["directions"]["NS"]["p_green"] is not None
    assert a.push(dict(timestamp_ms=810000, vehicles=[]))["status"] == "WARMUP"
