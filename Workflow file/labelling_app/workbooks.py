"""Read and write the notebook v2 rating workbooks in the 'Finish the Project' folder.

The workbooks stay the record: the app writes each score into the workbook's Ratings tab, exactly as typing it in
Excel would, and convert_ratings.py turns the workbooks into the files the notebook reads. Formulas, drop-down
lists and formatting are kept. HP_FINISH_DIR points the app at copies (for tests).
"""
import os
from pathlib import Path

import openpyxl
import pandas as pd

import labels_io as io

RO3_BOOK = "01 RO3 Relevance ratings - you.xlsx"
RO4_R1_BOOK = "02 RO4 Explanation ratings - you (R1).xlsx"
RO4_ROUND2_BOOK = "05 RO4 Explanation ratings - you, second round (full evidence).xlsx"
RATINGS_TAB, GUIDE_TAB = "Ratings", "How to rate"


class WorkbookBusy(Exception):
    """The workbook is open in Excel (or locked by another program), so it cannot be saved."""


def finish_dir():
    return Path(os.environ.get("HP_FINISH_DIR", io.PROJECT_DIR / "Finish the Project"))


def book_path(name):
    return finish_dir() / name


def open_in_excel(name):
    """Excel keeps a '~$' lock file beside a workbook while it is open."""
    return (finish_dir() / f"~${name}").exists()


def read_ratings(name):
    """The Ratings tab as a table, or None when the workbook is missing."""
    path = book_path(name)
    if not path.is_file():
        return None
    return pd.read_excel(path, sheet_name=RATINGS_TAB, dtype={"zip_code": str})


def write_ratings(name, key_column, updates):
    """Write {key: {column: value}} into the Ratings tab. None empties a cell. Returns the number of cells changed."""
    path = book_path(name)
    book = openpyxl.load_workbook(path)
    sheet = book[RATINGS_TAB]
    columns = {cell.value: cell.column for cell in sheet[1]}
    rows = {sheet.cell(row=r, column=columns[key_column]).value: r for r in range(2, sheet.max_row + 1)}
    changed = 0
    for key, values in updates.items():
        for column, value in values.items():
            cell = sheet.cell(row=rows[key], column=columns[column])
            value = None if value is None or (not isinstance(value, str) and pd.isna(value)) else value
            if isinstance(value, str) and not value.strip():
                value = None
            if cell.value != value:
                cell.value = value
                changed += 1
    if not changed:
        return 0
    temporary = path.with_name(f".{path.stem}.saving.xlsx")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    except PermissionError as error:
        temporary.unlink(missing_ok=True)
        raise WorkbookBusy(path.name) from error
    return changed


def guide_blocks(name):
    """The How to rate tab as ('text', str) and ('table', rows) blocks, skipping the progress formula."""
    path = book_path(name)
    if not path.is_file():
        return []
    sheet = openpyxl.load_workbook(path)[GUIDE_TAB]
    blocks = []
    for row in sheet.iter_rows(values_only=True):
        cells = [str(value).strip() for value in row if value is not None and str(value).strip()]
        if not cells or cells[0].startswith("=") or cells[0] == "Progress":
            continue
        if len(cells) == 1:
            blocks.append(("text", cells[0]))
        elif blocks and blocks[-1][0] == "table":
            blocks[-1][1].append(cells)
        else:
            blocks.append(("table", [cells]))
    return blocks


def show_guide(st, name):
    """Render the workbook's own instructions, so the app and Excel say exactly the same thing."""
    for kind, content in guide_blocks(name):
        if kind == "text":
            st.markdown(content)
        else:
            header, *body = content
            width = len(header)
            lines = ["| " + " | ".join(header) + " |", "|" + "---|" * width]
            lines += ["| " + " | ".join((cells + [""] * width)[:width]) + " |" for cells in body]
            st.markdown("\n".join(lines))
