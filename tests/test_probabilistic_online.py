import copy
import pytest
from app.core.probabilistic.online import Session, Packet, classify
from app.core.probabilistic.filter import PhaseFilter, learn
from app.core.probabilistic.events import Extractor
from app.core.probabilistic.camera import Tracker
from fastapi.testclient import TestClient
from app.main import app


def packet(t):
    return {
        "timestamp_ms": t,
        "vehicles": [
            {"id": "one", "detections": [{"millis": t, "zone": "N", "speed": 0.0}]}
        ],
    }


def history(shift=0):
    return [
        dict(available=t + 6, move=k, release=t, cross=t + 3, wait=25.0)
        for i in range(7)
        for t, k in [(100 + i * 97 + shift, "NS"), (140 + i * 97 + shift, "EW")]
    ]


def test_period():
    x = learn(history())
    assert x[0]["period"] == 97


def test_unknown():
    a = Session().push(packet(0))
    assert all(z["decision"] == "UNKNOWN" for z in a["directions"].values())


@pytest.mark.parametrize(
    "bad", ["zone_out", "plan", "signal", "lamp", "green", "phase"]
)
def test_reject_future_metadata(bad):
    a = packet(10)
    a["vehicles"][0][bad] = "N"
    with pytest.raises(ValueError):
        Session().push(a)


def test_future():
    a = packet(5)
    a["vehicles"][0]["detections"][0]["millis"] = 6
    with pytest.raises(ValueError):
        Session().push(a)


def test_nan():
    a = packet(10)
    a["vehicles"][0]["detections"][0]["speed"] = float("nan")
    with pytest.raises(ValueError):
        Session().push(a)


def test_dup():
    a = packet(10)
    a["vehicles"] *= 2
    with pytest.raises(ValueError):
        Session().push(a)


def test_order():
    s = Session()
    s.push(packet(12))
    with pytest.raises(ValueError):
        s.push(packet(12))
    assert s.last == 12


def test_late():
    s = Session()
    s.push(packet(10))
    a = packet(11)
    a["vehicles"][0]["detections"][0]["millis"] = 9
    with pytest.raises(ValueError):
        s.push(a)
    assert s.last == 10


def test_online_track():
    x = Extractor()
    for i in range(8):
        out = x.feed(i, [(1, "E" if i < 6 else None, 6.0)])
        assert not out
    assert not x.feed(8, [(1, "_W", 6.0)])
    a = x.feed(9, [(1, "_W", 6.0)])
    assert len(a) == 1 and a[0]["move"] == "EW" and a[0]["available"] == 9
    assert not x.feed(10, [(1, "_W", 6.0)])


def test_future_event_refused_before_state_change():
    f = PhaseFilter(history())
    pre = f.describe()
    with pytest.raises(ValueError):
        f.step(1000, [dict(available=1001, release=995, cross=999)])
    assert pre == f.describe()


def test_no_rewrite():
    f = PhaseFilter(history())
    a = f.step(801)
    raw = copy.deepcopy(a)
    f.step(802, [dict(available=802, release=798, cross=800, move="EW", wait=7)])
    assert a == raw == PhaseFilter(history()).step(801)


def test_no_unseen_movement():
    f = PhaseFilter(history())
    assert set(f.read(800)) == {"NS", "EW"}


def test_forecast_does_not_change_posterior():
    f = PhaseFilter(history())
    a = f.describe()
    f.read(907)
    assert f.describe() == a


def test_normalized():
    f = PhaseFilter(history())
    for i in range(1000, 1030):
        out = f.step(i)
        assert abs(sum(d["probability"] for d in f.describe()) - 1) < 1e-8
        assert all(0 <= p <= 1 for p in out.values())


def test_classify():
    assert [classify(p) for p in [None, 0.5, 0.75, 0.9, 0.13]] == [
        "UNKNOWN",
        "UNCERTAIN",
        "UNCERTAIN",
        "LIKELY_GREEN",
        "LIKELY_NOT_GREEN",
    ]


def test_gap():
    s = Session()
    s.push(packet(12))
    s.push(packet(40000))
    assert s.extractor.state["one"]["n"] == 1


def test_tracker_time():
    t = Tracker("len_eng")
    t.feed(30, [[500, 300]])
    with pytest.raises(ValueError):
        t.feed(29, [])


def test_api_isolation():
    c = TestClient(app)
    r = "/api/probabilistic/sessions"
    a, b = [r + "/" + c.post(r).json()["session"] for _ in range(2)]
    assert c.post(a + "/packets", json=packet(50)).status_code == 200
    assert c.post(a + "/packets", json=packet(49)).status_code == 422
    assert c.post(b + "/packets", json=packet(49)).status_code == 200
    assert c.delete(a).json()["closed"] and c.delete(b).json()["closed"]
    assert c.post(a + "/packets", json=packet(60)).status_code == 404


def test_joint_template_support():
    from app.core.probabilistic.groups import hypotheses

    q = PhaseFilter(history())
    result = hypotheses(q, 801)
    assert abs(sum(z["weight"] for z in result) - 1) < 1e-6
    for z in result:
        assert set(z["active"]) <= set(z["observed_movements"]) == {"NS", "EW"}


def test_stream_learns_without_program():
    session = Session()
    for t in range(650):
        obs = []
        for i, (a, b, delay) in enumerate([("N", "S", 0), ("E", "W", 47)]):
            for j in [0, 1]:
                age = (t - delay - j) % 97
                if age < 12:
                    obs.append(
                        dict(
                            id=f"{i}-{j}-{t - age}",
                            detections=[
                                dict(
                                    millis=1000 * t,
                                    zone=a if age < 8 else "_" + b,
                                    speed=0 if age < 6 else 19,
                                )
                            ],
                        )
                    )
        result = session.push(dict(timestamp_ms=t * 1000, vehicles=obs))
    assert result["status"] == "ESTIMATE"
    assert result["periods"][0]["seconds"] == 97
    assert result["directions"]["SN"]["decision"] == "UNKNOWN"
