import copy

import pytest

from openquote.calibrate import Row, fit_time_scale, load_rows, main
from openquote.geometry import PartGeometry
from openquote.pricing import load_config, quote

from helpers import box_stl

CFG = load_config()
SHAPES = [(40, 30, 10, 12000), (80, 50, 20, 60000), (120, 60, 25, 120000), (60, 60, 12, 30000), (150, 90, 30, 250000),
          (30, 20, 8, 3000)]


def rows_from(true_scale, noise=0.0, cfg=CFG):
    truth = copy.deepcopy(cfg)
    truth["machining"]["time_scale"] = true_scale
    out = []
    for i, (a, b, c, v) in enumerate(SHAPES):
        g = PartGeometry(bbox_mm=(a, b, c), volume_mm3=v, surface_area_mm2=2 * (a * b + a * c + b * c),
                         planar_area_mm2=2 * (a * b + a * c + b * c), face_count=8)
        price = quote(g, "Aluminum 6061", 10, "As machined", truth).unit_price * (1 + noise * (-1) ** i)
        out.append(Row(f"p{i}", g, "Aluminum 6061", 10, "As machined", price))
    return out


@pytest.mark.parametrize("true_scale", [0.6, 1.0, 1.7, 2.5])
def test_recovers_known_scale(true_scale):
    fit = fit_time_scale(rows_from(true_scale), CFG)
    assert fit.time_scale == pytest.approx(true_scale, rel=0.05)
    assert fit.mape_after < 3


def test_fit_reduces_error_and_tolerates_noise():
    fit = fit_time_scale(rows_from(1.8, noise=0.08), CFG)
    assert fit.mape_after < fit.mape_before
    assert fit.time_scale == pytest.approx(1.8, rel=0.15)


def test_one_wild_quote_does_not_drag_the_fit():
    rows = rows_from(1.5)
    rows[0].price *= 6
    assert fit_time_scale(rows, CFG).time_scale == pytest.approx(1.5, rel=0.1)


def test_too_few_quotes_is_refused():
    with pytest.raises(ValueError):
        fit_time_scale(rows_from(1.0)[:2], CFG)


def test_price_below_fixed_costs_is_reported_not_crashed():
    rows = rows_from(1.0)
    rows[0].price = 1.0
    assert any("fixed costs" in w for w in fit_time_scale(rows, CFG).warnings)


def test_cli_end_to_end_writes_fitted_config(tmp_path, capsys):
    import yaml
    for i, dims in enumerate([(50, 30, 10), (80, 50, 20), (100, 60, 25), (40, 40, 15)]):
        (tmp_path / f"p{i}.stl").write_bytes(box_stl(dims))
    truth = copy.deepcopy(CFG)
    truth["machining"]["time_scale"] = 2.0
    from openquote.geometry import analyze
    lines = ["file,material,qty,price"]
    for i in range(4):
        g = analyze((tmp_path / f"p{i}.stl").read_bytes(), "x.stl")
        lines.append(f"p{i}.stl,Aluminum 6061,5,{quote(g, 'Aluminum 6061', 5, 'As machined', truth).unit_price}")
    (tmp_path / "quotes.csv").write_text("\n".join(lines))
    out = tmp_path / "fitted.yaml"
    assert main([str(tmp_path / "quotes.csv"), "--write", str(out)]) == 0
    assert yaml.safe_load(out.read_text())["machining"]["time_scale"] == pytest.approx(2.0, rel=0.06)
    assert "Average error" in capsys.readouterr().out


def test_bad_csv_row_gives_a_clear_error(tmp_path):
    (tmp_path / "q.csv").write_text("file,material,qty,price\nmissing.stl,Aluminum 6061,1,50\n")
    with pytest.raises(SystemExit) as e:
        load_rows(str(tmp_path / "q.csv"))
    assert "line 2" in str(e.value)
