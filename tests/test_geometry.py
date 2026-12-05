import cadquery as cq
import numpy as np
import pytest
import trimesh

from openquote.geometry import GeometryError, analyze, analyze_isolated
from openquote.pricing import load_config, quote
from tests.helpers import box_stl, cq_stl_bytes, plate_with_holes, step_bytes, stl_bytes

CFG = load_config()


# --- regression: STL triangles were priced as CAD faces -------------------
@pytest.mark.parametrize("sections", [16, 32, 720])
def test_cylinder_face_count_independent_of_tessellation(sections):
    m = trimesh.creation.cylinder(radius=20, height=40, sections=sections)
    assert analyze(stl_bytes(m), "c.stl").face_count == 3


def test_price_independent_of_tessellation():
    prices = []
    for sections in (32, 720):
        g = analyze(stl_bytes(trimesh.creation.cylinder(radius=20, height=40, sections=sections)), "c.stl")
        prices.append(quote(g, "Aluminum 6061", 1, "As machined", CFG).unit_price)
    assert prices[0] == pytest.approx(prices[1], rel=0.02)


def test_fine_sphere_not_absurdly_priced():
    g = analyze(stl_bytes(trimesh.creation.icosphere(subdivisions=6, radius=20)), "s.stl")
    assert quote(g, "Aluminum 6061", 1, "As machined", CFG).unit_price < 200


# --- STL units -------------------------------------------------------------
@pytest.mark.parametrize("unit,factor", [("mm", 1), ("cm", 10), ("m", 1000), ("inch", 25.4)])
def test_stl_units(unit, factor):
    g = analyze(box_stl((2, 1, 0.5)), "i.stl", unit)
    assert g.bbox_mm == pytest.approx((2 * factor, 1 * factor, 0.5 * factor))


def test_unknown_unit_rejected():
    with pytest.raises(GeometryError):
        analyze(box_stl(), "i.stl", "furlong")


# --- STL repair, holes, bodies ---------------------------------------------
def test_small_gap_is_repaired_not_flagged():
    m = trimesh.creation.box(extents=(50, 30, 10))
    broken = trimesh.Trimesh(m.vertices, m.faces[:-2], process=False)
    g = analyze(stl_bytes(broken), "o.stl")
    assert not g.volume_approximate
    assert g.volume_mm3 == pytest.approx(15000)


def test_badly_broken_mesh_is_flagged_approximate():
    s = trimesh.creation.icosphere()
    broken = trimesh.Trimesh(s.vertices, s.faces[::3], process=False)
    g = analyze(stl_bytes(broken), "o.stl")
    assert g.volume_approximate
    assert quote(g, "Aluminum 6061", 1, "As machined", CFG).needs_manual_review


def test_stl_through_holes_match_step():
    wp = plate_with_holes()
    assert analyze(cq_stl_bytes(wp), "p.stl").hole_count == 4
    assert analyze(step_bytes(wp), "p.step").hole_count == 4


def test_stl_solid_block_has_no_holes():
    assert analyze(cq_stl_bytes(cq.Workplane("XY").box(30, 30, 30)), "b.stl").hole_count == 0


def test_stl_multiple_bodies_detected_and_flagged():
    a = trimesh.creation.box(extents=(10, 10, 10))
    b = trimesh.creation.box(extents=(10, 10, 10)).apply_translation((100, 0, 0))
    g = analyze(stl_bytes(trimesh.util.concatenate([a, b])), "two.stl")
    assert g.body_count == 2
    assert quote(g, "Aluminum 6061", 1, "As machined", CFG).needs_manual_review


def test_inverted_normals_still_positive_volume():
    m = trimesh.creation.box(extents=(50, 30, 10))
    m.invert()
    assert analyze(stl_bytes(m), "i.stl").volume_mm3 == pytest.approx(15000)


def test_ascii_stl():
    txt = trimesh.creation.box(extents=(5, 5, 5)).export(file_type="stl_ascii")
    assert analyze(txt.encode(), "a.stl").bbox_mm == pytest.approx((5, 5, 5))


