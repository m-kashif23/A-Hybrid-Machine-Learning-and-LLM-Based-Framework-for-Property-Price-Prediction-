"""The notebook's pipeline, as used by the web app.

`services.Prototype` (app_v2/services.py, which takes its ranking rules from recsys_core.py, the module the
notebook evaluates) is reused unchanged for parsing, intent profiles, filtering, ranking, the edge-case
diagnosis, evidence and explanation. This module adds two things on top of it:

* a what-if price estimate that rebuilds one row of the model matrix exactly as the notebook's
  `transform_new` does (Section 4.1) and passes it to the selected price model, and
* an in-memory copy of the for-sale inventory for the data explorer.

No model is trained and no notebook result is recomputed here.
"""
import math
import threading
import time
from collections import OrderedDict

import numpy as np
import pandas as pd

from . import config

import recsys_core as core  # noqa: E402  (app_v2/recsys_core.py, put on sys.path by config)
import services  # noqa: E402  (app_v2/services.py)

STRUCT_FIELDS = ["bed", "bath", "house_size", "acre_lot"]
SQFT_PER_ACRE = 43_560
SORTABLE = ["price", "sold_status_proxy", "asking_vs_proxy_pct", "bed", "bath", "house_size", "acre_lot",
            "city", "state", "zip_code", "price_evidence_level"]
LISTING_COLUMNS = ["listing_id", "city", "state", "zip_code", "price", "sold_status_proxy", "asking_vs_proxy_pct",
                   "bed", "bath", "house_size", "acre_lot", "price_evidence_level"]
COLUMN_NOTES = {
    "listing_id": "Row identifier carried from the cleaned dataset",
    "city": "City of the listing",
    "state": "State or territory, full name",
    "zip_code": "Five-digit ZIP code",
    "price": "Listed price in US dollars (for-sale status; observation date unknown)",
    "sold_status_proxy": "Price model's estimate of a sold-status price (proxy, 2021-2022); a model output, not a market value",
    "asking_vs_proxy_pct": "Listed price relative to the estimate, in percent (negative = listed below the estimate)",
    "bed": "Bedrooms", "bath": "Bathrooms",
    "house_size": "Living area in square feet",
    "acre_lot": "Lot area in acres",
    "price_evidence_level": "Most specific locality level with at least 20 sold records behind the estimate",
}
HIST_EDGES = np.logspace(4, 7, 25)       # 24 log-spaced bins from $10,000 to $10,000,000


def clean(value, digits=None):
    """A JSON-safe scalar: NaN and infinities become None, numpy types become Python types."""
    if value is None:
        return None
    if isinstance(value, (np.floating, float)):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(float(value), digits) if digits is not None else float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


class WebPrototype(services.Prototype):
    """The notebook's pipeline exactly as the Streamlit application runs it (app_v2/services.py).

    Nothing is overridden: parsing, intent profiles, the hard filter, scoring, min-max normalisation, the
    per-ZIP cap, the edge-case diagnosis and the explanation all come from services.py and recsys_core.py,
    with the prompts, schema, weights and flag rule the notebook exported to bundle.json (Section 9.1)."""


