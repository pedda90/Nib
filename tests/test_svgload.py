"""Tests for SVG loading edge cases."""
import io

import svgload


def test_svgload_ignores_commented_big_path():
    big_d = "M0,0 " + " ".join(f"L{i},{i % 5}" for i in range(1, 500))
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
        f'<!-- <path d="{big_d}" stroke="#ff0000"/> -->'
        f'<path d="{big_d}" stroke="#000000"/>'
        '</svg>'
    )
    res = svgload.load_svg(io.BytesIO(svg.encode("utf-8")))
    assert len(res.polylines) == 1
    assert res.polylines[0].color == "#000000"
    assert len(res.polylines[0].pts) == 500