def test_suspicious_size_adds_units_note():
    g = analyze(box_stl((2, 1, 0.5)), "i.stl")
    assert any("units" in n for n in g.notes)


# --- STEP ------------------------------------------------------------------
def test_step_counterbore_is_one_hole():
    wp = cq.Workplane("XY").box(60, 60, 20).faces(">Z").workplane().cboreHole(6, 12, 5)
    assert analyze(step_bytes(wp), "c.step").hole_count == 1


def test_step_rounded_and_pocket_features_are_not_holes():
    rounded = cq.Workplane("XY").box(80, 50, 20).edges("|Z").fillet(5)
    pocket = (cq.Workplane("XY").box(80, 50, 20).faces(">Z").workplane()
              .rect(40, 20).cutBlind(-8).edges("|Z").fillet(3))
    assert analyze(step_bytes(rounded), "a.step").hole_count == 0
    assert analyze(step_bytes(pocket), "a.step").hole_count == 0


def test_step_tube_bore_is_one_hole():
    tube = cq.Workplane("XY").circle(20).circle(15).extrude(40)
    assert analyze(step_bytes(tube), "t.step").hole_count == 1


def test_step_bbox_is_exact_for_round_parts():
    g = analyze(step_bytes(cq.Workplane("XY").circle(20).extrude(40)), "c.step")
    assert g.bbox_mm == pytest.approx((40, 40, 40), abs=1e-3)


def test_step_multiple_bodies_counted_not_dropped():
    comp = cq.Compound.makeCompound([cq.Workplane("XY").box(20, 20, 20).val(),
                                     cq.Workplane("XY").box(20, 20, 20).translate((200, 0, 0)).val()])
    g = analyze(step_bytes(cq.Workplane("XY").newObject([comp])), "a.step")
    assert g.body_count == 2
    assert g.volume_mm3 == pytest.approx(16000)
    assert quote(g, "Aluminum 6061", 1, "As machined", CFG).needs_manual_review


def test_step_surface_only_rejected_with_clear_message():
    face = cq.Face.makeFromWires(cq.Wire.makePolygon(
        [cq.Vector(0, 0, 0), cq.Vector(50, 0, 0), cq.Vector(50, 50, 0), cq.Vector(0, 50, 0)], close=True))
    with pytest.raises(GeometryError, match="no solid"):
        analyze(step_bytes(cq.Workplane("XY").newObject([face])), "f.step")


# --- bad input -------------------------------------------------------------
@pytest.mark.parametrize("name,data", [
    ("a.dwg", b"x"), ("e.stl", b""), ("j.stl", b"hello world" * 50),
    ("e.step", b""), ("j.step", b"not a step file"),
    ("t.stl", box_stl()[:100]),
])
def test_bad_files_raise_geometry_error(name, data):
    with pytest.raises(GeometryError):
        analyze(data, name)


# --- isolation -------------------------------------------------------------
def test_isolated_matches_in_process():
    data = step_bytes(plate_with_holes())
    assert analyze_isolated(data, "p.step") == analyze(data, "p.step")


def test_isolated_reports_bad_files_as_geometry_error():
    with pytest.raises(GeometryError):
        analyze_isolated(b"junk", "x.step")


def test_isolated_timeout_is_enforced():
    with pytest.raises(GeometryError, match="longer than"):
        analyze_isolated(step_bytes(plate_with_holes()), "p.step", timeout=0.2)


def test_isolated_survives_hostile_step():
    hostile = (b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n"
               + b"#1=CARTESIAN_POINT('',(0.,0.,0.));\n" * 50000 + b"ENDSEC;\nEND-ISO-10303-21;\n")
    with pytest.raises(GeometryError):
        analyze_isolated(hostile, "h.step")


def test_isolated_memory_cap_turns_into_clean_error(monkeypatch):
    monkeypatch.setenv("OPENQUOTE_MAX_MEM_MB", "150")
    with pytest.raises(GeometryError):
        analyze_isolated(step_bytes(plate_with_holes()), "p.step")


