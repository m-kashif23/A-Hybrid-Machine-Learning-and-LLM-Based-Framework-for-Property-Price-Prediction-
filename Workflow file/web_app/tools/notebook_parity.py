"""Side-by-side check: the notebook's own ranking code against the web app, for the same requests.

The functions `haversine_km` (notebook cell 0.2) and `resolve_anchor`, `hard_filter` and `pipeline` (cell 7.1) are
read from House_Price_OSEMN_Workflow_v2.ipynb and executed unchanged, on the inventory the notebook exported in
Section 9.1 (property.db). Each request is parsed once by the language model; the same parsed fields then go to the
notebook's pipeline and to the web app (/api/recommend path, with the parser returning those fields), so any
difference comes from the ranking code, not from the language model.

Run from web_app:  python tools/notebook_parity.py
Writes tools/parity_results.csv and prints a summary.
"""
import ast
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

WEB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB))
from backend import config  # noqa: E402  (puts app_v2 on sys.path)
from backend.pipeline import engine  # noqa: E402
import recsys_core as core  # noqa: E402

QUERIES = [
    "A three-bedroom house under $450,000 within 15 km of downtown Houston, Texas",
    "Looking for 2 bed 2 bath in Seattle, WA, budget up to 700k, I plan to rent it out",
    "Family home in ZIP 30309 with at least 4 bedrooms under $1.2 million",
]
COMPONENTS = ["benchmark_fit", "feature_fit", "locality_fit", "confidence", "space_fit"]


def notebook_functions():
    nb = json.loads(config.NOTEBOOK_PATH.read_text(encoding="utf-8"))
    wanted = {"haversine_km", "resolve_anchor", "hard_filter", "pipeline"}
    found = {}
    for cell in nb["cells"]:
        if cell["cell_type"] != "code":
            continue
        source = "".join(cell["source"])
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in wanted and node.name not in found:
                found[node.name] = ast.get_source_segment(source, node)
    assert set(found) == wanted, f"missing in the notebook: {wanted - set(found)}"
    return found


def notebook_namespace(proto):
    """The objects the notebook's functions read, rebuilt from the notebook's exported artefacts."""
    con = sqlite3.connect(f"file:{(proto.dir / 'property.db').as_posix()}?mode=ro", uri=True)
    listing = pd.read_sql_query("SELECT * FROM listing", con, dtype={"zip_code": str})
    zip_area = pd.read_sql_query("SELECT * FROM zip_area", con, dtype={"zip_code": str}).set_index("zip_code")
    city_centre = pd.read_sql_query("SELECT * FROM city_centre", con).set_index(["state", "city"])
    con.close()
    inv = listing.set_index("listing_id")
    inv["latitude"] = inv["zip_code"].map(zip_area["latitude"])
    inv["longitude"] = inv["zip_code"].map(zip_area["longitude"])
    inv["zip_median_asking"] = inv["zip_code"].map(zip_area["median_asking"]).astype(float)
    inv["sold_records_in_zip"] = inv["zip_code"].map(zip_area["sold_records"]).astype(float).fillna(0.0)
    inv["zip3"] = inv["zip_code"].str[:3]
    return {"np": np, "pd": pd, "core": core, "inventory_all": inv, "gazetteer": zip_area[["latitude", "longitude"]],
            "city_centre_inventory": city_centre[["latitude", "longitude"]], "HAS_COORDS": True,
            "FLAG_RULE": proto.flag_rule, "TOP_K": core.TOP_K, "MAX_PER_ZIP": core.MAX_PER_ZIP}


def main():
    proto = engine.proto()
    ns = notebook_namespace(proto)
    for name, code in notebook_functions().items():
        exec(code, ns)
    rows, summary = [], []
    real_parse, real_explain = proto.parse, proto.explain
    try:
        proto.explain = lambda evidence: (core.template_explanation(evidence), "template", 0.0)   # ranking only
        for query in QUERIES:
            slots, _, error = real_parse(query)
            assert slots is not None, error
            nb = ns["pipeline"](dict(slots), text=query)
            proto.parse = lambda text, s=dict(slots): (dict(s), 0.0, None)
            app = engine.recommend(query, session_id="0" * 32)
            proto.parse = real_parse
            nb_top = nb["top"].reset_index()
            app_top = pd.DataFrame(app["listings"])
            same_ids = list(nb_top["listing_id"]) == list(app_top["listing_id"])
            score_diff = float(np.max(np.abs(nb_top["score"].to_numpy() - app_top["score"].to_numpy())))
            comp_diff = max(float(np.nanmax(np.abs(nb_top[c].to_numpy(dtype=float) - app_top[c].to_numpy(dtype=float))))
                            if c in nb_top and nb_top[c].notna().any() else 0.0 for c in COMPONENTS)
            summary.append({"query": query, "parsed": {k: v for k, v in slots.items() if v not in (None, False, "unspecified")},
                            "profile notebook": nb["profile"], "profile app": app["profile"],
                            "candidates notebook": int(len(nb["scored"])), "candidates app": int(app["candidates"]),
                            "same top-10 order": same_ids, "max score difference": score_diff,
                            "max component difference": comp_diff})
            for k in range(max(len(nb_top), len(app_top))):
                n = nb_top.iloc[k] if k < len(nb_top) else None
                a = app_top.iloc[k] if k < len(app_top) else None
                row = {"query": query, "rank": k + 1,
                       "notebook listing_id": int(n["listing_id"]) if n is not None else None,
                       "app listing_id": int(a["listing_id"]) if a is not None else None,
                       "city": a["city"] if a is not None else n["city"], "zip": a["zip_code"] if a is not None else n["zip_code"],
                       "listed price": a["price"] if a is not None else n["price"],
                       "notebook score": round(float(n["score"]), 6) if n is not None else None,
                       "app score": round(float(a["score"]), 6) if a is not None else None}
                for c in COMPONENTS:
                    row[f"notebook {c}"] = round(float(n[c]), 6) if n is not None and c in n and pd.notna(n[c]) else None
                    row[f"app {c}"] = round(float(a[c]), 6) if a is not None and pd.notna(a.get(c)) else None
                rows.append(row)
    finally:
        proto.parse, proto.explain = real_parse, real_explain
    # the what-if estimate: rows rebuilt by the web app must equal the notebook's own model-matrix rows
    frame = engine.frame()
    rng = np.random.default_rng(7)
    picks = rng.choice(len(frame), size=500, replace=False)
    struct = frame[["bed", "bath", "house_size", "acre_lot"]].to_numpy(dtype="float64")[picks]
    rebuilt = np.vstack([engine.build_rows(int(p), [s]) for p, s in zip(picks, struct)])
    stored = proto.matrix[picks].astype("float64")
    row_gap = float(np.nanmax(np.abs(np.nan_to_num(rebuilt) - np.nan_to_num(stored))))
    price_gap = float(np.max(np.abs(proto.predict_usd(rebuilt) - frame["sold_status_proxy"].to_numpy()[picks])))
    print(f"what-if estimate: 500 listings rebuilt; largest feature difference {row_gap:.6g}, "
          f"largest price difference USD {price_gap:.2f}")
    out = Path(__file__).with_name("parity_results.csv")
    pd.DataFrame(rows).to_csv(out, index=False)
    print(json.dumps(summary, indent=1))
    print(f"details: {out}")


if __name__ == "__main__":
    main()
