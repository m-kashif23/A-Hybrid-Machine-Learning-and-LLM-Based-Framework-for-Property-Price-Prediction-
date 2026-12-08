import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

import pandas as pd
import streamlit as st

import labels_io as io

workflow_dir = str(io.APP_DIR.parent)
if workflow_dir not in sys.path:
    sys.path.append(workflow_dir)
from app_v2.recsys_core import add_approx_distance

LABEL_FILE = "refined_relevance_labels.csv"
KEYS = ["request_id", "listing_id"]
COLUMNS = [*KEYS, "relevance_0_to_3"]
RADIUS_REQUEST = re.compile(
    r"\bwithin (?P<limit>\d+(?:\.\d+)?) km of the centre of (?P<city>[^,]+), (?P<state>[^,]+),",
    re.IGNORECASE,
)


class RequestLimits(NamedTuple):
    radius_km: int
    bedrooms: int
    bathrooms: int
    price_usd: int
    min_area_sqft: int
    max_area_sqft: int | None = None


MORE_SPECIFIC = {
    "R01": RequestLimits(12, 4, 3, 425_000, 1_800),
    "R02": RequestLimits(8, 3, 2, 450_000, 1_400),
    "R03": RequestLimits(20, 3, 2, 350_000, 1_500),
    "R04": RequestLimits(20, 4, 3, 1_000_000, 1_800),
    "R05": RequestLimits(12, 3, 2, 725_000, 1_200),
    "R06": RequestLimits(20, 4, 2, 175_000, 1_600, 3_500),
}


@st.cache_data(show_spinner=False)
def read_coordinates(database: Path, modified_ns: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        centres = pd.read_sql_query("SELECT state, city, latitude, longitude FROM city_centre", connection)
        zips = pd.read_sql_query("SELECT zip_code, latitude, longitude FROM zip_area", connection,
                                 dtype={"zip_code": str})
    return centres.set_index(["state", "city"]), zips.set_index("zip_code")


def request_distances(rows, database, city, state):
    if database.is_file():
        centres, zips = read_coordinates(database, database.stat().st_mtime_ns)
        if (state, city) in centres.index:
            latitude, longitude = centres.loc[(state, city), ["latitude", "longitude"]]
            return add_approx_distance(rows.join(zips, on="zip_code"), (latitude, longitude))[
                "approx_zip_distance_km"
            ]
    return pd.Series(float("nan"), index=rows.index, dtype=float)


def refine_requests(sheet, database):
    refined = []
    for request_id, rows in sheet.groupby("request_id", sort=False):
        limits = MORE_SPECIFIC.get(request_id)
        request = rows["request"].iloc[0]
        location = RADIUS_REQUEST.search(request)
        if limits is None or location is None:
            continue
        city, state = location["city"].strip(), location["state"].strip()
        distances = request_distances(rows, database, city, state)
        matches = (distances.le(limits.radius_km) & rows["bedrooms"].ge(limits.bedrooms)
                   & rows["bathrooms"].ge(limits.bathrooms) & rows["asking_price_usd"].le(limits.price_usd)
                   & rows["living_area_sqft"].ge(limits.min_area_sqft))
        area = f"at least {limits.min_area_sqft:,} sq ft"
        if limits.max_area_sqft is not None:
            matches &= rows["living_area_sqft"].le(limits.max_area_sqft)
            area = f"{limits.min_area_sqft:,} to {limits.max_area_sqft:,} sq ft"
        purpose = request.rsplit(", to be bought ", 1)[-1]
        description = (
            f"A home within {limits.radius_km} km of the centre of {city}, {state}, "
            f"with at least {limits.bedrooms} bedrooms and {limits.bathrooms} bathrooms, "
            f"{area} of living area, and an asking price of at most ${limits.price_usd:,}, "
            f"to be bought {purpose}"
        )
        refined.append(rows.loc[matches].assign(request=description))
    return pd.concat(refined) if refined else sheet.iloc[:0]


