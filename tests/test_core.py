import io
import trimesh
import cadquery as cq
import pytest

from openquote.geometry import analyze
from openquote.pricing import load_config, quote


def _stl(extents):
    buf = io.BytesIO()
    trimesh.creation.box(extents=extents).export(buf, file_type="stl")
    return buf.getvalue()


def test_stl_box_geometry():
    g = analyze(_stl((50, 30, 10)), "b.stl")
    assert g.bbox_mm == pytest.approx((50, 30, 10))
    assert g.volume_mm3 == pytest.approx(15000)


def test_step_holes_vs_pin(tmp_path):
    holes = cq.Workplane("XY").box(80, 50, 20).faces(">Z").workplane() \
        .rect(40, 20, forConstruction=True).vertices().hole(6)
    p = tmp_path / "h.step"
    cq.exporters.export(holes, str(p))
    assert analyze(p.read_bytes(), "h.step").hole_count == 4
    pin = cq.Workplane("XY").box(80, 50, 20).faces(">Z").workplane().circle(5).extrude(10)
    p2 = tmp_path / "p.step"
    cq.exporters.export(pin, str(p2))
    assert analyze(p2.read_bytes(), "p.step").hole_count == 0


def test_price_scales_and_discounts():
    cfg = load_config()
    g = analyze(_stl((50, 30, 10)), "b.stl")
    q1 = quote(g, "Aluminum 6061", 1, "As machined", cfg)
    q100 = quote(g, "Aluminum 6061", 100, "As machined", cfg)
    assert q100.unit_price < q1.unit_price
    assert quote(g, "Stainless 304", 1, "As machined", cfg).unit_price > q1.unit_price
    assert quote(g, "Aluminum 6061", 1, "As machined", cfg, rush=True).unit_price > q1.unit_price


def test_oversize_goes_to_manual_review():
    cfg = load_config()
    g = analyze(_stl((900, 30, 10)), "big.stl")
    assert quote(g, "Aluminum 6061", 1, "As machined", cfg).needs_manual_review


def test_bad_extension():
    with pytest.raises(ValueError):
        analyze(b"x", "a.dwg")
