from app.core.trajectory_windows.reconstruct import (
    infer,
    predict,
    features,
    group,
    signed,
)
from app.core.trajectory_windows.__main__ import intervals
import pandas as pd


def track(t, k="NS", length=8):
    return {
        "id": t,
        "zone_in": k[0],
        "zone_out": "_" + k[1],
        "detections": [
            dict(
                millis=(100000 + t + i) * 1000,
                zone=k[0] if i < length else "_" + k[1],
                speed=0 if i < length - 2 else 26,
            )
            for i in range(length + 3)
        ],
    }


def data():
    return [
        track(i * 91 + j, w)
        for i in range(10)
        for j, w in [(0, "NS"), (1, "NS"), (42, "EW"), (43, "EW")]
    ]


def test_none():
    assert infer([])["status"] == "INSUFFICIENT"


def test_incomplete():
    t = track(5)
    t["zone_out"] = None
    assert features([t])[0].empty


def test_clock_break():
    t = track(5)
    t["detections"][3]["millis"] += 8000
    assert features([t])[0].empty


def test_one_car_is_not_a_signal():
    assert infer([track(0)])["status"] == "INSUFFICIENT"


def test_no_reciprocal_discovery():
    m = infer(data())
    assert set(m["movements"]) == {"NS", "EW"} and abs(m["timing"]["period"] - 91) < 1


def test_no_colour_leak():
    rows = data()
    a = infer(rows)
    for r in rows:
        r["lamp"] = "green"
        r["scenario"] = "priority"
        for d in r["detections"]:
            d["phase"] = 12
    assert infer(rows) == a


def test_order():
    rows = data()
    assert infer(rows) == infer(rows[::-1])


def test_outside():
    m = infer(data())
    assert (predict(m, [0, 1000000000]) == -1).all().all()


def test_cautious():
    m = infer(data())
    times = range(100000, 100830)
    a = predict(m, times)
    s = predict(m, times, True)
    assert ((s == a) | (s == -1)).all().all() and (s == -1).sum().sum() > (
        a == -1
    ).sum().sum()


def test_stopped_lane():
    rows = data() + [track(22, length=230)]
    assert any(z["kind"] == "LONG_STOP" for z in infer(rows)["anomalies"])


def test_groups():
    assert len(group([1.0, 2.0, 3.0, 15.0, 18.0])) == 2 and signed(88.0, 90.0) == -2


def test_intervals():
    q = pd.DataFrame(
        {"NS": [1, 1, -1, 0], "WE": [0, 0, -1, 1]}, index=[101, 102, 103, 104]
    )
    assert list(intervals(q)) == [
        (101, 103, "NS", "WE", ""),
        (103, 104, "", "", "NS WE"),
        (104, 105, "WE", "NS", ""),
    ]


def test_repeated_pattern():
    from app.core.trajectory_windows.patterns import patterns

    a = pd.DataFrame(
        {"NS": ([1] * 9 + [0] * 12) * 5, "EW": ([0] * 10 + [1] * 10 + [0]) * 5}
    )
    assert set(patterns(a).served) == {"NS", "EW"}


def test_no_history_for_same_clip():
    from app.core.trajectory_windows.history import transfer

    assert transfer(data(), data())["status"] == "INSUFFICIENT"


def test_no_history_for_empty():
    from app.core.trajectory_windows.history import transfer

    assert not transfer([], data())["movements"]


def test_no_observations():
    from app.core.trajectory_windows.patterns import patterns

    assert patterns(pd.DataFrame()).empty
