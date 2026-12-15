"""Read-only access to what the notebook wrote: the results manifest, its tables and its figures.

Every number shown as a notebook result on the site comes through this module, unchanged.
"""
import io
import json
import re
from functools import lru_cache

import pandas as pd

from . import config

SECTIONS = [  # (first table number, last table number, notebook section)
    (1, 6, "1 · Obtain"), (7, 15, "2 · Scrub"), (16, 30, "3 · Explore"), (31, 42, "4 · Model"),
    (43, 48, "5 · Interpret"), (49, 53, "6 · Intent parser"), (54, 56, "7 · Ranking"),
    (57, 58, "8 · Explanation"), (59, 59, "8 · Explanation"), (60, 60, "10 · Summary"),
    (61, 64, "6 · Intent parser"), (65, 70, "7 · Ranking"), (71, 73, "9 · Prototype"),
    (74, 77, "5 · Interpret"), (78, 83, "7 · Ranking"), (84, 86, "8 · Explanation"), (87, 87, "7 · Ranking"),
]
FIGURE_CAPTIONS = {
    "fig_1_1_raw_missingness": "Missing values in the raw download, by field",
    "fig_3_1_price_distribution": "Listed and sold-status price distributions, by status",
    "fig_3_2_target_scale": "The modelling target on the raw and the log1p scale",
    "fig_3_3_structural_fields": "Bedrooms, bathrooms, living area and lot size",
    "fig_3_4_missingness_by_state": "Missing structural fields by state and status",
    "fig_3_5_spatial_gradient": "Locality price profiles and the spatial gradient",
    "fig_3_6_correlation_vif": "Correlation with price and multicollinearity",
    "fig_3_7_interactions": "Interactions between structure and location",
    "fig_3_8_risk_segments": "Segments where prediction error is expected to concentrate",
    "fig_3_9_coordinates": "The price surface on approximate coordinates",
    "fig_4_1_untuned_candidates": "Untuned candidates on five ZIP-grouped folds",
    "fig_4_2_tuning_convergence": "Convergence of the hyperparameter searches",
    "fig_5_1_model_comparison": "All configurations: cross-validation and held-out test",
    "fig_5_2_error_analysis": "Where the selected model's error is largest",
    "fig_5_3_feature_evidence": "Permutation importance and SHAP values",
    "fig_6_1_parser_exact_match": "Parser exact match by query category",
    "fig_6_2_template_vs_freeform": "Parsers on template-generated and free-form queries",
    "fig_8_1_explanation_faithfulness": "Unsupported claims by explanation variant (LLM judge, a supplement)",
    "fig_9_1_prototype_response_time": "Response time of the running prototype, by stage",
}


@lru_cache(maxsize=1)
def _manifest_cached(stamp):
    return json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))


def manifest():
    """The notebook's results manifest (re-read when the file changes)."""
    return _manifest_cached(config.MANIFEST_PATH.stat().st_mtime_ns)


def _table_title(name):
    words = re.sub(r"^\d+[a-z]?_", "", name).replace("_", " ")
    return words[:1].upper() + words[1:]


def _table_section(name):
    match = re.match(r"\d+", name)
    if match is None:                            # a file the notebook did not number
        return "Other"
    number = int(match.group())
    for low, high, section in SECTIONS:
        if low <= number <= high:
            return section
    return "Other"


@lru_cache(maxsize=1)
def _table_index_cached(stamp):
    out = []
    for path in sorted(config.TABLES_DIR.glob("*.csv")):
        with open(path, encoding="utf-8") as handle:
            header = handle.readline()
            rows = sum(1 for _ in handle)
        out.append({"name": path.stem, "title": _table_title(path.stem), "section": _table_section(path.stem),
                    "rows": rows, "columns": len(header.split(",")), "bytes": path.stat().st_size})
    return out


def table_index():
    return _table_index_cached(max((p.stat().st_mtime_ns for p in config.TABLES_DIR.glob("*.csv")), default=0))


def table_path(name):
    """Path of a notebook table, or None. The name is matched against the folder listing, never joined blindly."""
    for entry in table_index():
        if entry["name"] == name:
            return config.TABLES_DIR / f"{name}.csv"
    return None


