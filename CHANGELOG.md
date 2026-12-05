# Changelog

## 0.3.0

Pricing model rework, driven by benchmarking the 0.2 model on representative parts.

- **Flat plates were priced like 3D contouring.** Finishing time charged every cm2 of
  surface at one rate, so a 300x200x6 mm aluminum plate came out at 129 machine-minutes
  (about $318). Flat and curved surfaces now have separate rates (`planar_min_per_cm2`,
  `finishing_min_per_cm2`); the same plate is about 25 minutes (about $147).
- **Thin parts got double stock.** The cleanup margin was added to every side, so a 6 mm
  plate was priced from 12 mm stock. The thinnest side now uses the next standard plate
  thickness (`shop.stock_thicknesses_mm`), with ~1% tolerance for STL measurement noise.
- **Programming is now a separate, complexity-based cost** (`programming_base_min`,
  `programming_min_per_face`, `shop.programmer_rate_per_hour`), billed once per order.
- **Material:** waste allowance (`material_waste_pct`) and a per-order minimum
  (`min_material_charge`).
- **New: `python -m openquote.calibrate`.** Fits `machining.time_scale` to a shop's own
  past quotes and reports the error before and after. Reports when one scale can't fit.
- Geometry now reports `planar_area_mm2` (STEP and STL). Older configs and callers
  without the new keys still work and get defaults.
- Tests: 151 -> 171.

## 0.2.0

Fixes found by adversarial testing before public release.

**Pricing model**
- Rotated parts were priced as a bigger block: the same bracket rotated in the file cost
  22% more at qty 1 and 86% more at qty 100. Stock is now sized to the part's own axes
  (exact for STEP; checked against rotated round and rectangular parts).
- The quantity discount was applied to setup as well as machining, counting the saving
  twice. It now applies to machining only.
- Setups are estimated (flip for top+underside features, extra setups for side holes in
  STEP). New config keys `shop.extra_setup_cost` and `machining.extra_setup_handling_min`;
  older configs without them get defaults (25.0 and 5.0).
- Material machinability values now follow typical cutting-speed ratios against 6061
  (7075 0.8, 1018 steel 0.4, 304 stainless 0.25, brass 1.0, Delrin 1.2). Previously
  stainless machined only 2.5x slower than aluminum. Prices for hard materials rise.
- The "unable to analyze orientation" case is reported to the user, not hidden.

**Pricing correctness**
- STL triangle count was priced as CAD faces, so the same part cost $114 or $358 (or
  $7,000+ for a fine sphere) depending on mesh resolution. Now counts smooth surfaces.
- STL units are now selectable (mm/cm/m/inch). Previously always assumed mm.
- STL through-holes are now estimated (previously always 0).
- Counterbores and split half-cylinders count as one hole, not several.
- STEP files with several bodies no longer silently drop all but the first.
- Small gaps in STL meshes are repaired instead of falling back to a convex-hull volume.
- Total now equals unit price x quantity exactly.
- Invalid quantity, material or finish raises an error instead of being silently coerced.

**Safety and review rules**
- New manual-review triggers: multiple bodies, no volume, quantity above `max_quantity`,
  lead time above `max_lead_days`. Flagged parts hide the headline price.

**Public deployment**
- Customers no longer see the shop's rates, margin or config upload. Admin panel is opt-in
  behind `OPENQUOTE_ADMIN_PASSWORD`; config comes from `OPENQUOTE_CONFIG`.
- CAD parsing runs in an isolated child process with timeout, memory cap and concurrency limit.
- Upload size limit; stack traces hidden from visitors.
- Streamlit telemetry disabled (the README's privacy claim was false by default).

**Config**
- Full validation with a complete problem list. Previously bad values caused crashes
  (ZeroDivisionError, KeyError), negative prices or NaN.
- Admin widgets no longer crash on rates/setup/margin outside hardcoded ranges, and
  no longer round a 22.5% margin to 22%.

**Performance and tooling**
- Geometry is parsed once per file, not on every widget change.
- Bare `pytest` works (CI previously failed with an import error).
- Docker image runs as non-root with a health check; CI builds it and checks it starts.
- Dependencies given upper bounds; scipy/networkx declared (needed by trimesh).
- Test suite grew from 5 to 151 tests.

## 0.1.0

Initial release.
