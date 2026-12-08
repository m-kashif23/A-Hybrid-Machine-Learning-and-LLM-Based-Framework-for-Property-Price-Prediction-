import json

import pandas as pd
import streamlit as st

import labels_io as io

# The four-part rubric of the report (Section 3.9). The column names are the ones notebook Section 8.4 reads.
RUBRIC = {
    "clarity_1_to_5": ("Clarity", "Is it easy to read and understand?"),
    "usefulness_1_to_5": ("Usefulness", "Does it help you decide whether to look at this home?"),
    "grounding_1_to_5": ("Factual grounding", "Does every fact in it match the evidence shown below?"),
    "uncertainty_1_to_5": ("Uncertainty", "Is the price estimate presented as an estimate with its typical error, "
                                          "and kept apart from recorded facts?"),
}
FILE, COLUMNS, KEYS = "explanation_ratings.csv", ["blind_id", *RUBRIC], ["blind_id"]
SCALE = [1, 2, 3, 4, 5]

sheet = io.read_sheet("explanations_to_rate.csv")
if sheet is None:
    st.warning("The notebook has not written the rating sheet yet. Run the notebook first.", icon=":material/info:")
    st.stop()
sheet["blind_id"] = sheet["blind_id"].astype(str)
ids = sheet["blind_id"].tolist()

st.caption("Read the request, the explanation and the evidence it was written from, then rate the explanation "
           "on each of the four criteria. 1 = very poor, 5 = very good. "
           + " ".join(f"{label}: {question}" for label, question in RUBRIC.values())
           + " The way each explanation was produced is hidden.")

labels = io.read_labels(FILE, COLUMNS, KEYS).astype({"blind_id": str}).set_index("blind_id")


def rated(blind_id):
    return blind_id in labels.index and all(pd.notna(labels.loc[blind_id, column]) for column in RUBRIC)


def go_to_next_unrated():
    current = ids.index(st.session_state["rating_choice"])
    for blind_id in ids[current + 1:] + ids[:current]:
        if not rated(blind_id):
            st.session_state["rating_choice"] = blind_id
            return


if "rating_choice" not in st.session_state:
    st.session_state["rating_choice"] = next((b for b in ids if not rated(b)), ids[0])
else:  # store it again: its label changes once rated, and the browser's old label would send the box back to the first
    st.session_state["rating_choice"] = st.session_state["rating_choice"]
finished = sum(rated(b) for b in ids)
st.progress(finished / len(ids), text=f"{finished} of {len(ids)} explanations rated on all four criteria")

choice = st.selectbox("Explanation", ids, key="rating_choice",
                      format_func=lambda b: f"{b}  ({'rated' if rated(b) else 'not rated'})")
row = sheet.set_index("blind_id").loc[choice]
st.info(row["request"], title="The request", icon=":material/person_search:")
with st.container(border=True):
    st.markdown(row["explanation"])
if "evidence" in sheet.columns and pd.notna(row.get("evidence")):
    with st.expander("Evidence the explanation was written from (judge grounding against this)"):
        st.json(json.loads(row["evidence"]))
else:
    st.caption("This sheet was written before the evidence column existed. Re-run the notebook to rate grounding.")


def stored(column):
    value = labels.loc[choice, column] if choice in labels.index else None
    return int(float(value)) if value is not None and pd.notna(value) else None


chosen = {}
with st.container(horizontal=True, vertical_alignment="bottom"):
    for column, (label, question) in RUBRIC.items():
        name = column.removesuffix("_1_to_5")
        chosen[column] = st.segmented_control(label, SCALE, key=f"{name}_{choice}", default=stored(column),
                                              help=question)
st.button("Next unrated", icon=":material/arrow_forward:", on_click=go_to_next_unrated)

update = pd.DataFrame([{"blind_id": choice, **chosen}])
update[list(RUBRIC)] = update[list(RUBRIC)].astype("Int64")
if io.merge_labels(FILE, COLUMNS, KEYS, update):
    st.toast("Saved", icon=":material/save:")
