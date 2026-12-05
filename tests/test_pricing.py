import copy
import subprocess
import sys

import pytest

from openquote.geometry import PartGeometry
from openquote.pricing import load_config, quote

CFG = load_config()


def geo(**kw):
    base = dict(bbox_mm=(50, 30, 10), volume_mm3=15000, surface_area_mm2=6200, face_count=6)
    base.update(kw)
    return PartGeometry(**base)


def q(g=None, material="Aluminum 6061", qty=1, finish="As machined", cfg=CFG, **kw):
    return quote(g or geo(), material, qty, finish, cfg, **kw)


def test_pricing_does_not_import_a_cad_kernel():
    code = ("import sys, openquote.pricing; "
            "bad = [m for m in ('cadquery', 'OCP', 'trimesh') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code], cwd=".").returncode == 0


def test_total_equals_unit_times_qty_exactly():
    for qty in (1, 3, 7, 13, 99):
        r = q(qty=qty)
        assert r.total_price == round(r.unit_price * qty, 2)


def test_discount_tiers_monotonic():
    prices = [q(qty=n).unit_price for n in (1, 10, 50, 100)]
    assert prices == sorted(prices, reverse=True)


def test_rush_costs_more_and_is_faster():
    base, rushed = q(), q(rush=True)
    assert rushed.unit_price > base.unit_price and rushed.lead_days < base.lead_days
    assert "Rush surcharge" in rushed.breakdown


def test_finish_adds_cost_and_lead_time():
    base, anod = q(), q(finish="Anodize type II")
    assert anod.unit_price > base.unit_price and anod.lead_days > base.lead_days


@pytest.mark.parametrize("kw", [dict(qty=0), dict(qty=-5), dict(qty=2.7), dict(qty=True),
                                dict(qty="3"), dict(material="Unobtainium"), dict(finish="Chrome")])
def test_invalid_inputs_raise_instead_of_silently_coercing(kw):
    with pytest.raises(ValueError):
        q(**kw)


def test_whole_number_float_quantity_ok():
    assert q(qty=3.0).total_price == q(qty=3).total_price


@pytest.mark.parametrize("g,fragment", [
    (geo(bbox_mm=(900, 30, 10)), "envelope"),
    (geo(body_count=3), "separate bodies"),
    (geo(volume_mm3=0.0), "volume"),
    (geo(hole_count=500), "holes"),
    (geo(bbox_mm=(50, 30, 0.5)), "thin"),
    (geo(volume_approximate=True), "watertight"),
])
def test_review_triggers(g, fragment):
    r = q(g)
    assert r.needs_manual_review
    assert any(fragment in s for s in r.review_reasons)


def test_clean_part_is_not_flagged():
    assert not q().needs_manual_review


def test_huge_quantity_flagged_for_quantity_and_lead_time():
    r = q(qty=100000)
    assert r.needs_manual_review
    text = " ".join(r.review_reasons)
    assert "Quantity" in text and "lead time" in text


def test_envelope_rotation_allowed():
    # Longest dimension fits the longest axis regardless of order given.
    assert not q(geo(bbox_mm=(590, 390, 290))).needs_manual_review


def test_prices_are_finite_and_positive_across_materials():
    for m in CFG["materials"]:
        for f in CFG["finishes"]:
            r = q(material=m, finish=f)
            assert 0 < r.unit_price < 1e6


def test_geometry_notes_pass_through():
    assert q(geo(notes=["hello"])).notes == ["hello"]


def test_config_not_mutated_by_quote():
    before = copy.deepcopy(CFG)
    q(qty=50, rush=True)
    assert CFG == before


# --- model structure ---------------------------------------------------------
def test_quantity_discount_applies_to_machining_only_not_setup():
    one, hundred = q(qty=1), q(qty=100)
    assert hundred.breakdown["Setup (per part)"] == pytest.approx(one.breakdown["Setup (per part)"] / 100, abs=0.01)
    assert hundred.breakdown["Machining"] == pytest.approx(one.breakdown["Machining"] * (1 - 0.22), abs=0.01)


def test_extra_setups_add_one_time_cost_and_handling_time():
    base, flipped = q(), q(geo(setups=2))
    assert flipped.breakdown["Setup (per part)"] == pytest.approx(
        base.breakdown["Setup (per part)"] + CFG["shop"]["extra_setup_cost"], abs=0.01)
    assert flipped.machine_minutes_per_part == pytest.approx(
        base.machine_minutes_per_part + CFG["machining"]["extra_setup_handling_min"], abs=0.1)
    assert flipped.unit_price > base.unit_price


def test_extra_setup_cost_is_amortized_over_quantity():
    d = q(geo(setups=3), qty=10).breakdown["Setup (per part)"] - q(geo(setups=1), qty=10).breakdown["Setup (per part)"]
    assert d == pytest.approx(2 * CFG["shop"]["extra_setup_cost"] / 10, abs=0.01)


def test_hard_materials_cost_much_more_to_machine_than_aluminum():
    # A removal-heavy part: fixed handling time doesn't scale with material, cutting time does.
    g = geo(bbox_mm=(100, 60, 30), volume_mm3=60000, surface_area_mm2=30000, planar_area_mm2=20000)
    al = q(g, "Aluminum 6061", qty=10).breakdown["Machining"]
    ss = q(g, "Stainless 304", qty=10).breakdown["Machining"]
    steel = q(g, "Mild steel 1018", qty=10).breakdown["Machining"]
    assert ss > 2.5 * al and steel > 1.5 * al and ss > steel


def test_old_config_without_setup_keys_still_works_with_defaults():
    import yaml
    from openquote.pricing import validate_config
    raw = yaml.safe_load(open("openquote/default_config.yaml"))
    raw["shop"].pop("extra_setup_cost")
    raw["machining"].pop("extra_setup_handling_min")
    cfg = validate_config(raw)
    assert cfg["shop"]["extra_setup_cost"] == 25.0
    assert q(geo(setups=2), cfg=cfg).unit_price > q(cfg=cfg).unit_price


# --- 0.3 pricing fixes --------------------------------------------------------
def test_flat_plate_is_not_priced_like_3d_contouring():
    # 300x200x6 plate: two big flat faces. Used to cost ~60 min of "finishing".
    plate = geo(bbox_mm=(300, 200, 6), volume_mm3=300 * 200 * 6, surface_area_mm2=2 * 60000 + 2 * 3000 + 2 * 1200,
                planar_area_mm2=2 * 60000 + 2 * 3000 + 2 * 1200)
    assert q(plate).machine_minutes_per_part < 15


def test_curved_surface_costs_more_to_finish_than_flat():
    flat = geo(planar_area_mm2=6200)
    curved = geo(planar_area_mm2=1000)
    assert q(curved).machine_minutes_per_part > q(flat).machine_minutes_per_part


def test_unknown_planar_area_falls_back_to_old_blended_rate():
    assert q(geo(planar_area_mm2=None)).unit_price > 0


def test_thin_plate_is_cut_from_standard_thickness_not_double_margin():
    r = q(geo(bbox_mm=(100, 50, 6), volume_mm3=30000, surface_area_mm2=11000, planar_area_mm2=11000))
    assert r.stock_mm[2] == 6.0
    r2 = q(geo(bbox_mm=(100, 50, 6.2), volume_mm3=31000, surface_area_mm2=11000, planar_area_mm2=11000))
    assert r2.stock_mm[2] == 8.0


def test_stock_thickness_tolerates_measurement_noise():
    assert q(geo(bbox_mm=(80, 50, 20.12), volume_mm3=70000)).stock_mm[2] == 20.0


def test_disabling_plate_sizes_uses_margin():
    cfg = copy.deepcopy(CFG)
    cfg["shop"]["stock_thicknesses_mm"] = []
    assert q(geo(bbox_mm=(100, 50, 6), volume_mm3=30000), cfg=cfg).stock_mm[2] == 6 + 2 * cfg["shop"]["stock_margin_mm"]


def test_programming_grows_with_complexity_and_amortizes():
    simple, complex_ = q(geo(face_count=6), qty=1), q(geo(face_count=200), qty=1)
    assert complex_.breakdown["Programming (per part)"] > 3 * simple.breakdown["Programming (per part)"]
    assert q(geo(face_count=200), qty=100).breakdown["Programming (per part)"] == pytest.approx(
        complex_.breakdown["Programming (per part)"] / 100, abs=0.01)


def test_minimum_material_charge_applies_to_order_not_each_part():
    one, hundred = q(geo(bbox_mm=(15, 10, 8), volume_mm3=1000), qty=1), q(geo(bbox_mm=(15, 10, 8), volume_mm3=1000), qty=100)
    assert one.breakdown["Material"] == CFG["shop"]["min_material_charge"]
    assert hundred.breakdown["Material"] < one.breakdown["Material"]


def test_time_scale_scales_machine_minutes():
    cfg = copy.deepcopy(CFG)
    cfg["machining"]["time_scale"] = 2.0
    assert q(cfg=cfg).machine_minutes_per_part == pytest.approx(2 * q().machine_minutes_per_part, abs=0.2)


def test_v02_config_without_new_keys_still_loads_and_prices():
    import yaml
    from openquote.pricing import validate_config
    raw = yaml.safe_load(open("openquote/default_config.yaml"))
    for k in ("programmer_rate_per_hour", "material_waste_pct", "min_material_charge", "stock_thicknesses_mm"):
        raw["shop"].pop(k)
    for k in ("planar_min_per_cm2", "programming_base_min", "programming_min_per_face", "time_scale"):
        raw["machining"].pop(k)
    cfg = validate_config(raw)
    assert q(cfg=cfg).unit_price > 0
