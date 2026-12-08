"""Tests for the labelling app. Run with:  python -m pytest test_app.py

They work on copies of the sheets in a temporary folder, so no real label file is touched."""
import shutil
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import Selectbox

import labels_io as io
import workbooks as wb

HERE = Path(__file__).parent
REAL_SHEETS = HERE.parent / "osemn_outputs" / "labelling"
REAL_FREEFORM = HERE.parent.parent / "DataSet" / "freeform_queries_assistant_drafted.csv"
REAL_FINISH = HERE.parent.parent / "Finish the Project"
V2_CRITERIA = {"clarity_1_5": 4, "usefulness_1_5": 3, "faithfulness_1_5": 5, "hallucination_1_5": 2}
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
    finish = tmp_path / "finish"
    finish.mkdir()
    for book in (wb.RO3_BOOK, wb.RO4_R1_BOOK, wb.RO4_ROUND2_BOOK):
        if (REAL_FINISH / book).is_file():
            shutil.copy(REAL_FINISH / book, finish / book)
    monkeypatch.setenv("HP_LABELLING_DIR", str(sheets))
    monkeypatch.setenv("HP_HUMAN_LABEL_DIR", str(labels))
    monkeypatch.setenv("HP_FREEFORM_QUERIES", str(tmp_path / "freeform.csv"))
    monkeypatch.setenv("HP_FINISH_DIR", str(finish))
    # the copies start blank, whatever has been rated in the real workbooks so far
    for book, key, columns in [(wb.RO3_BOOK, "item_code", ["human_relevance_0_3", "notes"]),
                               (wb.RO4_R1_BOOK, "item_id", [*V2_CRITERIA, "comments"]),
                               (wb.RO4_ROUND2_BOOK, "item_code", [*V2_CRITERIA, "comments"])]:
        if (finish / book).is_file():
            keys = pd.read_excel(finish / book, sheet_name="Ratings")[key]
            wb.write_ratings(book, key, {k: dict.fromkeys(columns) for k in keys})
    return tmp_path


def submit_button(at):
    """The form's submit button (AppTest lists form submit buttons with the other buttons)."""
    return next(b for b in at.button if b.proto.is_form_submitter)


def run_page(name):
    at = AppTest.from_file(str(HERE / "streamlit_app.py"), default_timeout=60)
    at.switch_page(f"app_pages/{name}.py")
    return at.run()


@pytest.mark.parametrize("name", ["overview", "relevance", "claims_author", "claims_second", "ratings",
                                  "freeform_check", "own_queries", "v2_relevance", "v2_explanations",
                                  "v2_explanations_round2"])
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


@pytest.mark.skipif(not (REAL_FINISH / wb.RO4_R1_BOOK).is_file(), reason="no RO4 workbook")
def test_v2_explanation_scores_go_into_the_workbook(scratch):
    at = run_page("v2_explanations")
    item = at.selectbox(key="v2_explanation").value
    for column, value in V2_CRITERIA.items():
        at.button_group(key=f"v2_{column}_{item}").set_value(value).run()
    at.text_input(key=f"v2_comment_{item}").set_value("lot size not recorded").run()
    assert not at.exception
    book = pd.read_excel(scratch / "finish" / wb.RO4_R1_BOOK, sheet_name="Ratings").set_index("item_id")
    assert {c: int(book.loc[item, c]) for c in V2_CRITERIA} == V2_CRITERIA
    assert book.loc[item, "comments"] == "lot size not recorded" and book.loc[item, "rater_id"] == "R1"
    # the drop-down lists and the progress formula survive the save
    workbook = openpyxl.load_workbook(scratch / "finish" / wb.RO4_R1_BOOK)
    assert [str(v.sqref) for v in workbook["Ratings"].data_validations.dataValidation] == ["E2:H51"]
    assert any(str(c.value).startswith("=COUNT(") for r in workbook["How to rate"].iter_rows() for c in r)
    # the page counts it as complete, and the next unrated item comes after it
    assert at.selectbox(key="v2_explanation").value == item
    assert "1 of 50 explanations complete" in at.get("progress")[0].proto.text
    progress = run_page("overview").dataframe[0].value.set_index("Task")
    assert int(progress.loc["Rate explanations (RO4, your copy)", "Done"]) == 1


def send_old_label(monkeypatch, key, label):
    """Make the drop-down with this key report `label`, as a browser does when a click comes before the new labels."""
    shown = Selectbox._widget_state

    def state(box):
        ws = shown.fget(box)
        if box.key == key:
            ws.string_value = label
        return ws
    monkeypatch.setattr(Selectbox, "_widget_state", property(state))


@pytest.mark.skipif(not (REAL_FINISH / wb.RO4_R1_BOOK).is_file(), reason="no RO4 workbook")
def test_v2_explanation_stays_put_when_the_browser_is_behind(scratch, monkeypatch):
    last = pd.read_excel(scratch / "finish" / wb.RO4_R1_BOOK, sheet_name="Ratings")["item_id"].iloc[-1]
    wb.write_ratings(wb.RO4_R1_BOOK, "item_id", {last: dict.fromkeys(V2_CRITERIA)})
    at = run_page("v2_explanations")
    at.selectbox(key="v2_explanation").set_value(last).run()
    scores = list(V2_CRITERIA.items())
    for column, value in scores[:3]:
        at.button_group(key=f"v2_{column}_{last}").set_value(value).run()
    box = at.selectbox(key="v2_explanation")
    old_label = box.options[box.index]
    at.button_group(key=f"v2_{scores[3][0]}_{last}").set_value(scores[3][1]).run()   # complete: the label changes
    box = at.selectbox(key="v2_explanation")
    assert box.value == last and box.options[box.index] != old_label
    send_old_label(monkeypatch, "v2_explanation", old_label)
    at.button_group(key=f"v2_clarity_1_5_{last}").set_value(2).run()                # the next click carries it
    assert not at.exception
    assert at.selectbox(key="v2_explanation").value == last
    book = pd.read_excel(scratch / "finish" / wb.RO4_R1_BOOK, sheet_name="Ratings").set_index("item_id")
    assert int(book.loc[last, "clarity_1_5"]) == 2


