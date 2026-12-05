# Contributing

1. Fork, create a branch, make your change.
2. Add or update tests in `tests/`, then run `pip install -r requirements-dev.txt && pytest`.
   Every bug fix needs a regression test that fails without the fix.
3. Keep geometry code (`geometry.py`) and pricing code (`pricing.py`) separate.
   Pricing must never import a CAD kernel.
4. Pricing assumptions belong in `default_config.yaml`, not hardcoded in Python.
5. Open a PR describing what you changed and why.

Good first issues: pocket detection, DFM warnings, new materials and finishes, PDF export.

UI tests use Streamlit's `AppTest` (see `tests/test_app.py`).
Geometry tests build real STEP/STL files with CadQuery (see `tests/helpers.py`).
