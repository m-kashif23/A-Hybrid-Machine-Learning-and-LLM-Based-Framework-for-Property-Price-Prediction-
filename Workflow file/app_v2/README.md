# A Hybrid Machine Learning and LLM-Based Framework for Property Price Prediction and Locality Recommendation

Streamlit application for the research project (WQD7025, Universiti Malaya). It is the revised version
(`app_v2`) of the earlier prototype.

**Who does what.** A CatBoost price model estimates a sold-status price for each listing. A language model
(OpenAI GPT-4.1) only reads the request into structured fields and writes the explanation from an evidence
object; it never estimates a price. Ranking is done by fixed, documented rules.

> Prices are based on 2021–2022 sold-status records (a proxy, not verified transaction prices) and listings
> with unknown observation dates. They do not reflect current market prices or current availability.

## How a request is handled

1. The request is parsed into typed fields (strict JSON schema). Without an API key, use the sidebar form.
2. A request with no location, or with a minimum budget above the maximum, gets a clarification question.
3. The intent profile is chosen: investment, own stay, family (keyword rule on the request), or unspecified.
   A family profile adds "at least 3 bedrooms" only when no bedroom count was given.
4. Hard filter on location, distance (approximate ZIP-level), budget, bedrooms and bathrooms. A missing value
   never passes. Property type is parsed but not applied, because the data has no such field.
5. Components are min-max normalised and weighted by the profile; at most 2 listings per ZIP code in the top 10.
6. An empty result is explained: a conflict between requirements (with the change that would give results)
   or no suitable property (with the closest listings, marked as not meeting every requirement).
7. The first listing is explained from its evidence object only. Estimates in high-error segments are flagged
   as low-confidence.

The ranking rules, intent profiles, confidence flag, edge-case diagnosis, evidence object and template
explanation are in `recsys_core.py`, which `House_Price_OSEMN_Workflow_v2.ipynb` imports too.

## Files

| File | Purpose |
|---|---|
| `app.py` | The page. No business logic. |
| `services.py` | Parsing, database filter, scoring, evidence, explanation, audit log. |
| `recsys_core.py` | Shared ranking core (same module as the notebook). |
| `test_app.py` | Tests (no API key needed). |
| `requirements.txt` | Python packages. |
| `secrets.toml.example` | Where to put the API key. |

## Run it

1. Run `../House_Price_OSEMN_Workflow_v2.ipynb` from top to bottom once. Section 9.1 writes the artefacts the
   app reads to `../osemn_outputs_v2/prototype/` (inventory database, price model, model matrix, rules).
2. From this folder:

```
pip install -r requirements.txt
streamlit run app.py
```

3. Optional, for plain-English requests: copy `secrets.toml.example` to `.streamlit/secrets.toml` and paste an
   OpenAI key, or set the `OPENAI_API_KEY` environment variable. Never share or commit the key. Without a key
   the sidebar form works and explanations use the template.

Stop the app before re-running the notebook: it keeps `property.db` open, and Windows will not let the
notebook rewrite it.

## Test it

```
python -m pytest test_app.py -p no:cacheprovider
```

## Data and privacy

Each request and answer is written to `audit.db` in this folder for research evaluation (query text, parsed
fields, ranked listings, explanation, timings). Do not enter names or contact details. The text of each request
and the evidence object are sent to the OpenAI API; no personal identifiers are needed or requested.
