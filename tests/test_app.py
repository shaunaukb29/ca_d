"""UI tests via Streamlit's AppTest, with real files going through the real
(subprocess-isolated) geometry pipeline."""
import io
from unittest import mock

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.helpers import box_stl, plate_with_holes, step_bytes

import os
APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


class FakeUpload(io.BytesIO):
    def __init__(self, data, name):
        super().__init__(data)
        self.name = name
        self.size = len(data)

    def getvalue(self):
        return super().getvalue()


def run_app(upload=None, env=None, monkeypatch=None, pre=None):
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    real = __import__("streamlit").file_uploader

    def fake_uploader(label, *a, **kw):
        if label == "Part file":
            return upload
        return None

    at = AppTest.from_file(APP, default_timeout=60)
    if pre:
        pre(at)
    with mock.patch("streamlit.file_uploader", fake_uploader):
        at.run()
    return at


def texts(at):
    out = [m.value for m in at.markdown] + [e.value for e in at.error] + [w.value for w in at.warning] \
          + [i.value for i in at.info] + [c.value for c in at.caption]
    return "\n".join(map(str, out))


def test_landing_page_renders_clean(monkeypatch):
    at = run_app(monkeypatch=monkeypatch)
    assert not at.exception
    assert "Upload a .step" in texts(at)


def test_customer_mode_has_no_admin_controls(monkeypatch):
    monkeypatch.delenv("OPENQUOTE_ADMIN_PASSWORD", raising=False)
    at = run_app(monkeypatch=monkeypatch)
    assert len(at.sidebar.number_input) == 0
    assert len(at.sidebar.text_input) == 0
    assert not at.sidebar.button


def test_good_stl_gets_a_quote(monkeypatch):
    at = run_app(FakeUpload(box_stl(), "box.stl"), monkeypatch=monkeypatch)
    assert not at.exception
    assert [m.label for m in at.metric] == ["Unit price", "Total", "Lead time"]
    assert at.metric[0].value.startswith("$")
    assert not at.warning


def test_good_step_gets_a_quote(monkeypatch):
    at = run_app(FakeUpload(step_bytes(plate_with_holes()), "p.step"), monkeypatch=monkeypatch)
    assert not at.exception and len(at.metric) == 3


def test_stl_shows_units_selector_step_does_not(monkeypatch):
    stl = run_app(FakeUpload(box_stl(), "box.stl"), monkeypatch=monkeypatch)
    step = run_app(FakeUpload(step_bytes(plate_with_holes()), "p.step"), monkeypatch=monkeypatch)
    assert "STL units" in [s.label for s in stl.selectbox]
    assert "STL units" not in [s.label for s in step.selectbox]


def test_inch_setting_changes_the_price(monkeypatch):
    at = run_app(FakeUpload(box_stl((2, 1, 0.5)), "i.stl"), monkeypatch=monkeypatch)
    mm_price = float(at.metric[0].value.strip("$").replace(",", ""))
    units = [s for s in at.selectbox if s.label == "STL units"][0]
    units.select("inch")
    with mock.patch("streamlit.file_uploader",
                    lambda label, *a, **k: FakeUpload(box_stl((2, 1, 0.5)), "i.stl") if label == "Part file" else None):
        at.run()
    inch_price = float(at.metric[0].value.strip("$").replace(",", ""))
    assert inch_price > mm_price


def test_oversize_part_shows_manual_quote_and_hides_headline_price(monkeypatch):
    at = run_app(FakeUpload(box_stl((900, 30, 10)), "big.stl"), monkeypatch=monkeypatch)
    assert any("manual quote" in w.value for w in at.warning)
    assert any("envelope" in str(m.value) for m in at.markdown)
    assert any("Rough reference estimate" in e.label for e in at.expander)


def test_garbage_file_gives_friendly_error_not_a_traceback(monkeypatch):
    at = run_app(FakeUpload(b"garbage" * 20, "x.stl"), monkeypatch=monkeypatch)
    assert not at.exception
    assert at.error and "Couldn't read this file" in at.error[0].value


