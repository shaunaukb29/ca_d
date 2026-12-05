import copy

import pytest

from openquote.pricing import ConfigError, load_config, parse_config, validate_config

import yaml


def raw():
    return yaml.safe_load(open("openquote/default_config.yaml"))


def with_(mutate):
    c = raw()
    mutate(c)
    return c


def test_default_config_is_valid():
    cfg = load_config()
    assert cfg["review_rules"]["max_quantity"] == 1000
    assert cfg["ui"]["show_breakdown"] is True


def test_v01_config_without_new_sections_still_loads():
    c = raw()
    c["review_rules"] = {"max_hole_count": 60, "min_dimension_mm": 1.0}
    c.pop("ui")
    c["shop"].pop("contact")
    cfg = validate_config(c)
    assert cfg["review_rules"]["max_lead_days"] == 60
    assert cfg["shop"]["currency"] == "$"


def test_quantity_discount_keys_normalized_to_int():
    c = raw()
    c["quantity_discounts"] = {"1": 0, "25": 10}
    assert validate_config(c)["quantity_discounts"] == {1: 0.0, 25: 10.0}


@pytest.mark.parametrize("mutate,fragment", [
    (lambda c: c["machining"].update(mrr_cm3_per_min=0), "mrr_cm3_per_min"),
    (lambda c: c["lead_time"].update(hours_per_day=0), "hours_per_day"),
    (lambda c: c["lead_time"].update(hours_per_day=30), "hours_per_day"),
    (lambda c: c["lead_time"].update(rush_multiplier=0.5), "rush_multiplier"),
    (lambda c: c["shop"].pop("stock_margin_mm"), "stock_margin_mm"),
    (lambda c: c["shop"].update(machine_rate_per_hour="85"), "machine_rate_per_hour"),
    (lambda c: c["shop"].update(extra_setup_cost=-1), "extra_setup_cost"),
    (lambda c: c["machining"].update(extra_setup_handling_min="x"), "extra_setup_handling_min"),
    (lambda c: c["shop"].update(machine_rate_per_hour=float("nan")), "machine_rate_per_hour"),
    (lambda c: c["shop"].update(machine_rate_per_hour=True), "machine_rate_per_hour"),
    (lambda c: c["shop"].update(margin_pct=-5), "margin_pct"),
    (lambda c: c["shop"].update(max_envelope_mm=[600]), "max_envelope_mm"),
    (lambda c: c["shop"].update(max_envelope_mm=[600, 400, 0]), "max_envelope_mm"),
    (lambda c: c["materials"]["Aluminum 6061"].update(price_per_kg=-5), "price_per_kg"),
    (lambda c: c["materials"]["Aluminum 6061"].update(density=0), "density"),
    (lambda c: c["materials"]["Aluminum 6061"].update(machinability=0), "machinability"),
    (lambda c: c["materials"]["Aluminum 6061"].pop("density"), "density"),
    (lambda c: c.update(materials={}), "materials"),
    (lambda c: c.update(finishes={}), "finishes"),
    (lambda c: c["finishes"]["Bead blast"].update(per_part=-1), "per_part"),
    (lambda c: c.update(quantity_discounts={1: 150}), "quantity_discounts"),
    (lambda c: c.update(quantity_discounts={1: 100}), "quantity_discounts"),
    (lambda c: c.update(quantity_discounts={0: 5}), "quantity_discounts"),
    (lambda c: c.update(quantity_discounts={"ten": 5}), "quantity_discounts"),
    (lambda c: c.pop("machining"), "machining"),
    (lambda c: c["review_rules"].update(max_quantity=0), "max_quantity"),
    (lambda c: c["ui"].update(show_breakdown="yes please"), "show_breakdown"),
    (lambda c: c["materials"].update({6061: {"price_per_kg": 1, "density": 2.7, "machinability": 1}}), "6061"),
])
def test_bad_values_rejected_with_pointer_to_the_problem(mutate, fragment):
    with pytest.raises(ConfigError) as e:
        validate_config(with_(mutate))
    assert any(fragment in p for p in e.value.problems)


def test_all_problems_reported_at_once():
    c = raw()
    c["machining"]["mrr_cm3_per_min"] = 0
    c["lead_time"]["hours_per_day"] = 0
    c["shop"]["margin_pct"] = -1
    with pytest.raises(ConfigError) as e:
        validate_config(c)
    assert len(e.value.problems) == 3


@pytest.mark.parametrize("text", ["", "- a\n- b", "just a string", "shop: [unclosed", "42"])
def test_garbage_yaml_rejected_cleanly(text):
    with pytest.raises(ConfigError):
        parse_config(text)


def test_validate_does_not_mutate_input():
    c = raw()
    before = copy.deepcopy(c)
    validate_config(c)
    assert c == before


def test_unsafe_yaml_tags_rejected():
    with pytest.raises(ConfigError):
        parse_config("shop: !!python/object/apply:os.system ['echo hi']")