class Engine:
    """Loads the artefacts once and serves every request from memory."""

    def __init__(self):
        self._load_lock = threading.Lock()
        self._proto = None
        self._frame = None
        self._cache = OrderedDict()          # filter key -> row positions that pass
        self._cache_lock = threading.Lock()
        self.load_seconds = None
        self.load_error = None

    # ------------------------------------------------------------------ loading
    @property
    def ready(self):
        return self._proto is not None and self._frame is not None

    def warm(self):
        """Called once in a background thread at start-up so the first visitor does not wait."""
        try:
            self.proto()
            self.frame()
        except Exception as error:               # reported by /api/health instead of crashing the server
            self.load_error = f"{type(error).__name__}: {error}"

    def proto(self):
        with self._load_lock:
            if self._proto is None:
                started = time.perf_counter()
                proto = WebPrototype(api_key=config.api_key())
                proto.bundle["llm_api_url"] = config.llm_api_url(proto.bundle["llm_api_url"])
                self._index = {name: i for i, name in enumerate(proto.feature_names)}
                self._medians = self._imputation_medians(proto)
                self._base_usd = float(proto.predict_usd(proto.background).mean())
                self._proto = proto
                self.load_seconds = time.perf_counter() - started
            self._proto.api_key = config.api_key()   # a rotated key is picked up on the next request
            return self._proto

    def frame(self):
        """The for-sale inventory as a DataFrame (read from the notebook's SQLite database once)."""
        proto = self.proto()
        with self._load_lock:
            if self._frame is None:
                frame = self._read_inventory(proto)
                frame["asking_vs_proxy_pct"] = 100 * (frame["price"] / frame["sold_status_proxy"] - 1)
                for column in ("city", "state", "zip_code", "price_evidence_level"):
                    frame[column] = frame[column].astype("category")
                self._lower = {c: np.array([str(v).lower() for v in frame[c].cat.categories])
                               for c in ("city", "state", "zip_code")}
                first = frame.drop_duplicates(["state", "city", "zip_code"])
                self._context = {(s, c, z): int(p) for s, c, z, p in
                                 zip(first["state"], first["city"], first["zip_code"], first["row_position"])}
                self._frame = frame
            return self._frame

    @staticmethod
    def _read_inventory(proto):
        """The listing table, from a Parquet copy when the database has not changed since it was made.

        Reading 1.4 million rows from SQLite takes about ten seconds; the copy loads in under one. The
        copy is named after the database's size and modification time, so a notebook rerun replaces it."""
        database = proto.dir / "property.db"
        stamp = database.stat()
        copy = config.CACHE_DIR / f"inventory_{stamp.st_size}_{int(stamp.st_mtime)}.parquet"
        if copy.is_file():
            try:
                return pd.read_parquet(copy)
            except Exception:                    # unreadable copy: fall back to the database
                pass
        with proto._lock:
            frame = pd.read_sql_query("SELECT * FROM listing ORDER BY row_position", proto.db,
                                      dtype={"zip_code": str})
        try:
            for stale in config.CACHE_DIR.glob("inventory_*.parquet"):
                stale.unlink()
            frame.to_parquet(copy, index=False)
        except Exception:                        # the cache is an optimisation only
            pass
        return frame

    @staticmethod
    def _imputation_medians(proto):
        """Training-fold medians used for missing values, read back from the model matrix.

        The notebook imputes a missing feature with its training median and sets `miss_<feature>` to 1,
        so the value of a feature on any row whose flag is 1 is that median."""
        index = {name: i for i, name in enumerate(proto.feature_names)}
        medians = {}
        for name, j in index.items():
            flag = index.get(f"miss_{name}")
            if flag is None:
                continue
            rows = np.flatnonzero(proto.matrix[:, flag] == 1)
            medians[name] = float(proto.matrix[rows[0], j]) if len(rows) else float(np.median(proto.background[:, j]))
        return medians

    # ------------------------------------------------------------------ price estimate (what-if)
    def build_rows(self, context_position, struct):
        """Model-matrix rows for hypothetical homes in the locality of one inventory listing.

        `struct` is an (n, 4) array of bed, bath, house_size, acre_lot with NaN for unknown values.
        Locality and spatial features are copied from the listing at `context_position`; they depend
        only on its state, city and ZIP code. Structural features follow `row_features` and the
        imputation of the notebook's FoldData."""
        proto, ix = self.proto(), self._index
        struct = np.asarray(struct, dtype="float64").reshape(-1, 4)
        rows = np.repeat(proto.matrix[context_position].astype("float64")[None, :], len(struct), axis=0)
        bed, bath, size, lot = struct.T
        with np.errstate(divide="ignore", invalid="ignore"):
            values = {
                "bed": bed, "bath": bath, "house_size": size, "acre_lot": lot,
                "total_rooms": bed + bath,
                "bath_per_bed": bath / bed,
                "rooms_per_1000sqft": 1000 * (bed + bath) / size,
                "lot_to_house_ratio": lot * SQFT_PER_ACRE / size,
                "size_vs_city": size / rows[:, ix["loc_city_size"]],
            }
        for name, column in values.items():
            column = np.where(np.isinf(column), np.nan, column)
            missing = np.isnan(column)
            rows[:, ix[name]] = np.where(missing, self._medians.get(name, np.nan), column)
            if f"miss_{name}" in ix:
                rows[:, ix[f"miss_{name}"]] = missing.astype("float64")
        return rows.astype("float32").astype("float64")      # the inventory matrix is stored as float32

    def find_context(self, state, city, zip_code):
        self.frame()
        return self._context.get((state, city, zip_code))

    def estimate(self, state, city, zip_code, bed, bath, house_size, acre_lot):
        """Sold-status price estimate for one described home, with its evidence."""
        proto = self.proto()
        position = self.find_context(state, city, zip_code)
        if position is None:
            return None
        started = time.perf_counter()
        nan = float("nan")
        struct = [bed if bed is not None else nan, bath if bath is not None else nan,
                  house_size if house_size is not None else nan, acre_lot if acre_lot is not None else nan]
        row = self.build_rows(position, [struct])[0]
        estimate = float(proto.predict_usd(row[None, :])[0])
        contributions = proto.top_contributions(row, n_permutations=60, top=6)

        sizes = np.unique(np.concatenate([np.linspace(400, 6000, 29), [struct[2]] if not math.isnan(struct[2]) else []]))
        sweep = np.repeat(np.array([struct], dtype="float64"), len(sizes), axis=0)
        sweep[:, 2] = sizes
        curve = proto.predict_usd(self.build_rows(position, sweep))

        area = proto.zip_area.loc[zip_code] if zip_code in proto.zip_area.index else None
        level = str(self._frame["price_evidence_level"].iloc[position])
        error = proto.bundle["typical_error_pct"]
        return {
            "estimate_usd": round(estimate, -2),
            "typical_error_pct": error,
            "range_usd": [round(estimate * (1 - error / 100), -2), round(estimate * (1 + error / 100), -2)],
            "reference_average_usd": round(self._base_usd, -2),
            "contributions": contributions,
            "sensitivity": {"field": "house_size",
                            "points": [{"house_size": float(s), "estimate_usd": round(float(v), -2)}
                                       for s, v in zip(sizes, curve)]},
            "locality": {
                "state": state, "city": city, "zip_code": zip_code,
                "zip_median_asking_usd": clean(area["median_asking"], 0) if area is not None else None,
                "sold_records_in_zip": int(area["sold_records"]) if area is not None else 0,
                "for_sale_listings_in_zip": int(area["listings"]) if area is not None else 0,
                "price_evidence_level": level,
            },
            "inputs": {"bed": bed, "bath": bath, "house_size": house_size, "acre_lot": acre_lot},
            "imputed": [name for name, value in zip(STRUCT_FIELDS, struct) if math.isnan(value)],
            "model": proto.bundle.get("model_run", {}),
            "seconds": round(time.perf_counter() - started, 3),
        }

    # ------------------------------------------------------------------ recommendation
    LISTING_FIELDS = ["listing_id", "city", "state", "zip_code", "price", "sold_status_proxy", "asking_vs_proxy_pct",
                      "bed", "bath", "house_size", "acre_lot", "approx_zip_distance_km", "score", "benchmark_fit",
                      "feature_fit", "locality_fit", "confidence", "space_fit", "latitude", "longitude",
                      "zip_median_asking", "sold_records_in_zip", "price_evidence_level"]

    def _listing_rows(self, frame):
        """Listings as JSON rows, with the estimate range and the note the application shows beside each one."""
        proto = self.proto()
        frame = frame.reset_index(drop=True).copy()
        frame["asking_vs_proxy_pct"] = 100 * (frame["price"] / frame["sold_status_proxy"] - 1)
        flags = core.high_error_flag(frame, proto.flag_rule)
        error = proto.bundle["typical_error_pct"]
        rows = []
        for rank, ((_, row), flagged) in enumerate(zip(frame.iterrows(), flags), start=1):
            item = {name: clean(row[name]) if name in row.index else None for name in self.LISTING_FIELDS}
            gap = item["asking_vs_proxy_pct"]
            proxy = item["sold_status_proxy"]
            item.update(rank=rank, low_confidence=bool(flagged),
                        note=core.CONFIDENCE_FLAG_TEXT if flagged else (core.BELOW_ESTIMATE_NOTE if gap is not None and gap < 0 else ""),
                        estimate_low=round(proxy * (1 - error / 100), -3) if proxy else None,
                        estimate_high=round(proxy * (1 + error / 100), -3) if proxy else None)
            rows.append(item)
        return rows

    def recommend(self, text, previous_profile=None, manual_slots=None, session_id=None, household_family=None):
        proto = self.proto()
        result = proto.respond(text, previous_profile=previous_profile, manual_slots=manual_slots,
                               session_id=session_id, household_family=household_family)
        profile = result.get("profile")
        asked = result.get("effective_slots") or result.get("slots") or {}
        point = proto.resolve_anchor(asked) if (asked.get("zip_code") or asked.get("city")) else None
        anchor = None
        if point is not None:
            label = (f"ZIP {asked['zip_code']} (ZIP-code centroid)" if asked.get("zip_code")
                     else f"{asked.get('city')}, {asked.get('state')} (centre of the city's listings)")
            anchor = {"latitude": round(point[0], 5), "longitude": round(point[1], 5), "label": label}
        weights = core.normalised(proto.profiles[profile]["weights"] if profile else proto.weights)
        alternatives = result.get("alternatives")
        return {
            "query_id": result["query_id"], "text": result["text"], "status": result["status"],
            "message": result["message"], "slots": result["slots"], "effective_slots": result.get("effective_slots"),
            "follow_up": bool(result["follow_up"]), "parser_mode": result["parser_mode"],
            "candidates": result["candidates"], "inventory_rows": proto.inventory_rows,
            "profile": profile, "profile_summary": proto.profiles[profile]["summary"] if profile else None,
            "profile_notes": result.get("profile_notes") or [], "constraint_flags": result.get("constraint_flags"),
            "suggestions": result.get("suggestions") or [],
            "listings": self._listing_rows(result["top"]) if result["top"] is not None else [],
            "alternatives": self._listing_rows(alternatives) if alternatives is not None and len(alternatives) else [],
            "evidence": result["evidence"], "explanation": result["explanation"],
            "explanation_mode": result["explanation_mode"],
            "timings": {k: round(float(v), 4) for k, v in result["timings"].items() if v is not None},
            "weights": {k: round(float(v), 3) for k, v in weights.items()}, "top_k": proto.top_k,
            "max_per_zip": proto.max_per_zip, "typical_error_pct": proto.bundle["typical_error_pct"],
            "data_notice": core.DATA_NOTICE, "anchor": anchor, "project_title": config.TITLE,
        }

    # ------------------------------------------------------------------ data explorer
    def _positions(self, filters):
        """Row positions that satisfy the filters. A missing value never satisfies a numeric bound."""
        key = tuple(sorted((k, v) for k, v in filters.items() if v not in (None, "")))
        with self._cache_lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        frame = self.frame()
        mask = np.ones(len(frame), dtype=bool)
        for column in ("state", "zip_code", "price_evidence_level"):
            value = filters.get(column)
            if value:
                categories = frame[column].cat.categories
                code = categories.get_loc(value) if value in categories else -2
                mask &= frame[column].cat.codes.to_numpy() == code
        if filters.get("city"):
            wanted = np.flatnonzero(self._lower["city"] == filters["city"].lower())
            mask &= np.isin(frame["city"].cat.codes.to_numpy(), wanted)
        if filters.get("q"):
            q = filters["q"].lower()
            hit = np.zeros(len(frame), dtype=bool)
            for column in ("city", "zip_code", "state"):
                wanted = np.flatnonzero(np.char.startswith(self._lower[column], q))
                if len(wanted):
                    hit |= np.isin(frame[column].cat.codes.to_numpy(), wanted)
            mask &= hit
        bounds = (("price_min", "price", ">="), ("price_max", "price", "<="), ("bed_min", "bed", ">="),
                  ("bath_min", "bath", ">="), ("size_min", "house_size", ">="), ("size_max", "house_size", "<="))
        with np.errstate(invalid="ignore"):
            for name, column, op in bounds:
                value = filters.get(name)
                if value is not None:
                    values = frame[column].to_numpy()
                    mask &= (values >= value) if op == ">=" else (values <= value)
            if filters.get("below_estimate"):
                mask &= frame["price"].to_numpy() < frame["sold_status_proxy"].to_numpy()
        positions = np.flatnonzero(mask)
        with self._cache_lock:
            self._cache[key] = positions
            while len(self._cache) > 48:
                self._cache.popitem(last=False)
        return positions

    def _ordered(self, positions, sort, descending):
        frame = self.frame()
        if sort not in SORTABLE:
            return positions
        column = frame[sort]
        values = column.cat.codes.to_numpy()[positions].astype("float64") if column.dtype == "category" \
            else column.to_numpy(dtype="float64")[positions]
        missing = np.isnan(values)
        keyed = np.where(missing, -np.inf if descending else np.inf, values)     # missing values always last
        order = np.argsort(-keyed if descending else keyed, kind="stable")
        return positions[order]

    def listings(self, filters, sort="price", descending=False, page=1, page_size=25):
        frame = self.frame()
        positions = self._positions(filters)
        ordered = self._ordered(positions, sort, descending)
        start = (page - 1) * page_size
        chunk = frame.iloc[ordered[start:start + page_size]]
        rows = [{name: clean(row[name], 2 if name in ("asking_vs_proxy_pct", "acre_lot") else None)
                 for name in LISTING_COLUMNS} for _, row in chunk.iterrows()]
        return {"total": int(len(positions)), "inventory_rows": int(len(frame)), "page": page,
                "page_size": page_size, "rows": rows, "summary": self.summary(filters),
                "typical_error_pct": self.proto().bundle["typical_error_pct"]}

    def summary(self, filters):
        """Statistics of the rows that pass the filters (kept, so paging and sorting do not recompute them)."""
        key = ("summary",) + tuple(sorted((k, v) for k, v in filters.items() if v not in (None, "")))
        with self._cache_lock:
            if key in self._cache:
                return self._cache[key]
        result = self._summarise(self._positions(filters))
        with self._cache_lock:
            self._cache[key] = result
        return result

    def _summarise(self, positions):
        frame = self.frame()
        if not len(positions):
            return {"count": 0, "histogram": []}
        price = frame["price"].to_numpy()[positions]
        proxy = frame["sold_status_proxy"].to_numpy()[positions]
        size = frame["house_size"].to_numpy()[positions]
        counts, _ = np.histogram(price, bins=HIST_EDGES)
        with np.errstate(invalid="ignore"):
            below = float(np.mean(price < proxy) * 100)
        return {
            "count": int(len(positions)),
            "median_price": clean(np.median(price), 0),
            "median_estimate": clean(np.median(proxy), 0),
            "median_house_size": clean(np.nanmedian(size), 0) if np.isfinite(size).any() else None,
            "below_estimate_pct": round(below, 1),
            "outside_histogram": int(len(price) - counts.sum()),
            "histogram": [{"from": float(HIST_EDGES[i]), "to": float(HIST_EDGES[i + 1]), "count": int(c)}
                          for i, c in enumerate(counts)],
        }

    def export_frame(self, filters, sort, descending, limit):
        frame = self.frame()
        ordered = self._ordered(self._positions(filters), sort, descending)
        return frame.iloc[ordered[:limit]][LISTING_COLUMNS], int(len(ordered))

    def column_profile(self):
        """Descriptive statistics of every explorer column, computed once from the inventory."""
        if getattr(self, "_profile", None) is None:
            frame, out = self.frame(), []
            for name in LISTING_COLUMNS:
                column = frame[name]
                entry = {"name": name, "note": COLUMN_NOTES[name], "missing_pct": round(float(column.isna().mean() * 100), 2),
                         "non_missing": int(column.notna().sum())}
                if column.dtype == "category":
                    counts = column.value_counts()
                    entry.update(kind="text", distinct=int(column.nunique()),
                                 top=[{"value": str(k), "count": int(v)} for k, v in counts.head(5).items()])
                else:
                    q = column.quantile([0, 0.25, 0.5, 0.75, 1])
                    entry.update(kind="number", distinct=int(column.nunique()), min=clean(q.iloc[0]),
                                 p25=clean(q.iloc[1]), median=clean(q.iloc[2]), p75=clean(q.iloc[3]),
                                 max=clean(q.iloc[4]), mean=clean(column.mean(), 2))
                out.append(entry)
            self._profile = out
        return self._profile

    # ------------------------------------------------------------------ locations
    def states(self):
        counts = self.frame()["state"].value_counts().sort_index()
        return [{"state": str(k), "listings": int(v)} for k, v in counts.items() if v > 0]

    def cities(self, state, q="", limit=12):
        frame = self.frame()
        subset = frame.loc[self._positions({"state": state}), "city"] if state else frame["city"]
        counts = subset.value_counts()
        counts = counts[counts > 0]
        if q:
            counts = counts[[str(name).lower().startswith(q.lower()) for name in counts.index]]
        return [{"city": str(k), "listings": int(v)} for k, v in counts.head(limit).items()]

    def zips(self, state, city):
        frame, proto = self.frame(), self.proto()
        counts = frame.loc[self._positions({"state": state, "city": city}), "zip_code"].value_counts()
        out = []
        for zip_code, n in counts[counts > 0].items():
            area = proto.zip_area.loc[zip_code] if zip_code in proto.zip_area.index else None
            out.append({"zip_code": str(zip_code), "listings": int(n),
                        "median_asking": clean(area["median_asking"], 0) if area is not None else None,
                        "sold_records": int(area["sold_records"]) if area is not None else 0})
        return out

    def zip_map(self):
        """ZIP centroids with at least one listing, for the price map on the overview page."""
        if getattr(self, "_zip_map", None) is None:
            area = self.proto().zip_area
            area = area[(area["listings"] > 0) & area["latitude"].notna() & area["median_asking"].notna()]
            self._zip_map = {
                "zip": [str(z) for z in area.index],
                "lon": [round(float(v), 3) for v in area["longitude"]],
                "lat": [round(float(v), 3) for v in area["latitude"]],
                "median_asking": [int(round(v, -3)) for v in area["median_asking"]],
                "count": int(len(area)),
            }
        return self._zip_map


engine = Engine()