@pytest.mark.skipif(not (REAL_FINISH / wb.RO3_BOOK).is_file(), reason="no RO3 workbook")
def test_v2_relevance_stays_put_when_the_browser_is_behind(scratch, monkeypatch):
    sheet = pd.read_excel(scratch / "finish" / wb.RO3_BOOK, sheet_name="Ratings")
    buyer = sheet["item_code"].str.split("-").str[0].iloc[-1]
    first = sheet.loc[sheet["item_code"].str.startswith(buyer), "item_code"].iloc[0]
    wb.write_ratings(wb.RO3_BOOK, "item_code", {first: {"human_relevance_0_3": None}})
    at = run_page("v2_relevance")
    at.selectbox(key="v2_relevance_buyer").set_value(buyer).run()
    box = at.selectbox(key="v2_relevance_buyer")
    old_label = box.options[box.index]
    wb.write_ratings(wb.RO3_BOOK, "item_code", {first: {"human_relevance_0_3": 3}})     # a save changes the label
    at.run()                                                                          # the app now has the new label
    box = at.selectbox(key="v2_relevance_buyer")
    assert box.value == buyer and box.options[box.index] != old_label
    send_old_label(monkeypatch, "v2_relevance_buyer", old_label)                      # the browser still has the old
    at.run()
    assert not at.exception
    assert at.selectbox(key="v2_relevance_buyer").value == buyer


@pytest.mark.skipif(not (REAL_FINISH / wb.RO3_BOOK).is_file(), reason="no RO3 workbook")
def test_v2_relevance_write_and_clear(scratch):
    first = pd.read_excel(scratch / "finish" / wb.RO3_BOOK, sheet_name="Ratings")["item_code"].tolist()[:2]
    assert wb.write_ratings(wb.RO3_BOOK, "item_code",
                            {first[0]: {"human_relevance_0_3": 2, "notes": "lot size small"},
                             first[1]: {"human_relevance_0_3": 0, "notes": ""}}) == 3
    # writing the same values again changes nothing
    assert wb.write_ratings(wb.RO3_BOOK, "item_code", {first[0]: {"human_relevance_0_3": 2}}) == 0
    book = pd.read_excel(scratch / "finish" / wb.RO3_BOOK, sheet_name="Ratings").set_index("item_code")
    assert book.loc[first[0], "human_relevance_0_3"] == 2 and book.loc[first[1], "human_relevance_0_3"] == 0
    assert book.loc[first[0], "notes"] == "lot size small" and pd.isna(book.loc[first[1], "notes"])
    at = run_page("v2_relevance")
    assert not at.exception
    assert "2 of 100 listings rated" in at.get("progress")[0].proto.text
    wb.write_ratings(wb.RO3_BOOK, "item_code", {first[1]: {"human_relevance_0_3": None}})
    assert pd.isna(pd.read_excel(scratch / "finish" / wb.RO3_BOOK, sheet_name="Ratings")
                   .set_index("item_code").loc[first[1], "human_relevance_0_3"])


def test_older_pages_are_marked():
    at = run_page("claims_author")
    assert any("older version of the study" in w.value for w in at.warning)
    assert not any("older version of the study" in w.value for w in run_page("v2_relevance").warning)


@pytest.mark.skipif(not (REAL_FINISH / wb.RO4_ROUND2_BOOK).is_file(), reason="no second-round RO4 workbook")
def test_second_round_scores_go_into_their_own_workbook(scratch):
    at = run_page("v2_explanations_round2")
    item = at.selectbox(key="r2_explanation").value
    assert item.startswith("S")
    assert "Largest contributions to the estimate (SHAP):" in at.info[0].proto.body
    for column, value in V2_CRITERIA.items():
        at.button_group(key=f"r2_{column}_{item}").set_value(value).run()
    at.text_input(key=f"r2_comment_{item}").set_value("names the SHAP contributions correctly").run()
    assert not at.exception
    book = pd.read_excel(scratch / "finish" / wb.RO4_ROUND2_BOOK, sheet_name="Ratings").set_index("item_code")
    assert {c: int(book.loc[item, c]) for c in V2_CRITERIA} == V2_CRITERIA
    assert book.loc[item, "comments"] == "names the SHAP contributions correctly" and book.loc[item, "rater_id"] == "R1"
    first = pd.read_excel(scratch / "finish" / wb.RO4_R1_BOOK, sheet_name="Ratings")
    assert first[list(V2_CRITERIA)].isna().all().all(), "a second-round score went into the first-round workbook"
    workbook = openpyxl.load_workbook(scratch / "finish" / wb.RO4_ROUND2_BOOK)
    assert [str(v.sqref) for v in workbook["Ratings"].data_validations.dataValidation] == ["E2:H51"]
    assert "1 of 50 explanations complete" in at.get("progress")[0].proto.text
    progress = run_page("overview").dataframe[0].value.set_index("Task")
    assert int(progress.loc["Re-rate explanations (RO4, second round)", "Done"]) == 1
