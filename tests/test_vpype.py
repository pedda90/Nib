"""Optimization mode "vpype": hand-over to vpype and back, fallback without vpype.

The test with the real program only runs if vpype is installed (or NIB_VPYPE points to it).
Run with:  python -m pytest tests
"""
import os

import pytest

import server as S
import vpypebridge as VP

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
<g id="Ebene_1"><line x1="80" y1="80" x2="90" y2="80" stroke="#ff0000"/>
<line x1="10" y1="10" x2="20" y2="10" stroke="#ff0000"/><line x1="20" y1="10" x2="30" y2="10" stroke="#ff0000"/></g>
<g id="Ebene_2"><rect x="40" y="40" width="10" height="10" fill="none" stroke="#ff0000"/></g>
<line x1="5" y1="90" x2="15" y2="90" stroke="#0000ff"/>
</svg>"""

# what vpype writes: px units (96 dpi), one group per layer, line/polyline/polygon
VPYPE_OUT = """<?xml version="1.0" encoding="utf-8" ?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
 height="10.0000054cm" viewBox="0 0 377.95296 377.95296" width="10.0000054cm">
  <defs/>
  <g fill="none" id="layer3" inkscape:groupmode="layer" inkscape:label="3" stroke="#000000">
    <polygon points="188.9765,37.7953 188.9765,188.9765 37.7953,188.9765"/>
    <line x1="226.7718" x2="230.5513" y1="226.7718" y2="226.7718"/>
    <path d="M 37.7953,37.7953 L 75.5906,37.7953 Z"/>
  </g>
</svg>"""


@pytest.fixture
def app(monkeypatch, tmp_path):
    for name in ("SETTINGS_FILE", "JOBSTATE_FILE", "MEMORY_FILE"):
        monkeypatch.setattr(S, name, str(tmp_path / f"{name}.json"))
    monkeypatch.setattr(S, "DATA", str(tmp_path))
    return S.App()


def test_read_vpype_output(tmp_path):
    p = tmp_path / "out.svg"
    p.write_text(VPYPE_OUT, encoding="utf-8")
    got = VP.read_svg(str(p))[3]
    assert [len(x) for x in got] == [4, 2, 3]                    # polygon and Z are closed again
    assert got[0][0] == pytest.approx((50, 10), abs=1e-3)       # px -> mm
    assert got[0][-1] == got[0][0]


def test_presets_created(tmp_path):
    assert VP.pipelines(str(tmp_path)) == ["Fast.vpy", "Thorough.vpy"]
    assert VP.pipeline_file(str(tmp_path), "nope.vpy").endswith("Fast.vpy")   # unknown name: default


def test_without_vpype_falls_back_to_standard(app, monkeypatch):
    monkeypatch.setattr(VP, "find_vpype", lambda: None)
    app.settings["optimize"]["preset"] = "vpype"
    d = app.upload("a.svg", SVG)["doc"]
    assert any("vpype is not installed" in w and "standard optimization" in w for w in d["warnings"])
    red = next(l for l in d["layers"] if l["color"] == "#ff0000")
    assert red["count"] == 3                                      # standard joined the touching lines


@pytest.mark.skipif(not VP.find_vpype(), reason="vpype is not installed")
def test_real_vpype_keeps_layers_and_sublayers(app):
    app.settings["optimize"].update({"preset": "vpype", "vpype_file": "Fast.vpy"})
    d = app.upload("a.svg", SVG)["doc"]
    assert not any("vpype" in w for w in d["warnings"]), d["warnings"]
    red = next(l for l in d["layers"] if l["color"] == "#ff0000")
    blue = next(l for l in d["layers"] if l["color"] == "#0000ff")
    assert red["count"] == 3 and blue["count"] == 1               # linemerge joined two lines
    assert {s["name"] for s in red["subs"]} == {"Ebene_1", "Ebene_2"}
    pts = [p for t, p in app.doc["layers"][0]["tagged"]]
    assert any(p[0] == pytest.approx((10, 10), abs=0.01) or p[-1] == pytest.approx((10, 10), abs=0.01)
               for p in pts)                                      # coordinates survive the round trip
    # editing the pipeline file is picked up on the next calculation: drop lines under 11 mm
    with open(os.path.join(S.DATA, "vpype", "Fast.vpy"), "a", encoding="utf-8") as f:
        f.write("filter --min-length 11mm\n")
    app.process({})
    counts = {l["color"]: l["count"] for l in app.doc["layers"]}
    assert counts.get("#ff0000") == 2 and not counts.get("#0000ff")   # 20 mm line + square left


@pytest.mark.skipif(not VP.find_vpype(), reason="vpype is not installed")
def test_vpype_error_falls_back(app):
    with open(os.path.join(VP.pipeline_dir(S.DATA), "Broken.vpy"), "w", encoding="utf-8") as f:
        f.write("no-such-command\n")
    app.settings["optimize"].update({"preset": "vpype", "vpype_file": "Broken.vpy"})
    d = app.upload("a.svg", SVG)["doc"]
    assert any(w.startswith("vpype:") and "standard optimization" in w for w in d["warnings"])
    assert sum(l["count"] for l in d["layers"]) == 4
