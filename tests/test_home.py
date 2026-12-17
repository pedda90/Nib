"""Machine home and the house: a distance to the frame, and one shared starting point."""
import json
import threading

import pytest

import grbl
import server as S
from conftest import wait
from mockgrbl import MockSerial
from test_api_security import JSON, req


@pytest.fixture
def api(machine, monkeypatch):
    m, mock = machine
    mock.speedup = 50.0
    app = S.App()
    app.settings["machine"].update(edge=2.0, limits_on=True, feed_travel=12000)
    app.machine = m
    monkeypatch.setattr(S, "APP", app)
    s = S.make_server(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def post(path, body=None):
        _, data, _ = req(s.server_address[1], "POST", path, json.dumps(body or {}).encode(),
                         {"X-Nib-Token": S.TOKEN, **JSON})
        r = json.loads(data)
        assert wait(m.idle_and_empty, 8)
        wait(lambda: False, 0.5)          # let the next status report arrive
        return r
    assert wait(lambda: m.wco_known, 5)
    yield post, m, app
    s.shutdown()
    s.server_close()


def xy(values):
    return [round(v, 2) for v in values[:2]]


@pytest.mark.parametrize("path", ["/api/goto_zero", "/api/goto_machine_zero"])
def test_both_lead_to_the_same_point_after_switching_on(api, path):
    post, m, _ = api
    assert m.status()["no_origin"]
    assert post(path) == {"ok": True}
    st = m.status()
    assert xy(st["mpos"]) == [2, 2] and xy(st["wpos"]) == [0, 0]
    assert st["zero_set"] and not st["no_origin"]


def test_machine_home_keeps_an_origin_that_was_set(api):
    post, m, _ = api
    post("/api/jog", {"x": 30, "y": 20})
    post("/api/zero")
    post("/api/goto_machine_zero")
    st = m.status()
    assert xy(st["mpos"]) == [2, 2] and xy(st["wpos"]) == [-28, -18]
    post("/api/goto_zero")
    assert xy(m.status()["mpos"]) == [30, 20]


def test_origin_left_in_the_controller_survives_a_restart_of_nib(api):
    post, m, _ = api
    post("/api/jog", {"x": 30, "y": 20})
    post("/api/zero")
    m.zero_set = False                    # what a newly started Nib knows
    assert not m.status()["no_origin"]
    post("/api/goto_zero")
    assert xy(m.status()["mpos"]) == [30, 20]


def test_jogging_and_plots_keep_the_distance(api):
    post, m, app = api
    post("/api/jog", {"x": 10, "y": 10})
    post("/api/jog", {"x": -50, "y": -50})
    assert xy(m.status()["mpos"]) == [2, 2]
    mset = app.settings["machine"]
    place = {"x": 1, "y": 5, "scale": 1, "rotate": 0}
    assert S.check_limits((0, 0, 10, 10), place, mset, m)
    assert S.check_limits((0, 0, 10, 10), {**place, "x": 2}, mset, m) is None


@pytest.mark.parametrize("value, mm", [(2, 2), (-3, 0), (999, 50), ("x", 0), (None, 0)])
def test_edge_distance_is_checked(value, mm):
    assert S.edge_distance({"edge": value}) == mm


def connect(monkeypatch, g54=0.0, g92=None, at=0.0):
    """Nib connecting to a plotter with these offsets and the pen at this machine position."""
    mock = MockSerial(speedup=50.0)
    mock.g54 = [g54, g54, 0.0]
    mock.g92 = [g54, g54, 0.0] if g92 is None else [g92, g92, 0.0]
    mock.mpos = [at, at, 0.0]
    monkeypatch.setattr(grbl, "MockSerial", lambda: mock)
    app = S.App()
    app.settings["machine"]["edge"] = 2.0
    app.machine.connect(grbl.SIM_PORT)
    return app, mock


@pytest.mark.parametrize("g54", [0.0, 1.0])      # 1.0: an offset stored permanently in the plotter
def test_connecting_makes_machine_home_the_origin(monkeypatch, g54):
    app, mock = connect(monkeypatch, g54=g54)
    m = app.machine
    try:
        assert wait(lambda: m.zero_set and xy(m.wco) == [2, 2], 10)
        assert xy(mock.mpos) == [0, 0]            # nothing has moved
        assert app.origin_is_home()
        assert S.allowed_area(app.settings["machine"], m)[:2] == (0, 0)
        assert not any("G54" in e["m"] for e in m.log)
    finally:
        m.disconnect()


def test_connecting_away_from_the_corner(monkeypatch):
    app, mock = connect(monkeypatch, at=50.0)     # e.g. moved with other software before
    try:
        assert wait(lambda: app.machine.zero_set and xy(app.machine.wco) == [2, 2], 10)
        assert xy(mock.mpos) == [50, 50]
    finally:
        app.machine.disconnect()


def test_connecting_keeps_an_origin_still_in_the_plotter(monkeypatch):
    app, _ = connect(monkeypatch, g92=30.0)
    m = app.machine
    try:
        assert wait(lambda: m.wco_known and m.idle_and_empty(), 10)
        assert not wait(lambda: m.zero_set, 1.5)
        assert xy(m.wco) == [30, 30] and not m.status()["no_origin"]
    finally:
        m.disconnect()


def test_max_size_is_the_usable_size_from_machine_home(api):
    post, m, app = api
    mset = app.settings["machine"]
    mset.update(edge=1.0, max_x=419.0, max_y=296.0)         # firmware: 420 x 297
    post("/api/goto_machine_zero")
    post("/api/zero")
    assert S.allowed_area(mset, m) == (0, 0, 419, 296)
    mset.update(max_x=420.0, max_y=297.0)                     # more than the firmware allows
    assert S.allowed_area(mset, m) == (0, 0, 419, 296)
    app._fw_received({130: 420.0, 131: 297.0, 20: 1})
    assert (mset["max_x"], mset["max_y"]) == (420, 297)               # the size as entered is kept
    assert S.allowed_area(mset, m) == (0, 0, 419, 296)
