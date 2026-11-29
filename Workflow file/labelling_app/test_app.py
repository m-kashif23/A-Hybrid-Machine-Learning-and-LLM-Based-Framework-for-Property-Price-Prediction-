"""Tests for the labelling app. Run with:  python -m pytest test_app.py

They work on copies of the sheets in a temporary folder, so no real label file is touched."""
import shutil
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import labels_io as io

HERE = Path(__file__).parent
REAL_SHEETS = HERE.parent / "osemn_outputs" / "labelling"
REAL_FREEFORM = HERE.parent.parent / "DataSet" / "freeform_queries_assistant_drafted.csv"
pytestmark = pytest.mark.skipif(not (REAL_SHEETS / "claims_to_label.csv").is_file() or not REAL_FREEFORM.is_file(),
                                reason="the notebook has not written the labelling sheets yet")


@pytest.fixture(autouse=True)
def scratch(monkeypatch, tmp_path):
    sheets, labels = tmp_path / "labelling", tmp_path / "human_labels"
    shutil.copytree(REAL_SHEETS, sheets)
    claims = pd.read_csv(sheets / "claims_to_label.csv")
    if "second_rater_sample" not in claims.columns:              # sheets written before the sample existed
        claims["second_rater_sample"] = (claims.index % 5 == 0).astype(int)
        claims.to_csv(sheets / "claims_to_label.csv", index=False)
    labels.mkdir()
    shutil.copy(REAL_FREEFORM, tmp_path / "freeform.csv")
    monkeypatch.setenv("HP_LABELLING_DIR", str(sheets))
    monkeypatch.setenv("HP_HUMAN_LABEL_DIR", str(labels))
    monkeypatch.setenv("HP_FREEFORM_QUERIES", str(tmp_path / "freeform.csv"))
    return tmp_path


def submit_button(at):
    """The form's submit button (AppTest lists form submit buttons with the other buttons)."""
    return next(b for b in at.button if b.proto.is_form_submitter)


def run_page(name):
    at = AppTest.from_file(str(HERE / "streamlit_app.py"), default_timeout=60)
    at.switch_page(f"app_pages/{name}.py")
    return at.run()


@pytest.mark.parametrize("name", ["overview", "relevance", "claims_author", "claims_second", "ratings",
                                  "freeform_check", "own_queries"])
def test_every_page_loads(name):
    at = run_page(name)
    assert not at.exception, at.exception


def test_merge_keeps_other_columns_and_rows():
    columns, keys = ["claim_id", "author_label", "second_rater_label"], ["claim_id"]
    io.merge_labels("claim_labels.csv", columns, keys,
                    pd.DataFrame({"claim_id": ["C0001", "C0002"], "author_label": ["supported", "unsupported"]}))
    io.merge_labels("claim_labels.csv", columns, keys,
                    pd.DataFrame({"claim_id": ["C0001"], "second_rater_label": ["supported"]}))
    saved = io.read_labels("claim_labels.csv", columns, keys).set_index("claim_id")
    assert saved.loc["C0001", "author_label"] == "supported"
    assert saved.loc["C0001", "second_rater_label"] == "supported"
    assert saved.loc["C0002", "author_label"] == "unsupported"
    # unchanged input does not rewrite the file
    assert not io.merge_labels("claim_labels.csv", columns, keys,
                               pd.DataFrame({"claim_id": ["C0002"], "author_label": ["unsupported"]}))
    # clearing a label removes a row that has no label left
    io.merge_labels("claim_labels.csv", columns, keys, pd.DataFrame({"claim_id": ["C0002"], "author_label": [None]}))
    assert "C0002" not in set(io.read_labels("claim_labels.csv", columns, keys)["claim_id"])


RUBRIC = {"clarity": 4, "usefulness": 2, "grounding": 5, "uncertainty": 3}


def test_all_four_ratings_are_saved():
    at = run_page("ratings")
    first = at.selectbox(key="rating_choice").value
    for name, value in RUBRIC.items():
        at.button_group(key=f"{name}_{first}").set_value(value).run()
    assert not at.exception
    columns = [f"{name}_1_to_5" for name in RUBRIC]
    saved = io.read_labels("explanation_ratings.csv", ["blind_id", *columns], ["blind_id"]).set_index("blind_id")
    assert {name: int(float(saved.loc[first, f"{name}_1_to_5"])) for name in RUBRIC} == RUBRIC
    # the overview counts an explanation as done only when all four ratings are given
    overview = run_page("overview")
    progress = overview.dataframe[0].value.set_index("Task")
    assert int(progress.loc["Explanation ratings (1 to 5)", "Done"]) == 1


def test_partial_ratings_do_not_count_as_done():
    at = run_page("ratings")
    first = at.selectbox(key="rating_choice").value
    at.button_group(key=f"clarity_{first}").set_value(4).run()
    progress = run_page("overview").dataframe[0].value.set_index("Task")
    assert int(progress.loc["Explanation ratings (1 to 5)", "Done"]) == 0


def test_freeform_check_marks_the_query(scratch):
    at = run_page("freeform_check")
    query_id = at.selectbox(key="freeform_choice").value
    submit_button(at).click().run()
    assert not at.exception
    frame = pd.read_csv(scratch / "freeform.csv", dtype=str)
    assert io.is_true(frame.loc[frame["query_id"].eq(query_id), "gold_checked_by_researcher"].iloc[0])
    assert (scratch / "human_labels" / "freeform_queries_original_backup.csv").is_file()


def test_own_query_is_added(scratch):
    at = run_page("own_queries")
    at.text_area[0].set_value("Three bedroom house in Denver, Colorado under $600,000 to live in")
    at.text_input[1].set_value("Denver")
    at.text_input[2].set_value("Colorado")
    at.number_input[1].set_value(600000.0)
    at.number_input[3].set_value(3.0)
    submit_button(at).click().run()
    assert not at.exception
    saved = pd.read_csv(scratch / "human_labels" / "human_queries.csv", dtype=str)
    assert saved["query_id"].tolist() == ["H001"]
    assert saved.loc[0, "gold_city"] == "Denver" and saved.loc[0, "gold_budget_max"] == "600000"
    assert list(saved.columns) == io.QUERY_COLUMNS
