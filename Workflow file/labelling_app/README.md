# Labelling app

A small Streamlit app for the parts of the research that need judgements from people. It reads the
blinded sheets that the notebook writes to `../osemn_outputs/labelling/` and saves every label at
once to `DataSet/human_labels/`, in the format the notebook reads. Run the notebook again afterwards
and Sections 6.5, 6.6, 7.5 and 8.4 report the results from the labels.

## Run it

From this folder:

```
streamlit run streamlit_app.py --server.port 8502
```

Then open http://localhost:8502. No API key is needed.

## Tasks

| Page | Who | Saved to |
|---|---|---|
| Listing relevance | the researcher (or other judges) | `refined_relevance_labels.csv` |
| Claims: author | the researcher | `claim_labels.csv` (`author_label`) |
| Claims: second rater | a different person, without seeing the author's labels | `claim_labels.csv` (`second_rater_label`) |
| Explanation ratings (clarity, usefulness, factual grounding against the evidence shown, uncertainty) | the researcher (or other readers) | `explanation_ratings.csv` |
| Check free-form labels | the researcher | `DataSet/freeform_queries_assistant_drafted.csv` (a copy of the original is kept in `human_labels/`) |
| Write your own queries | anyone | `human_queries.csv` |

The app never shows which ranking method or explanation variant produced an item, and it never
fills in a label by itself.

Listing relevance uses the more specific R01–R06 criteria within the existing candidate lists.
It uses the study's location database in `../osemn_outputs/prototype/property.db` for distance
checks. The notebook's original study uses the separately saved `relevance_labels.csv`.

## Keep the sheets fixed while labelling

Labels are matched to the sheets by their IDs. The notebook writes the same sheets on every run as
long as its settings (`N_LABEL_REQUESTS`, `N_LABEL_EXAMPLES`, the random seed) and its cached
language-model responses are unchanged. Do not change those settings once labelling has started.

## Test it

```
python -m pytest test_app.py
```

The tests work on copies in a temporary folder and do not touch any real label file.