def read_table(name, limit=2000):
    path = table_path(name)
    if path is None:
        return None
    frame = pd.read_csv(path, dtype=str, keep_default_na=False, nrows=limit)
    entry = next(e for e in table_index() if e["name"] == name)
    return {**entry, "column_names": list(frame.columns), "data": frame.values.tolist(),
            "truncated": entry["rows"] > len(frame)}


def figure_index():
    out = []
    for path in sorted(config.FIGURES_DIR.glob("*.png")):
        section = (path.stem.split("_") + [""])[1]
        out.append({"name": path.stem, "caption": FIGURE_CAPTIONS.get(path.stem, _table_title(path.stem)),
                    "section": section, "bytes": path.stat().st_size})
    return out


FIGURE_WIDTHS = (320, 640, 960, 1200, 1600)


def figure_width(width=None):
    """The served width: the smallest allowed size that covers the request.

    A fixed set of sizes keeps the cache folder bounded whatever widths are asked for."""
    if width is None:
        return FIGURE_WIDTHS[-1]
    return next((w for w in FIGURE_WIDTHS if w >= width), FIGURE_WIDTHS[-1])


def _figure_source(name):
    """Path of a notebook figure, or None. The name is matched against the folder listing, never joined blindly."""
    return next((config.FIGURES_DIR / f"{f['name']}.png" for f in figure_index() if f["name"] == name), None)


def figure_version(name):
    """A value that changes whenever the notebook rewrites the figure, or None when there is no such figure."""
    source = _figure_source(name)
    return None if source is None else source.stat().st_mtime_ns


def figure_bytes(name, width=None):
    """A notebook figure as WebP, resized once and kept in the cache folder."""
    source = _figure_source(name)
    if source is None:
        return None
    width = figure_width(width)
    cached = config.CACHE_DIR / f"{name}_{width}_{source.stat().st_mtime_ns}.webp"
    if not cached.is_file():
        for stale in config.CACHE_DIR.glob(f"{name}_{width}_*.webp"):      # copies of an earlier notebook run
            stale.unlink(missing_ok=True)
        from PIL import Image
        with Image.open(source) as image:
            image = image.convert("RGB")
            if image.width > width:
                image = image.resize((width, round(image.height * width / image.width)), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, "WEBP", quality=86, method=4)
        cached.write_bytes(buffer.getvalue())
    return cached.read_bytes()


def _by(rows, key):
    return {r[key]: r for r in rows}


