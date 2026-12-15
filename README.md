# A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation

Research project for WQD7025, Universiti Malaya, by Mohammad Kashif Mohiuddin.

A user describes the home they want in plain language, for example *"a three-bedroom house under $450,000
within 15 km of downtown Houston, TX, to live in"*. The framework then:

1. **Reads the request.** A language model (OpenAI GPT-4.1) turns the text into structured fields: place,
   budget, rooms, distance and intent (own stay, family or investment). A strict schema checks the result.
2. **Prices every listing.** A CatBoost model estimates a sold-status price for each listing, with a typical
   error and a confidence flag for segments where the model is weak.
3. **Filters and ranks.** Listings that break a stated requirement are removed. The rest are ranked by fixed,
   documented rules whose weights depend on the intent.
4. **Explains the first pick.** The language model writes the explanation from an evidence object, and may use
   only the facts in it. It never estimates a price.

Ambiguous requests, conflicting requirements and requests no listing can meet get a specific answer (a
question, a suggested change, or the closest listings marked as not meeting every requirement) instead of an
empty list.

On ZIP codes the model never saw, the selected CatBoost model has a test MAE of $119,958, RMSE of $311,466 and
R² of 0.734. Every number in the project comes from
[`results_manifest.json`](Workflow%20file/osemn_outputs_v2/results_manifest.json), which the notebook writes.

**Data notice:** prices come from 2021–2022 sold-status records and from listings whose observation dates are
unknown. They are not current market prices or availability.

![Groundwork dashboards](Workflow%20file/figures/final_report/Figure_4_7.png)
![Groundwork search](Workflow%20file/figures/final_report/Figure_4_8.png)

## Repository layout

| Path | What it is |
|---|---|
| `Workflow file/House_Price_OSEMN_Workflow_v2.ipynb` | The full study (OSEMN: obtain, scrub, explore, model, interpret). It is the only source of results. |
| `Workflow file/osemn_outputs_v2/` | What the notebook writes: `results_manifest.json`, `tables/`, `figures/` and prototype settings. |
| `Workflow file/app_v2/` | Prototype application. `recsys_core.py` holds the ranking code, which the notebook imports too. |
| `Workflow file/web_app/` | **Groundwork**, the web application (FastAPI + a no-build JavaScript front end). It reuses `app_v2`'s pipeline unchanged, so its top ten matches the notebook's. |
| `Workflow file/labelling_app/` | Labelling application for the human labels: free-form query checks, relevance labels, claim labels, explanation ratings. |
| `Workflow file/figures/final_report/` | Figures used in the report. |
| `DataSet/` | Small inputs: the US Census 2023 ZCTA gazetteer and the 96 free-form test queries. |
| `DataSet/human_labels/` | The human evidence the notebook reads (see below). |
| `Workflow file/osemn_outputs_v2/labelling/` | The rating sheets as the rater saw them, their answer keys, the rubric, and the evidence object behind each rated explanation. |

## Human evidence

Every human judgement in the study was made by the researcher (rater code R1). The notebook reads these files
and scores them on every run.

| File | What it holds |
|---|---|
| `DataSet/freeform_queries_assistant_drafted.csv` | The 96 AI-drafted free-form queries with their gold labels; `gold_checked_by_researcher` is True for every query the researcher checked (all 96). |
| `DataSet/human_labels/human_queries.csv` | The 30 requests the researcher wrote, with the researcher's gold labels. A limit the query schema cannot hold (for example a maximum number of bedrooms) is left empty. |
| `DataSet/human_labels/relevance_human_sample.csv` | The researcher's relevance grades (0 to 3) and notes for 100 recommended listings (RO3). |
| `DataSet/human_labels/explanation_ratings_author.csv` | First round of rubric ratings of the 50 grounded explanations (RO4), made on `labelling/explanation_rating_sheet.csv`, which showed a summary of the listing facts. |
| `DataSet/human_labels/explanation_ratings_author_round2.csv` | Second round by the same person, made on `labelling/explanation_rating_sheet_round2.csv`, which showed the full evidence object (with the SHAP contributions) in a new order with new codes (S01 to S50; `item_code` keeps them). It is a repeat rating, not a second rater. |
| `Workflow file/osemn_outputs_v2/labelling/*_key.csv` | Answer keys: which recommendation each rated item came from, and the rule's relevance grade for each listing. |
| `Workflow file/osemn_outputs_v2/labelling/explanation_evidence.json` | The evidence object each grounded explanation was written from, by item ID. |

