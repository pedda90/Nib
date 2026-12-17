"""Access from the network: only with --lan, only after signing in with the password."""
import threading
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

import access
import server as S
from test_api_security import JSON, req

PW = "correct horse"


@pytest.fixture
def lan(tmp_path, monkeypatch):
    """Server with a password. Requests with a foreign Host count as another device."""
    path = str(tmp_path / "access.json")
    access.set_password(path, PW)
    monkeypatch.setattr(access, "_fails", {})
    s = S.make_server(0, lan=access.load(path))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()
    s.server_close()


def login(port, pw=PW, host="plotter:1", **extra):
    h = {"Content-Type": "application/x-www-form-urlencoded", **extra}
    return req(port, "POST", "/login", urlencode({"password": pw, "next": "/view"}), h, host=host)


def test_nothing_without_signing_in(lan):
    for path, to in (("/", "/login"), ("/view", "/login?next=/view")):
        st, data, r = req(lan, "GET", path, host="plotter:1")
        assert (st, r.getheader("Location")) == (303, to) and S.TOKEN.encode() not in data
    for path in ("/index.html", "/view.html", "//view.html", "/app.js", "/api/view", "/api/status"):
        st, data, _ = req(lan, "GET", path, headers={"X-Nib-Token": S.TOKEN}, host="plotter:1")
        assert st == 403 and S.TOKEN.encode() not in data
    st, _, _ = req(lan, "POST", "/api/disconnect", b"{}", {"X-Nib-Token": S.TOKEN, **JSON}, host="plotter:1")
    assert st == 403
    assert req(lan, "GET", "/login", host="plotter:1")[0] == 200
    assert req(lan, "GET", "/style.css", host="plotter:1")[0] == 200


def test_signing_in(lan):
    st, _, r = login(lan)
    assert (st, r.getheader("Location")) == (303, "/view")
    cookie = r.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    h = {"Cookie": cookie.split(";")[0]}
    st, data, _ = req(lan, "GET", "/view", headers=h, host="plotter:1")
    assert st == 200 and S.TOKEN.encode() in data
    # the API still wants the token and Nib's own page as origin
    assert req(lan, "GET", "/api/view", headers=h, host="plotter:1")[0] == 403
    h["X-Nib-Token"] = S.TOKEN
    assert req(lan, "GET", "/api/view", headers=h, host="plotter:1")[0] == 200
    assert req(lan, "GET", "/api/view", headers={**h, "Origin": "http://plotter:1"}, host="plotter:1")[0] == 200
    assert req(lan, "GET", "/api/view", headers={**h, "Origin": "http://evil.example"}, host="plotter:1")[0] == 403


def test_own_computer_needs_no_password(lan):
    st, data, _ = req(lan, "GET", "/")
    assert st == 200 and S.TOKEN.encode() in data


def test_other_device_cannot_pose_as_this_computer(lan, monkeypatch):
    monkeypatch.setattr(access, "is_this_computer", lambda a: False)
    st, data, _ = req(lan, "GET", "/")               # Host: 127.0.0.1, but from elsewhere
    assert st == 303 and S.TOKEN.encode() not in data


def test_internet_is_refused(lan, monkeypatch):
    monkeypatch.setattr(access, "is_internet", lambda a: True)
    assert req(lan, "GET", "/login", host="plotter:1")[0] == 403
    assert login(lan)[0] == 403


def test_addresses():
    assert access.is_this_computer("127.0.0.1") and access.is_this_computer("::ffff:127.0.0.1")
    assert access.is_this_computer("::1") and not access.is_this_computer("::ffff:192.168.1.20")
    assert access.is_internet("8.8.8.8") and access.is_internet("::ffff:8.8.8.8")
    for a in ("192.168.1.20", "::ffff:10.0.0.2", "100.100.1.2", "fe80::1%en0", "2001:db8::1"):
        assert not access.is_internet(a), a


def test_wrong_passwords_lock(lan):
    for _ in range(access.TRIES):
        assert login(lan, "nope")[2].getheader("Location").startswith("/login?error=wrong")
    st, _, r = login(lan)
    assert r.getheader("Location").startswith("/login?error=wait") and not r.getheader("Set-Cookie")


def test_foreign_page_cannot_sign_in(lan):
    assert login(lan, Origin="http://evil.example")[0] == 403


def test_cookie_checks(tmp_path, monkeypatch):
    path = str(tmp_path / "a.json")
    access.set_password(path, PW)
    data = access.load(path)
    c = access.new_cookie(data).split(";")[0]
    assert access.signed_in(data, "x=1; " + c)
    exp, sig = c.split("=")[1].split(".")
    for bad in (None, "", f"nib_session={int(exp) + 1}.{sig}", f"nib_session={exp}.", "nib_session=²."):
        assert not access.signed_in(data, bad)
    access.set_password(path, PW)                     # new secret: every device is signed out
    assert not access.signed_in(access.load(path), c)
    monkeypatch.setattr(access, "MAX_AGE", -1)
    assert not access.signed_in(data, access.new_cookie(data).split(";")[0])


def test_password_rules(tmp_path):
    path = str(tmp_path / "a.json")
    with pytest.raises(ValueError):
        access.set_password(path, "short")
    assert access.load(path) is None
    access.set_password(path, PW)
    assert PW not in open(path, encoding="utf-8").read()


def test_plot_progress():
    line = [(0, 0), (100, 0)]
    m = {"feed_draw": 6000, "feed_travel": 6000, "z_up": 0, "z_down": 0, "z_feed": 6000}

    def job(**kw):
        return SimpleNamespace(**{**dict(paths=[[line] * 10, [line] * 10], mset=m, place={"scale": 1}, reverse=False,
                                         start_layer=0, start_path=None, layer_idx=0, path_idx=0,
                                         state="running", estimate=None), **kw})
    assert S.plot_progress(job(), 0)[0] == 0
    frac, left = S.plot_progress(job(layer_idx=1, estimate=100), 0)
    assert frac == pytest.approx(.5) and left == pytest.approx(50)
    assert S.plot_progress(job(reverse=True, layer_idx=1, path_idx=9), 0)[0] == pytest.approx(.5)
    assert S.plot_progress(job(state="done"), 0) == (1.0, 0.0)
    # started in the middle: the estimate only covers the rest
    assert S.plot_progress(job(start_layer=1, layer_idx=1, estimate=40), 0)[1] == pytest.approx(40)


def test_start_refused_if_drawing_changed(monkeypatch):
    app = S.App()
    app.machine = SimpleNamespace(connected=True)
    app.doc, app.doc_rev = {"layers": []}, 3
    assert "another device" in app.start_job({"rev": 2})["error"]
    assert "No layer" in app.start_job({"rev": 3})["error"]


def test_view_info_without_a_plot():
    v = S.App().view_info()
    assert v["job"] is None and v["connected"] is False and v["pos"] == [0, 0, 0] and v["zero_set"] is False
