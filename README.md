# OpenQuote

Open-source instant quoting for CNC machine shops. A customer uploads a STEP or STL
file, picks a material, finish and quantity, and gets a price and lead time. The cost
model is a YAML file your shop owns, so you can see and change every number.

Files are analyzed on your own server and held in memory only. OpenQuote sends nothing
to any third party (Streamlit's anonymous usage telemetry is switched off in
`.streamlit/config.toml`).

## Run it

```bash
pip install -r requirements.txt
streamlit run app.py
```

Or with Docker:

```bash
docker build -t openquote . && docker run -p 8501:8501 openquote
```

Developed and tested on Python 3.12 (CI also runs 3.11).

## Put your numbers in

The bundled rates are **placeholders**. Copy `openquote/default_config.yaml`, edit it,
and point the app at it:

```bash
OPENQUOTE_CONFIG=/path/to/my_shop.yaml streamlit run app.py
```

The file is validated on load. A bad value (zero removal rate, discount over 100%, a
missing section) shows a list of every problem instead of crashing or quoting nonsense.

**Before quoting real customers, calibrate it.** The default numbers are starting points,
not shop data. Put 5-10 jobs you have already priced in a CSV (`file,material,qty,price`,
plus the part files next to it) and run:

```bash
python -m openquote.calibrate quotes.csv --write my_config.yaml
```

It reports how far the model is from your prices and fits one setting,
`machining.time_scale`, that brings it in line. If your jobs need very different scales,
it tells you: one number can't fix a model that mis-prices a part type. Then check the
rest by hand. The numbers that matter most are `machine_rate_per_hour`, `setup_cost`,
`programmer_rate_per_hour`, `mrr_cm3_per_min`, and each material's `price_per_kg` and
`machinability` (cutting speed relative to 6061).

## Running it for customers

By default the app shows customers **only the quote form**. They cannot see or change
your rates, margin or config.

- To try changes, set `OPENQUOTE_ADMIN_PASSWORD`. A password-protected sidebar appears
  where you can load a config, adjust rate/setup/margin and download the result. Admin
  edits affect only your own browser session; replace the file on the server to publish.
- To hide the cost breakdown (including your margin) from customers, set
  `ui.show_breakdown: false` in the config.
- Set `shop.contact` to show an email next to "needs a manual quote".

OpenQuote has no user accounts, rate limiting or HTTPS of its own. For a public site,
put it behind a reverse proxy (Caddy, nginx, Cloudflare) that provides HTTPS and request
rate limiting, and use a long admin password. See `SECURITY.md`.

| Environment variable | Default | Purpose |
|---|---|---|
| `OPENQUOTE_CONFIG` | bundled config | Path to your cost model YAML |
| `OPENQUOTE_ADMIN_PASSWORD` | unset (no admin panel) | Enables the admin sidebar |
| `OPENQUOTE_MAX_UPLOAD_MB` | 50 | Largest accepted part file |
| `OPENQUOTE_ANALYZE_TIMEOUT` | 60 | Seconds before a file is given up on |
| `OPENQUOTE_MAX_PARALLEL` | 2 | Files analyzed at once (each uses a child process) |
| `OPENQUOTE_MAX_MEM_MB` | 3072 | Memory cap per analysis (Linux) |

Files are parsed in a separate process with a timeout and memory cap, so a malformed or
hostile file produces an error message instead of taking the site down.

## How the price is built

`material + machining + setup + programming + finish`, then margin and rush.

- **Material:** a stock block around the part (oriented to the part, so a part that is
  merely rotated in the file is not priced as a bigger block), at your price per kg, plus
  a waste allowance. The thinnest side comes from the next standard plate thickness, and
  there is a minimum material charge per order.
- **Machining:** time to remove the rest of the block, finish surfaces, drill holes and
  handle the part, scaled by how hard the material is to cut, at your hourly rate. Flat
  faces are timed with a fast face-mill rate and curved surfaces with a slower finishing
  rate, so a big flat plate isn't priced like 3D contouring.
- **Programming:** CAM time that grows with the number of faces, billed once per order.
- **Setup:** a one-time charge per order, split across the quantity, plus a charge and
  extra handling time for each additional setup (see below).
- **Quantity discount:** applies to machining only. Setup is already shared across the
  order, so discounting it too would count the saving twice.

**Setups** are estimated for a 3-axis vise: features (pocket floors, steps) on both the
top and underside of the part need a flip, and holes along other axes need another
setup each. A plain flat face on either side is assumed to be stock. Side holes are only
visible in STEP files.

Parts that look risky get **"needs a manual quote"** and the headline price is hidden
(a reference estimate stays available in an expander): oversize, very thin, too many
holes, multiple bodies, no measurable volume, non-watertight STL, quantity or lead time
above your limits (`review_rules` in the config).

## Known limits

- **3-axis milling heuristics only.** No turning, sheet metal, or 5-axis.
- **STL has no units.** The customer picks mm/cm/m/inch; the default is mm. A wrong
  choice gives a wrong price, so the app warns when a part's size looks implausible.
- **STL holes are estimated** from mesh topology: through-holes only. Blind holes,
  pockets and threads are invisible in STL. STEP is more accurate and the better choice.
- **STEP hole detection is a heuristic.** Pockets, slots, threads and tolerances aren't
  read. Coaxial cylinders (counterbores, split half-cylinders) count as one hole.
- **Setup count is an estimate** from face geometry; it can't see tolerances, tight
  features that need special fixtures, or side holes in STL files.
- **Hole cost ignores diameter and depth.** Every hole costs `min_per_hole`.
- **No tolerance, deep-pocket or thin-wall surcharges yet.** These are real price drivers
  and need feature recognition. Until then, quote tight-tolerance parts by hand.
- **Material prices are placeholders.** Set your own supplier prices.
- **One part per file.** Assemblies are sent to manual review.
- **Stock is a bounding-box block.** Round parts are priced from a block, not bar stock.
- Quantity is capped at 100,000 in the UI and auto-quoting stops at `max_quantity`.

## Roadmap

Pocket and thin-wall detection, DFM warnings, PDF quotes, embeddable widget, sheet metal,
turning, bar-stock pricing.

## Contributing

Issues and PRs welcome. Run `pip install -r requirements-dev.txt && pytest` before
submitting. See `CONTRIBUTING.md`.

## License

MIT
