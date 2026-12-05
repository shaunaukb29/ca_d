"""Transparent, config-driven cost model. No geometry code lives here."""
from __future__ import annotations

import copy
import math
import os
from dataclasses import dataclass, field

import yaml

from .geometry import PartGeometry

DEFAULT_CONFIG = os.path.join(os.path.dirname(__file__), "default_config.yaml")

# Guard rails used only when a config omits them (older v0.1 configs).
REVIEW_DEFAULTS = {"max_hole_count": 60, "min_dimension_mm": 1.0,
                   "max_quantity": 1000, "max_lead_days": 60}
# Added in 0.2; used when an older config doesn't have them yet.
SETUP_DEFAULTS = {"extra_setup_cost": 25.0, "extra_setup_handling_min": 5.0}
# Added in 0.3; used when an older config doesn't have them yet.
SHOP_DEFAULTS_V3 = {"programmer_rate_per_hour": 60.0, "material_waste_pct": 8.0, "min_material_charge": 4.0}
MACHINING_DEFAULTS_V3 = {"planar_min_per_cm2": 0.005, "programming_base_min": 10.0,
                         "programming_min_per_face": 0.3, "time_scale": 1.0}
# Common metric plate/bar thicknesses (mm). The thinnest side of a part is cut from
# the next size up, because shops buy plate at standard thicknesses.
STOCK_THICKNESSES_MM = [3, 4, 5, 6, 8, 10, 12, 15, 16, 20, 25, 30, 32, 40, 50, 60, 75, 80, 100]


class ConfigError(ValueError):
    """The cost model is unusable. .problems lists everything wrong, so a shop
    owner can fix it in one pass instead of one error at a time."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("Invalid cost model:\n- " + "\n- ".join(self.problems))


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check(problems, cfg, path, *, lo=None, hi=None, gt=None, required=True):
    """Validate a number at a dotted path; returns nothing, appends to problems."""
    node = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            if required:
                problems.append(f"{path}: missing")
            return
        node = node[part]
    if not _is_num(node):
        problems.append(f"{path}: must be a number (got {node!r})")
    elif lo is not None and node < lo:
        problems.append(f"{path}: must be at least {lo} (got {node})")
    elif gt is not None and node <= gt:
        problems.append(f"{path}: must be greater than {gt} (got {node})")
    elif hi is not None and node > hi:
        problems.append(f"{path}: must be at most {hi} (got {node})")


def validate_config(cfg) -> dict:
    """Return a normalized deep copy of cfg, or raise ConfigError listing every problem."""
    if not isinstance(cfg, dict):
        raise ConfigError(["The file must be a YAML mapping with sections like 'shop' and 'materials'."])
    p: list = []
    for section in ("shop", "machining", "materials", "finishes", "quantity_discounts", "lead_time"):
        if not isinstance(cfg.get(section), dict):
            p.append(f"{section}: missing or not a mapping")
    if p:
        raise ConfigError(p)

    c = copy.deepcopy(cfg)
    shop = c["shop"]
    shop.setdefault("currency", "$")
    if not isinstance(shop["currency"], str):
        p.append("shop.currency: must be text, e.g. \"$\"")
    if "contact" in shop and not isinstance(shop["contact"], str):
        p.append("shop.contact: must be text")
    _check(p, c, "shop.machine_rate_per_hour", gt=0, hi=100000)
    _check(p, c, "shop.setup_cost", lo=0, hi=1e7)
    shop.setdefault("extra_setup_cost", SETUP_DEFAULTS["extra_setup_cost"])
    _check(p, c, "shop.extra_setup_cost", lo=0, hi=1e7)
    for k, v in SHOP_DEFAULTS_V3.items():
        shop.setdefault(k, v)
    _check(p, c, "shop.programmer_rate_per_hour", lo=0, hi=100000)
    _check(p, c, "shop.material_waste_pct", lo=0, hi=500)
    _check(p, c, "shop.min_material_charge", lo=0, hi=1e7)
    shop.setdefault("stock_thicknesses_mm", list(STOCK_THICKNESSES_MM))
    st = shop["stock_thicknesses_mm"]
    if not (isinstance(st, (list, tuple)) and all(_is_num(x) and x > 0 for x in st)):
        p.append("shop.stock_thicknesses_mm: must be a list of positive numbers (or [] to disable)")
    else:
        shop["stock_thicknesses_mm"] = sorted(float(x) for x in st)
    _check(p, c, "shop.margin_pct", lo=0, hi=1000)
    _check(p, c, "shop.stock_margin_mm", lo=0, hi=1000)
    env = shop.get("max_envelope_mm")
    if not (isinstance(env, (list, tuple)) and len(env) == 3 and all(_is_num(x) and x > 0 for x in env)):
        p.append("shop.max_envelope_mm: must be three positive numbers, e.g. [600, 400, 300]")

    c["machining"].setdefault("extra_setup_handling_min", SETUP_DEFAULTS["extra_setup_handling_min"])
    for k, v in MACHINING_DEFAULTS_V3.items():
        c["machining"].setdefault(k, v)
    _check(p, c, "machining.mrr_cm3_per_min", gt=0)
    _check(p, c, "machining.time_scale", gt=0, hi=100)
    for k in ("finishing_min_per_cm2", "planar_min_per_cm2", "min_per_hole", "min_per_face",
              "base_handling_min", "extra_setup_handling_min", "programming_base_min",
              "programming_min_per_face"):
        _check(p, c, f"machining.{k}", lo=0)

    for section, fields in (("materials", ("price_per_kg", "density", "machinability")),
                            ("finishes", ("per_part", "lead_days"))):
        items = c[section]
        if not items:
            p.append(f"{section}: needs at least one entry")
        for name, spec in items.items():
            if not isinstance(name, str):
                p.append(f"{section}: name {name!r} must be text (put it in quotes)")
                continue
            if not isinstance(spec, dict):
                p.append(f"{section}.{name}: must be a mapping")
                continue
            for f in fields:
                strict = f in ("density", "machinability")
                _check(p, {section: {name: spec}}, f"{section}.{name}.{f}",
                       gt=0 if strict else None, lo=None if strict else 0)

    clean_disc = {}
    for k, v in c["quantity_discounts"].items():
        try:
            qk = int(k)
            if qk < 1 or str(qk) != str(k).strip():
                raise ValueError
        except (TypeError, ValueError):
            p.append(f"quantity_discounts: key {k!r} must be a whole number >= 1")
            continue
        if not _is_num(v) or not 0 <= v < 100:
            p.append(f"quantity_discounts.{k}: must be a percentage from 0 up to (not including) 100 (got {v!r})")
            continue
        clean_disc[qk] = float(v)
    c["quantity_discounts"] = clean_disc

    _check(p, c, "lead_time.base_days", lo=0)
    _check(p, c, "lead_time.hours_per_day", gt=0, hi=24)
    _check(p, c, "lead_time.rush_multiplier", lo=1)

    rr = c.setdefault("review_rules", {}) or {}
    c["review_rules"] = rr = {**REVIEW_DEFAULTS, **rr}
    for k in ("max_hole_count", "min_dimension_mm"):
        _check(p, c, f"review_rules.{k}", lo=0)
    for k in ("max_quantity", "max_lead_days"):
        _check(p, c, f"review_rules.{k}", lo=1)

    ui = c.setdefault("ui", {}) or {}
    c["ui"] = ui = {"show_breakdown": True, **ui}
    if not isinstance(ui["show_breakdown"], bool):
        p.append("ui.show_breakdown: must be true or false")

    if p:
        raise ConfigError(p)
    return c


def parse_config(text) -> dict:
    """Parse and validate YAML text (str or bytes)."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError([f"Not valid YAML: {str(e).splitlines()[0] if str(e) else 'parse error'}"]) from e
    return validate_config(raw)