def test_file_over_size_limit_rejected(monkeypatch):
    at = run_app(FakeUpload(box_stl(), "box.stl"), env={"OPENQUOTE_MAX_UPLOAD_MB": "0"}, monkeypatch=monkeypatch)
    assert any("larger than" in e.value for e in at.error)
    assert not at.metric


def test_breakdown_can_be_hidden_from_customers(monkeypatch, tmp_path):
    cfg = yaml.safe_load(open("openquote/default_config.yaml"))
    cfg["ui"]["show_breakdown"] = False
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    at = run_app(FakeUpload(box_stl(), "box.stl"), env={"OPENQUOTE_CONFIG": str(p)}, monkeypatch=monkeypatch)
    assert at.metric and not at.table
    assert not any("Where the price comes from" in s.value for s in at.subheader)


def test_server_config_is_used_and_contact_shown(monkeypatch, tmp_path):
    cfg = yaml.safe_load(open("openquote/default_config.yaml"))
    cfg["shop"]["currency"] = "EUR "
    cfg["shop"]["contact"] = "sales@example.com"
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    ok = run_app(FakeUpload(box_stl(), "box.stl"), env={"OPENQUOTE_CONFIG": str(p)}, monkeypatch=monkeypatch)
    assert ok.metric[0].value.startswith("EUR ")
    big = run_app(FakeUpload(box_stl((900, 30, 10)), "big.stl"), env={"OPENQUOTE_CONFIG": str(p)}, monkeypatch=monkeypatch)
    assert any("sales@example.com" in str(m.value) for m in big.markdown)


def test_broken_server_config_shows_all_problems_not_a_crash(monkeypatch, tmp_path):
    p = tmp_path / "bad.yaml"
    cfg = yaml.safe_load(open("openquote/default_config.yaml"))
    cfg["machining"]["mrr_cm3_per_min"] = 0
    cfg["lead_time"]["hours_per_day"] = 0
    p.write_text(yaml.safe_dump(cfg))
    at = run_app(env={"OPENQUOTE_CONFIG": str(p)}, monkeypatch=monkeypatch)
    assert not at.exception
    body = texts(at)
    assert "mrr_cm3_per_min" in body and "hours_per_day" in body


def test_missing_server_config_file_is_a_clear_error(monkeypatch):
    at = run_app(env={"OPENQUOTE_CONFIG": "/nonexistent/x.yaml"}, monkeypatch=monkeypatch)
    assert not at.exception and any("cost model file" in e.value for e in at.error)


# --- admin ------------------------------------------------------------------
def test_admin_panel_requires_password(monkeypatch):
    at = run_app(env={"OPENQUOTE_ADMIN_PASSWORD": "s3cret"}, monkeypatch=monkeypatch)
    assert len(at.sidebar.number_input) == 0           # locked
    at.sidebar.text_input[0].set_value("wrong").run()
    assert len(at.sidebar.number_input) == 0
    assert any("Wrong password" in e.value for e in at.sidebar.error)


def test_admin_unlocks_and_can_change_margin_without_precision_loss(monkeypatch):
    at = run_app(env={"OPENQUOTE_ADMIN_PASSWORD": "s3cret"}, monkeypatch=monkeypatch)
    at.sidebar.text_input[0].set_value("s3cret").run()
    labels = [n.label for n in at.sidebar.number_input]
    assert labels == ["Machine rate per hour", "Setup cost per order", "Margin %"]
    assert at.sidebar.number_input[2].value == 25.0
    at.sidebar.number_input[2].set_value(22.5).run()
    assert at.sidebar.number_input[2].value == 22.5


def test_admin_values_outside_old_widget_limits_dont_crash(monkeypatch, tmp_path):
    cfg = yaml.safe_load(open("openquote/default_config.yaml"))
    cfg["shop"]["machine_rate_per_hour"] = 1500.0
    cfg["shop"]["setup_cost"] = 8000.0
    cfg["shop"]["margin_pct"] = 150
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    at = run_app(env={"OPENQUOTE_ADMIN_PASSWORD": "pw", "OPENQUOTE_CONFIG": str(p)}, monkeypatch=monkeypatch)
    at.sidebar.text_input[0].set_value("pw").run()
    assert not at.exception
    assert at.sidebar.number_input[0].value == 1500.0
