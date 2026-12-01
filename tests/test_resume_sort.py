"""A resume point from a Nib that sorted the lines differently isn't offered.

Run with:  python -m pytest tests
"""
import pytest

import server as S

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
<line x1="80" y1="80" x2="90" y2="80" stroke="#000"/><line x1="10" y1="10" x2="20" y2="10" stroke="#000"/>
<line x1="50" y1="50" x2="50" y2="60" stroke="#000"/></svg>"""


@pytest.fixture
def app():
    return S.App()           # conftest keeps settings, resume point and file memory in tmp_path


def _state(app, **extra):
    layer = app.doc["layers"][0]
    st = {"path_key": app.path_key(layer["paths"][1]), "hash": app.doc["hash"], "opts": app.doc["opts"],
          "name": app.doc["name"], "layer_ids": [layer["id"]], "layer": 0, "path": 1, "finished": False}
    st.update(extra)
    S.save_json(S.JOBSTATE_FILE, st)


def test_resume_needs_the_same_sort_version(app):
    app.upload("a.svg", SVG)
    _state(app, sort_v=S.O.SORT_VERSION)
    assert app.resume_info()["path"] == 1
    _state(app)                                   # saved by Nib 1.3 (no sort_v): different order
    assert app.resume_info() is None
