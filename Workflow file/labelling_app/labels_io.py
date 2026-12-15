"""Reading the labelling sheets and saving the labels people enter.

The notebook writes the sheets to osemn_outputs/labelling/ and reads the labels from
DataSet/human_labels/. This module is the only place that touches those files, and it writes
every file in the exact format the notebook expects. It never fills in a label by itself.
"""
import json
import os
import shutil
import time
from pathlib import Path

import pandas as pd

APP_DIR = Path(__file__).parent
PROJECT_DIR = APP_DIR.parent.parent


def labelling_dir():
    """Sheets written by the notebook (overridable for tests)."""
    return Path(os.environ.get("HP_LABELLING_DIR", APP_DIR.parent / "osemn_outputs" / "labelling"))


def location_database():
    """City-centre and ZIP coordinates for the request distance limits: the prototype database next to
    the sheets if it is there, otherwise the v2 one, which has the same city_centre and zip_area tables."""
    for candidate in (labelling_dir().parent / "prototype" / "property.db",
                      APP_DIR.parent / "osemn_outputs_v2" / "prototype" / "property.db"):
        if candidate.is_file():
            return candidate
    return candidate


def human_label_dir():
    """Where the notebook looks for labels from people (overridable for tests)."""
    return Path(os.environ.get("HP_HUMAN_LABEL_DIR", PROJECT_DIR / "DataSet" / "human_labels"))


def freeform_file():
    return Path(os.environ.get("HP_FREEFORM_QUERIES", PROJECT_DIR / "DataSet" / "freeform_queries_assistant_drafted.csv"))


RELEVANCE_SCALE = {0: "0 - does not suit the request", 1: "1 - acceptable but weak",
                   2: "2 - a good match", 3: "3 - an excellent match"}
CLAIM_LABELS = ["supported", "unsupported", "not_factual"]
CLAIM_HELP = {
    "supported": "the evidence object states it, or it follows directly from its values",
    "unsupported": "it states or implies something the evidence object does not contain",
    "not_factual": "a greeting, an offer of help, or a sentence with nothing to check",
}
PROPERTY_TYPES = ["house", "apartment", "condo", "townhouse"]
INTENTS = ["unspecified", "owner_occupier", "investment"]
QUERY_COLUMNS = ["query_id", "category", "text", "gold_city", "gold_state", "gold_zip_code", "gold_budget_min",
                 "gold_budget_max", "gold_bed_min", "gold_bath_min", "gold_property_type", "gold_distance_km",
                 "gold_purchase_intent", "gold_needs_clarification", "gold_in_scope"]
TEXT_GOLD = ["gold_city", "gold_state", "gold_zip_code", "gold_property_type", "gold_purchase_intent"]


# ------------------------------------------------------------------ files
def save_csv(frame, path):
    """Write a CSV atomically, retrying briefly if a sync client holds the file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    frame.to_csv(temporary, index=False)
    for attempt in range(5):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            time.sleep(0.4 * (attempt + 1))
    raise PermissionError(f"could not write {path}; close it in Excel or other programs and try again")


def read_sheet(name):
    """One sheet from the notebook's labelling folder, or None when the notebook has not written it."""
    path = labelling_dir() / name
    if not path.is_file():
        return None
    return pd.read_csv(path, dtype={"zip_code": str})


def evidence_objects():
    path = labelling_dir() / "evidence_objects.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def read_labels(name, columns, key_columns):
    """The labels saved so far (an empty frame with the right columns when there are none)."""
    path = human_label_dir() / name
    if path.is_file():
        # read everything as text: an empty column would otherwise become numeric and refuse text labels
        frame = pd.read_csv(path, dtype=str).astype(object)
        for column in columns:
            if column not in frame.columns:
                frame[column] = pd.NA
        return frame[columns]
    return pd.DataFrame({c: pd.Series(dtype="object") for c in columns})


def merge_labels(name, columns, key_columns, updates):
    """Replace the label columns of the rows in `updates` (keyed by `key_columns`) and save.

    Rows of other items are kept, so different pages and different raters can share one file.
    Returns True when the file changed."""
    current = read_labels(name, columns, key_columns)
    updates = updates[[c for c in columns if c in updates.columns]].copy()   # a page may own only one column
    for column in key_columns:
        current[column] = current[column].astype(str)
        updates[column] = updates[column].astype(str)
    value_columns = [c for c in columns if c not in key_columns]
    merged = current.set_index(key_columns).astype(object)
    incoming = updates.set_index(key_columns).astype(object)
    before = merged.copy()
    for column in value_columns:
        if column not in incoming.columns:
            continue
        merged = merged.reindex(merged.index.union(incoming.index))
        merged.loc[incoming.index, column] = incoming[column]
    merged = merged.reset_index()
    # drop rows that hold no label at all
    merged = merged[merged[value_columns].notna().any(axis=1)]
    before = before.reset_index()
    before = before[before[value_columns].notna().any(axis=1)]
    if _same(before, merged, key_columns):
        return False
    save_csv(merged.sort_values(key_columns)[columns], human_label_dir() / name)
    return True


def _normalised(frame, keys):
    """Text form of a label frame in which 2, 2.0 and "2" compare equal and missing values are blank."""
    out = frame.sort_values(keys).reset_index(drop=True).copy()
    for column in out.columns:
        values = out[column]
        numbers = pd.to_numeric(values, errors="coerce")
        if values.notna().any() and numbers.notna().sum() == values.notna().sum():
            out[column] = numbers.map(lambda v: "" if pd.isna(v) else f"{float(v):g}")
        else:
            out[column] = values.map(lambda v: "" if pd.isna(v) else str(v))
    return out


def _same(a, b, keys):
    if len(a) != len(b):
        return False
    return _normalised(a, keys).equals(_normalised(b, keys)[list(a.columns)])


# ------------------------------------------------------------------ free-form queries
def read_freeform():
    path = freeform_file()
    if not path.is_file():
        return None
    # everything as text, so that True/False and ZIP codes come back exactly as written
    return pd.read_csv(path, dtype=str).astype(object)


def save_freeform(frame):
    """Write the checked free-form file; the first save keeps a copy of the assistant-drafted original."""
    path = freeform_file()
    backup = human_label_dir() / "freeform_queries_original_backup.csv"
    if path.is_file() and not backup.exists():
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup)
    save_csv(frame, path)


def is_true(value):
    return str(value).strip().lower() in ("true", "1", "yes")
