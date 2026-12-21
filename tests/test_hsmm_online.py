import copy
import numpy as np
import pytest
from app.core.probabilistic.hsmm import HSMM, duration_law, topology
from app.core.probabilistic.discharge import Discharge
from app.core.probabilistic.semi_online import SemiSession
from app.main import app
from fastapi.testclient import TestClient


def events(overlap=False):
    a = []
    for cycle in range(7):
        for offset, m in [(0, "NS"), (29, "SN"), (53, "EW")]:
            t = cycle * 104 + offset
            a.append(dict(available=t + 6, cross=t + 3, release=t, move=m, wait=20))
        if overlap:
            t = cycle * 104 + 36
            a.append(dict(available=t + 6, cross=t, release=None, move="NS", wait=0))
    return sorted(a, key=lambda e: e["available"])


def test_period_and_stages():
    h = HSMM(events())
    assert h.period == 104
    assert np.isclose(sum(s["duration"] for s in h.stages), 104)
    assert "WE" not in h.mask


@pytest.mark.parametrize("extended", [True, False])
def test_overlap_needs_evidence(extended):
    h = HSMM(events(extended))
    assert h.plan["support"]["NS"]["extended"] == extended
    assert any({"NS", "SN"}.issubset(s["active"]) for s in h.stages) == extended


def test_forward_normalization():
    h = HSMM(events())
    for i in range(700, 1100):
        v = h.step(i)
        assert np.isclose(sum(x["weight"] for x in h.groups()), 1.0)
        assert np.all(h.trace[h.tick] >= 0)
        assert all(0 <= j <= 1 for j in v.values())
        assert len(h.trace) <= 46
    assert np.allclose(h.end[:, -1], 1.0)
    assert np.allclose(h.end[:, 0], 0.0)
    assert np.allclose([duration_law(s).sum() for s in h.stages], 1.0)


def test_forecast_does_not_consume_evidence():
    h = HSMM(events())
    h.step(710)
    before = copy.deepcopy(h.trace)
    v = h.read(720)
    assert h.time == 710 and all(
        np.array_equal(before[t], a) for t, a in h.trace.items()
    )
    assert v == h.step(720)


def test_lagged_observation_and_no_rewriting():
    h = HSMM(events())
    x = h.step(740)
    before = copy.deepcopy(x)
    prior = h.read(742)
    h.step(742, [dict(release=737, available=742, cross=740, wait=5, move="SN")])
    assert x == before
    assert h.read(742) != prior


@pytest.mark.parametrize(
    "bad",
    [dict(available=751), dict(cross=751), dict(release=751), dict(available=710)],
)
def test_future(bad):
    h = HSMM(events())
    h.step(710)
    e = dict(release=742, available=750, cross=745, wait=5, move="SN")
    with pytest.raises(ValueError):
        h.step(750, [{**e, **bad}])
    assert h.time == 710


@pytest.mark.parametrize(
    "name", ["lamp", "phase", "zone_out", "state", "plan", "signal"]
)
def test_prohibit_label(name):
    with pytest.raises(ValueError):
        SemiSession().push(dict(timestamp_ms=0, vehicles=[], **{name: 0}))


def test_discharge():
    d = Discharge()
    for i in range(36):
        ev = d.feed(
            i,
            [
                (
                    "car",
                    "S" if i <= 3 else None if i < 34 else "_N",
                    0.0 if 6 <= i < 29 else 4.0,
                )
            ],
        )
        if i < 35:
            assert not ev
    assert len(ev) == 1 and ev[0]["available"] == 35
    assert 28 < ev[0]["release"] < 29
    assert d.changed[0][0]["cross"] == 3 and ev[0]["cross"] > 29


def test_api_isolation():
    c = TestClient(app)
    r = "/api/probabilistic/sessions"
    assert c.post(r + "?model=no").status_code == 422
    for suffix in ["?model=hsmm", ""]:
        u = r + "/" + c.post(r + suffix).json()["session"]
        data = c.post(u + "/packets", json=dict(timestamp_ms=1, vehicles=[])).json()
        assert ("model" in data) == bool(suffix)
        assert data["status"] == "WARMUP"
        assert c.delete(u).json()["closed"]


def test_stale_and_reset():
    s = SemiSession()
    s.engine = HSMM(events())
    s.last_passage = 680
    for t in range(700, 900, 20):
        data = s.push(dict(timestamp_ms=t * 1000, vehicles=[]))
    assert data["status"] == "STALE" and not data["stages"]
    assert s.push(dict(timestamp_ms=1000000, vehicles=[]))["status"] == "WARMUP"