## Not in this repository

- **The listings dataset.** Download the *USA Real Estate Dataset* (Sakib, Kaggle) and save it as
  `DataSet/realtor-data.zip.csv`. You can also point the `HP_DATA_LOCATION` environment variable at it.
- **Generated files the apps need**, such as `property.db`, `inventory_matrix.npz` and `price_model.joblib`.
  They are built from the dataset, so run the notebook once to create them.
- **API keys.** Nothing in this repository contains a key. See below for where to put yours.

## Running it

Python 3.14.3 was used. `requirements.txt` pins the exact library versions that produced the reported results:

```bash
pip install -r requirements.txt
```

`requirements-notebook.txt` and the per-app `requirements.txt` files accept newer versions.

**Language-model key.** Set `OPENAI_API_KEY` in your environment. For the apps you can instead copy
`Workflow file/app_v2/secrets.toml.example` to `app_v2/.streamlit/secrets.toml`, or
`Workflow file/web_app/.env.example` to `web_app/.env`. Both files are ignored by git.

**Notebook.** Run `Workflow file/House_Price_OSEMN_Workflow_v2.ipynb` top to bottom. A full run on the
complete dataset takes about 70–100 minutes. Stop both apps first: they keep `property.db` open, and
Windows will not let the notebook rewrite it.

**Prototype application**

```bash
cd "Workflow file/app_v2"
pip install -r requirements.txt
streamlit run app.py
```

**Groundwork web application** (http://127.0.0.1:8600)

```bash
cd "Workflow file/web_app"
pip install -r requirements.txt
python run.py
python -m pytest tests -q -p no:cacheprovider    # tests
python tools/notebook_parity.py                  # compares the web app's top ten with the notebook's ranking functions
```

**Deploying Groundwork to Vercel.** Every push to `main` deploys the site automatically
(`.github/workflows/deploy-groundwork.yml`). The three generated data files the app needs (listings database,
inventory matrix, price model) are not in this repository; they are kept in a private Vercel Blob store, and
`Workflow file/web_app/tools/vercel_data.json` records their checksums and the notebook outputs they belong to.
The workflow downloads and verifies them, assembles the bundle and deploys it. It refuses to deploy if the
committed notebook outputs no longer match the uploaded data, so after a notebook run upload the new data first:

```bash
cd "Workflow file/web_app"
python tools/vercel_data.py upload          # needs BLOB_READ_WRITE_TOKEN; then commit vercel_data.json with the outputs
python tools/vercel_data.py check           # do the local data and notebook outputs match vercel_data.json?
```

The root `vercel.json` turns off Vercel's own builds of this repository, which would lack the data. The workflow needs two repository secrets: `VERCEL_TOKEN` (a Vercel access token) and `BLOB_READ_WRITE_TOKEN`
(the Blob store's token). A manual deploy from local files still works and does not use git:

```bash
cd "Workflow file/web_app"
python tools/build_vercel_bundle.py         # assembles ~/groundwork-vercel: app, results and generated data, no keys
cd ~/groundwork-vercel
npx vercel@latest deploy --prod
```

The function is larger than Vercel's standard 500 MB Python limit, so the Vercel project needs the environment
variable `VERCEL_SUPPORT_LARGE_FUNCTIONS=1`. Set `OPENAI_API_KEY` there too, for live search. On Vercel the app
writes only to `/tmp`, loads the data inside the first request after a cold start, and never serves the
request log.

**Labelling application**

```bash
cd "Workflow file/labelling_app"
pip install -r requirements.txt
streamlit run streamlit_app.py
```