def overview():
    """The headline numbers of the overview page, each copied from the manifest."""
    m = manifest()
    final, parser = m["final"], m["parser"]["scores_shown"]
    rk = m["ranking"]
    mean, std = _by(rk["mean"], "method"), _by(rk["std"], "method")
    proposed, best = "Proposed (this study)", rk["best_baseline"]
    auto = _by(m["explanation_auto"]["rows"], "variant")
    judge = _by(m["explanations"]["scores_shown"], "variant")
    transfer = {("zip" if r["grouping"].startswith("ZIP") else "state"): r for r in m["ro1_extra"]["zip_vs_state"]}
    verified = m["freeform_verified"]
    people_queries, relevance, ratings = m.get("human_queries", {}), m.get("human_relevance", {}), m.get("human_ratings", {})
    return {
        "title": config.TITLE,
        "records": {"raw": m["obtain"]["raw_records"], "cleaned": m["scrub"]["cleaned_records"],
                    "for_sale": m["scrub"]["for_sale_records"], "sold": m["scrub"]["sold_records"],
                    "modelling": m["scrub"]["modelling_records"], "inventory": m["prototype_artefacts"]["listings"],
                    # for-sale records left out of the searchable inventory: listed price outside the plausible band
                    "for_sale_outside_band": {"band": m["extreme_prices"]["band"],
                                              "below": m["extreme_prices"]["for_sale"]["below_band"],
                                              "above": m["extreme_prices"]["for_sale"]["above_band"],
                                              "total": m["extreme_prices"]["for_sale"]["flagged_extreme"]},
                    "retained_pct": m["scrub"]["retained_pct"]},
        "model": {"name": final["model"], "treatment": final["target_treatment"], "settings": final["settings"],
                  "tuned": final["tuned"], "selection_reason": final["selection_reason"],
                  "test": final["test"], "cv": final["cv"], "test_ci": final["test_ci"],
                  "test_global_median": final["test_global_median"],
                  "test_locality_median": final["test_locality_median"],
                  "test_zips": m["validation"]["test_zips"], "test_records": m["validation"]["test_records"],
                  "features": m["validation"]["n_features"], "cv_folds": m["validation"]["outer_folds"],
                  "transfer": transfer, "flag": m["ro1_extra"]["flag_summary"],
                  "flag_rule": m["ro1_extra"]["confidence_flag_rule"]},
        "parser": {"main": m["parser"]["main"], "template": parser,
                   "queries": m["benchmark"]["queries"], "freeform_queries": m["freeform"]["queries"],
                   "freeform_source": m["freeform"]["source"],
                   "freeform_verified": {"verified": verified["verified"], "total": verified["total"],
                                         "reportable": verified["reportable"], "scores": verified.get("scores", [])},
                   "freeform_scores": m["freeform"].get("scores_shown", []) if verified["reportable"] else [],
                   # requests written by the researcher, scored beside the free-form set (report Table 4.6)
                   "researcher_queries": {"queries": people_queries.get("queries", 0),
                                          "scores": people_queries.get("scores_shown", [])}
                   if people_queries.get("provided") else None,
                   "llm_vs_rules": m["parser"]["llm_vs_rules_reading"], "end_to_end": m["end_to_end"]},
        "ranking": {"methods": [mean[k] for k in rk["methods"]], "std": [std[k] for k in rk["methods"]],
                    "proposed": mean[proposed], "proposed_std": std[proposed], "best_baseline": best,
                    "best": mean[best], "reading": rk["proposed_vs_best_reading"],
                    # the same ranker without the per-ZIP cap: higher NDCG@10, fewer ZIP codes per list
                    "no_cap": mean.get("Proposed, no per-ZIP cap"),
                    "base_reading": rk["proposed_vs_base_reading"], "relevance": rk["relevance"],
                    "requests": rk["requests"], "personas": rk["personas"], "by_profile": rk["ndcg_by_profile"],
                    "sensitivity": {"ndcg_range_cap2": m["sensitivity"]["ndcg_range_cap2"],
                                    "best_set_cap2": m["sensitivity"]["best_set_cap2"],
                                    "declared_vs_best_reading": m["sensitivity"]["declared_vs_best_reading"],
                                    "by_cap": m["sensitivity"]["declared_by_cap"]}},
        "explanations": {"auto": [auto[v] for v in ("Template", "Grounded LLM", "Ungrounded LLM") if v in auto],
                         "judge": m["explanations"]["scores_shown"], "reading": m["explanations"]["grounding_reading"],
                         "labels": m["explanations"]["labels"], "texts": m["explanations"]["example_texts"],
                         "grounded": auto["Grounded LLM"], "ungrounded": auto["Ungrounded LLM"],
                         "grounded_judge": judge["Grounded LLM"], "ungrounded_judge": judge["Ungrounded LLM"]},
        "prototype": {"stages": m["prototype"]["stages_shown"], "measured_on": m["prototype"]["measured_on"]},
        "remaining_work": m["remaining_work"],
        # Whether people's labels were found and scored in this run, so no page has to assert it by hand.
        "human_labels": {name: bool(m.get(f"human_{name}", {}).get("provided"))
                         for name in ("queries", "relevance", "claims", "ratings")},
        # The researcher's own labels (one person, the author), as the report gives them in Sections 4.4 and 4.5.
        "researcher_labels": {
            "relevance": {k: relevance.get(k) for k in ("labelled", "weighted_kappa", "exact_agreement_pct",
                                                        "within_one_pct", "human_precision_at_10")}
            if relevance.get("provided") else None,
            "ratings": {k: ratings.get(k) for k in ("author_rated", "author_means", "round2_rated", "round2_means")}
            if ratings.get("provided") else None},
        "run": {"reference_date": m["run"]["analysis_reference_date"], "seed": m["run"]["random_seed"],
                "figures": len(m["run"]["figures"]), "tables": len(m["run"]["tables"]),
                "dataset_sha256": m["obtain"]["sha256"],
                "sold_date_span_months": m.get("sold_date_span_months_p01_p99")},
    }