# --- orientation: a rotated part must price like the same part unrotated ----
def _rotated(wp):
    return wp.rotate((0, 0, 0), (0, 0, 1), 30).rotate((0, 0, 0), (1, 0, 0), 20)


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_rotated_part_has_same_size_and_price(kind):
    enc = step_bytes if kind == "step" else cq_stl_bytes
    wp = plate_with_holes()
    a = analyze(enc(wp), f"a.{kind}")
    b = analyze(enc(_rotated(wp)), f"b.{kind}")
    assert b.bbox_mm == pytest.approx(a.bbox_mm, rel=0.01)
    pa = quote(a, "Aluminum 6061", 100, "As machined", CFG).unit_price
    pb = quote(b, "Aluminum 6061", 100, "As machined", CFG).unit_price
    assert pb == pytest.approx(pa, rel=0.03)


@pytest.mark.parametrize("kind", ["step", "stl"])
def test_rotated_round_part_is_measured_exactly(kind):
    enc = step_bytes if kind == "step" else cq_stl_bytes
    pin = cq.Workplane("XY").circle(10).extrude(50).rotate((0, 0, 0), (1, 0, 0), 40).rotate((0, 0, 0), (0, 1, 0), 25)
    assert analyze(enc(pin), f"p.{kind}").bbox_mm == pytest.approx((50, 20, 20), abs=0.1)


def test_axis_aligned_step_keeps_exact_bbox():
    assert analyze(step_bytes(cq.Workplane("XY").box(80, 50, 20)), "b.step").bbox_mm == pytest.approx((80, 50, 20))


def test_rotated_part_fits_envelope_it_could_be_reoriented_into():
    # 700 x 20 x 20 bar rotated 45 degrees has a ~500 mm diagonal bbox but is still 700 long
    bar = cq.Workplane("XY").box(700, 20, 20).rotate((0, 0, 0), (0, 0, 1), 45)
    g = analyze(step_bytes(bar), "bar.step")
    assert g.bbox_mm[0] == pytest.approx(700, rel=0.01)


# --- setups ----------------------------------------------------------------
_BLOCK = cq.Workplane("XY").box(80, 50, 20)
_TOP = _BLOCK.faces(">Z").workplane().rect(40, 20).cutBlind(-8)
_BOTTOM = _BLOCK.faces("<Z").workplane().rect(40, 20).cutBlind(-8)
_BOTH = _TOP.faces("<Z").workplane().rect(40, 20).cutBlind(-8)


@pytest.mark.parametrize("name,wp,expected", [
    ("plain block", _BLOCK, 1),
    ("through holes", plate_with_holes(), 1),
    ("top pocket only", _TOP, 1),
    ("underside pocket only", _BOTTOM, 1),
    ("pockets on both sides", _BOTH, 2),
])
@pytest.mark.parametrize("kind", ["step", "stl"])
def test_setup_estimate(name, wp, expected, kind):
    enc = step_bytes if kind == "step" else cq_stl_bytes
    assert analyze(enc(wp), f"p.{kind}").setups == expected


def test_setup_estimate_survives_rotation_and_flipping():
    assert analyze(step_bytes(_BOTH.rotate((0, 0, 0), (0, 1, 0), 37).rotate((0, 0, 0), (1, 0, 0), 15)), "r.step").setups == 2
    assert analyze(step_bytes(_TOP.rotate((0, 0, 0), (1, 0, 0), 180)), "f.step").setups == 1


def test_side_hole_needs_extra_setup_in_step():
    side = _BLOCK.faces(">X").workplane().hole(8, 15)
    assert analyze(step_bytes(side), "s.step").setups == 2


def test_two_side_holes_on_the_same_axis_are_one_extra_setup():
    both_ends = _BLOCK.faces(">X").workplane().hole(8, 15).faces("<X").workplane().hole(8, 15)
    assert analyze(step_bytes(both_ends), "s.step").setups == 2


@pytest.mark.parametrize("sections", [8, 12, 16, 24, 32, 64, 720])
def test_round_stl_never_looks_like_it_needs_a_flip(sections):
    m = trimesh.creation.cylinder(radius=20, height=40, sections=sections)
    assert analyze(stl_bytes(m), "c.stl").setups == 1