def load_config(path=None) -> dict:
    with open(path or DEFAULT_CONFIG, "r", encoding="utf-8") as f:
        return parse_config(f.read())


@dataclass
class Quote:
    unit_price: float
    total_price: float
    lead_days: int
    breakdown: dict
    machine_minutes_per_part: float
    stock_mm: tuple
    needs_manual_review: bool = False
    review_reasons: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def _discount_pct(table: dict, qty: int) -> float:
    pct = 0.0
    for threshold, d in sorted(table.items(), key=lambda kv: int(kv[0])):
        if qty >= int(threshold):
            pct = float(d)
    return pct


def quote(geo: PartGeometry, material: str, qty: int, finish: str,
          cfg: dict, rush: bool = False) -> Quote:
    shop, mach = cfg["shop"], cfg["machining"]
    if material not in cfg["materials"]:
        raise ValueError(f"Unknown material '{material}'.")
    if finish not in cfg["finishes"]:
        raise ValueError(f"Unknown finish '{finish}'.")
    if isinstance(qty, bool) or not isinstance(qty, (int, float)) or qty != int(qty) or qty < 1:
        raise ValueError(f"Quantity must be a whole number of at least 1 (got {qty!r}).")
    qty = int(qty)
    mat, fin = cfg["materials"][material], cfg["finishes"][finish]
    rr = {**REVIEW_DEFAULTS, **cfg.get("review_rules", {})}

    # Never output a confident wrong number: flag odd parts for a human.
    reasons = []
    env = sorted(shop["max_envelope_mm"], reverse=True)
    if any(d > e for d, e in zip(geo.bbox_mm, env)):
        reasons.append("Part exceeds the shop's machine envelope.")
    if geo.body_count > 1:
        reasons.append(f"The file contains {geo.body_count} separate bodies (an assembly or several parts). "
                       "Upload one part per file.")
    if geo.volume_mm3 < 1.0:
        reasons.append("The part has no measurable volume.")
    if geo.hole_count > rr["max_hole_count"]:
        reasons.append(f"Many holes ({geo.hole_count}); needs a human look.")
    if geo.bbox_mm[2] < rr["min_dimension_mm"]:
        reasons.append("Very thin feature or sheet-like part.")
    if geo.volume_approximate:
        reasons.append("Mesh isn't watertight, so volume is approximate. Upload STEP for accuracy.")
    if qty > rr["max_quantity"]:
        reasons.append(f"Quantity {qty:,} is above the automatic quoting limit of {rr['max_quantity']:,}.")

    # Stock: long sides get a cleanup margin; the thinnest side is cut from the next
    # standard plate thickness (a 6 mm part is not machined from 12 mm stock).
    m = shop["stock_margin_mm"] * 2
    a, b, t = geo.bbox_mm
    # Allow ~1% measurement noise (STL extents are estimated), so a 20.05 mm reading
    # still means "20 mm plate" and the price doesn't jump with the part's rotation.
    tol = max(0.05, 0.01 * t)
    plates = [x for x in shop.get("stock_thicknesses_mm", STOCK_THICKNESSES_MM) if x >= t - tol]
    stock_t = plates[0] if plates else t + m
    stock = (a + m, b + m, stock_t)
    stock_cm3 = math.prod(stock) / 1000.0
    part_cm3 = geo.volume_mm3 / 1000.0
    removed_cm3 = max(stock_cm3 - part_cm3, 0.0)
    shop_ = {**SHOP_DEFAULTS_V3, **shop}
    mach = {**MACHINING_DEFAULTS_V3, **mach}
    material_cost = stock_cm3 * mat["density"] / 1000.0 * mat["price_per_kg"] * (1 + shop_["material_waste_pct"] / 100.0)
    # A minimum applies to the whole order (a bar has to be bought), not to each part.
    material_cost = max(material_cost * qty, shop_["min_material_charge"]) / qty

    # Machining minutes per part. Flat faces are cut fast with a face mill; curved
    # surfaces need slower finishing passes, so the two are timed separately.
    f = 1.0 / max(mat["machinability"], 0.1)
    rough = removed_cm3 / mach["mrr_cm3_per_min"] * f
    if geo.planar_area_mm2 is None:  # geometry from an older caller: one blended rate
        finishing = geo.surface_area_mm2 / 100.0 * mach["finishing_min_per_cm2"] * f
    else:
        planar = min(geo.planar_area_mm2, geo.surface_area_mm2)
        finishing = (planar / 100.0 * mach["planar_min_per_cm2"]
                     + (geo.surface_area_mm2 - planar) / 100.0 * mach["finishing_min_per_cm2"]) * f
    features = geo.hole_count * mach["min_per_hole"] + geo.face_count * mach["min_per_face"]
    extra_setups = max(geo.setups, 1) - 1
    handling = mach["base_handling_min"] + extra_setups * mach["extra_setup_handling_min"]
    minutes = (rough + finishing + features + handling) * mach["time_scale"]

    # The quantity discount reflects run-time efficiency (optimized toolpaths,
    # fixturing, batching), so it applies to machining only. Setup is already
    # spread across the order; discounting it again would count the saving twice.
    disc = _discount_pct(cfg["quantity_discounts"], qty) / 100.0
    machining_cost = minutes / 60.0 * shop["machine_rate_per_hour"] * (1 - disc)
    setup_per_part = (shop["setup_cost"] + extra_setups * shop["extra_setup_cost"]) / qty
    # CAM programming grows with part complexity and is a one-time cost per order.
    prog_min = mach["programming_base_min"] + mach["programming_min_per_face"] * geo.face_count
    programming_per_part = prog_min / 60.0 * shop_["programmer_rate_per_hour"] / qty

    subtotal = material_cost + machining_cost + setup_per_part + programming_per_part + fin["per_part"]
    margin = subtotal * shop["margin_pct"] / 100.0
    unit = subtotal + margin

    lt = cfg["lead_time"]
    machine_days = math.ceil(minutes * qty / 60.0 / lt["hours_per_day"])
    lead = int(lt["base_days"]) + machine_days + int(fin["lead_days"])

    breakdown = {
        "Material": material_cost, "Machining": machining_cost,
        "Setup (per part)": setup_per_part,
        "Programming (per part)": programming_per_part, "Finish": fin["per_part"], "Margin": margin,
    }
    if rush:
        breakdown["Rush surcharge"] = unit * (lt["rush_multiplier"] - 1)
        unit *= lt["rush_multiplier"]
        lead = max(1, math.ceil(lead / 2))

    if lead > rr["max_lead_days"]:
        reasons.append(f"Estimated lead time ({lead} days) is above the automatic limit of {rr['max_lead_days']} days.")

    unit = round(unit, 2)
    return Quote(
        unit_price=unit, total_price=round(unit * qty, 2), lead_days=lead,
        breakdown={k: round(v, 2) for k, v in breakdown.items()},
        machine_minutes_per_part=round(minutes, 1),
        stock_mm=tuple(round(s, 1) for s in stock),
        needs_manual_review=bool(reasons), review_reasons=reasons,
        notes=list(geo.notes),
    )
