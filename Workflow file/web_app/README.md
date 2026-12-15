# Groundwork

The website of the research project *A Hybrid Machine Learning and LLM-Based Framework for Property
Price Prediction and Locality Recommendation*. It presents the results of
`House_Price_OSEMN_Workflow_v2.ipynb` and runs the notebook's
pipeline live: plain-English home search, price estimates, and an assistant that answers questions
about the project.

It adds nothing to the research results. Every number shown as a result is read from the files the
notebook writes to `../osemn_outputs_v2/`; rerun the notebook and the site, the PDF and the workbook
all follow.

## Run it

From this folder:

```
pip install -r requirements.txt
python run.py
```

Then open <http://127.0.0.1:8600>. The first start reads the inventory from SQLite (about 15 seconds)
and keeps a Parquet copy in `data/cache/`; later starts take about 4 seconds.

**Stop the server (Ctrl+C) before re-running the notebook.** Like the prototype application, it keeps
`property.db` open, and Section 9.1 cannot rewrite an open file on Windows.

Run the notebook first if `../osemn_outputs_v2/prototype/` does not exist yet.

Prices on the site are based on 2021–2022 sold-status records (a proxy, not verified transaction prices)
and listings whose observation date is unknown; the site never presents them as current market prices.

## The language-model key

The key stays on the server. The browser only ever calls this app's own `/api/...` routes.

The app looks for `OPENAI_API_KEY` in this order:

1. the environment,
2. `web_app/.env` (copy `.env.example` and fill it in),
3. `../app_v2/.streamlit/secrets.toml`, the file the prototype application already uses.

A key that is added or rotated is picked up on the next request; no restart is needed.

Without a key the site still works: the results, the data explorer, the price estimate and the
form-based home search run as usual, explanations use the fixed template, and the plain-English
search and the assistant say which variable to set.

## What is where

| Path | Purpose |
|---|---|
| `run.py` | Starts the server. |
| `backend/config.py` | Paths, settings, and the key lookup. |
| `backend/pipeline.py` | Loads the artefacts once. Reuses `app_v2/services.py` and `app_v2/recsys_core.py` (the ranking module the notebook evaluates) unchanged for parse, intent profiles, filter, rank, the edge-case diagnosis, evidence and explain; adds the what-if price estimate and the in-memory inventory for the explorer. |
| `backend/data_access.py` | Reads the results manifest, tables and figures. |
| `backend/rag.py` | Builds the assistant's retrieval index (BM25) from the notebook, the manifest, the tables and the READMEs. |
| `backend/llm.py` | Streaming chat client and the per-visitor request limit. |
| `backend/exports.py` | CSV, Excel, PDF and ZIP downloads. |
| `backend/main.py` | The HTTP routes, validation, error handling and security headers. |
| `frontend/` | The site: plain HTML, CSS and ES modules, no build step. The only third-party script is MapLibre GL 4.7.1 (BSD-3), served from `frontend/vendor/maplibre/`. |
| `tools/notebook_parity.py` | Runs the notebook's own `hard_filter` and `pipeline` (cell 7.1) beside the web app for the three example requests and writes `tools/parity_results.csv`. |
| `frontend/js/lib/charts.js` | The chart components. |
| `frontend/js/views/` | One module per section, loaded when the section is first opened. |
| `tests/test_api.py` | Backend tests. |
| `data/` | The site's request log (`audit.db`) and caches. Safe to delete. |

## Sections

| Section | What it shows | Source |
|---|---|---|
| Overview | The project as one story, with a price map by ZIP code | manifest; map from the inventory |
| Insights | Data journey, exploration, parser, ranking, explanation, prototype, all figures and tables, method | manifest, tables, figures |
| Data | Search, filter, sort and export the 1.37 million for-sale listings | inventory database, computed on request |
| Model | Selected model, all 20 configurations, error analysis, feature evidence, robustness | manifest |
| Search (second in the menu; `#/studio` redirects here) | Find a home (the notebook's pipeline) with the first pick explained, a map of the top picks, the top 10 and why each ranks where it does; Estimate a price (the notebook's model) | computed on request |
| Assistant | Questions about the project, answered from retrieved passages with sources | computed on request |
| Reports | PDF summary, Excel workbook, tables, figures, manifest, request log | generated from the manifest |

How the price estimate works: locality and spatial features depend only on a home's state, city and
ZIP code, so they are copied from an inventory listing in the same place; the structural features
and the missing-value handling follow Section 4.1 of the notebook. A test rebuilds 1,500 inventory
rows this way and checks that they equal the notebook's stored model matrix and predictions exactly.

## Test it

```
python -m pytest tests -q
```

The tests send nothing to the internet: the language-model URL is pointed at a closed local port,
which also tests what the site does when the model cannot be reached.

## Settings

All optional; see `.env.example`. `GROUNDWORK_PORT` changes the port, `GROUNDWORK_LLM_REQUESTS` and
`GROUNDWORK_LLM_WINDOW_SECONDS` set the language-model request limit per visitor (30 per 10 minutes
by default).

## Examiner access code

The listings come from a Kaggle dataset released for educational use and scraped from realtor.com,
whose terms do not allow showing them on another site without permission. The hosted copy should
therefore be open to examiners only.

Set `GROUNDWORK_ACCESS_CODE` to turn this on. Every page and every `/api/...` call then asks for
the code: the browser shows its sign-in box, any user name is accepted, and the password is the code.
Without the variable, or with it empty, the site is open as before.

On Vercel: Project → Settings → Environment Variables, add `GROUNDWORK_ACCESS_CODE` for Production,
then redeploy so the new value is read. Give the code to examiners with the report, not in the
repository.

## Guards added on 2026-11-17

- Requests that arrive under a host name other than `127.0.0.1` or `localhost` are refused while the app is bound to this machine.
- A search radius above 500 km is limited to 500 km, and the answer says so. A single budget figure is read as a maximum.
- The request log (`/api/export/audit.csv`) is handed only to the computer that runs the server, and typed text cannot act as a spreadsheet formula.
- The assistant sends at most 12 messages and 16,000 characters of history with a question.
- Statements about how results were labelled (rule-based relevance, deterministic check, LLM judge, people) are read from the manifest, like every other result.

## Limits

- Built for one machine and a local audience. It binds to `127.0.0.1`; it has no login and has not
  been hardened or load-tested for the public internet.
- It holds the inventory and the model matrix in memory (roughly 600 MB).
- The assistant retrieves by keyword (BM25), not by meaning; an oddly worded question may miss the
  right passage. Its answers are model output and can be wrong; each lists the passages it was given.
- The sold-status estimate is a model output with a typical error of about 19%, not a market value.
- Everything the notebook lists as pending (human-written queries, human relevance and claim labels)
  is pending here too.

The typeface is Inter Tight, self-hosted under the SIL Open Font License (`frontend/fonts/`).

## The map on the Search page

MapLibre GL draws CARTO's Positron style in light mode and Dark Matter in dark mode, and switches with the theme
toggle. CARTO's raster tile service now answers without an API key only with a watermark, so the vector styles are
used; they need no key. The page's security policy allows `connect-src` to `basemaps.cartocdn.com` and
`tiles.basemaps.cartocdn.com` and a `blob:` worker for MapLibre. Markers sit at ZIP-code centroids, not street
addresses.

## Prices

Prices come from 2021–2022 sold-status records (a proxy, not verified transaction prices) and listings with unknown
observation dates. They do not reflect current market prices or current availability. The "App online" badge in the
menu describes this server, not live market data.
