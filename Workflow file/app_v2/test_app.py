"""Tests for the prototype application (app_v2). Run with:  python -m pytest test_app.py -p no:cacheprovider

Most tests need the artefacts written by Section 9.1 of House_Price_OSEMN_Workflow_v2.ipynb
(HP_PROTOTYPE_ARTIFACTS, by default ../osemn_outputs_v2/prototype). No API key is used: the form path and the
template explanation are tested. The tests of recsys_core at the end need no artefacts."""
import json
import os
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import services

HERE = Path(__file__).parent
needs_artefacts = pytest.mark.skipif(not (services.artifact_dir() / "bundle.json").is_file(),
                                     reason="the notebook has not written the prototype artefacts yet")


@pytest.fixture(autouse=True)
def no_key_and_scratch_audit(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("HP_PROTOTYPE_AUDIT_DB", str(tmp_path / "audit.db"))


def busiest_city(proto):
    row = proto.db.execute("SELECT state, city, COUNT(*) n FROM listing GROUP BY state, city ORDER BY n DESC "
                           "LIMIT 1").fetchone()
    return row[0], row[1]


@needs_artefacts
def test_services_without_a_key():
    proto = services.Prototype(api_key="")
    state, city = busiest_city(proto)
    slots = {s: None for s in proto.slots}
    slots.update(city=city, state=state, bed_min=3, budget_max=600_000.0, purchase_intent="unspecified",
                 needs_clarification=False, in_scope=True)
    result = proto.respond("form", manual_slots=slots)
    assert result["status"] == "ok"
    top = result["top"]
    assert 0 < len(top) <= proto.top_k
    assert (top["price"] <= 600_000).all() and (top["bed"] >= 3).all()          # hard constraints hold
    assert top.groupby("zip_code").size().max() <= proto.max_per_zip           # diversity cap holds
    assert result["explanation_mode"] == "template"
    assert result["evidence"]["listing"]["listed_price_usd"] == int(top.iloc[0]["price"])


@needs_artefacts
def test_clarification_and_follow_up():
    proto = services.Prototype(api_key="")
    previous = {s: None for s in proto.slots}
    state, city = busiest_city(proto)
    previous.update(city=city, state=state, bed_min=3, budget_max=600_000.0, purchase_intent="unspecified",
                    needs_clarification=False, in_scope=True)
    follow = dict.fromkeys(proto.slots)
    follow.update(budget_max=500_000.0, purchase_intent="unspecified", needs_clarification=True, in_scope=True)
    merged, changed = proto.merge_follow_up(previous, follow)
    assert changed and merged["budget_max"] == 500_000.0 and merged["city"] == city
    assert merged["needs_clarification"] is False
    missing = {s: None for s in proto.slots}
    missing.update(bed_min=3, purchase_intent="unspecified", needs_clarification=False, in_scope=True)
    assert proto.respond("no place", manual_slots=missing)["status"] == "needs_clarification"


@needs_artefacts
def test_page_form_path():
    proto = services.Prototype(api_key="")
    state, city = busiest_city(proto)
    at = AppTest.from_file(str(HERE / "app.py"), default_timeout=120).run()
    assert not at.exception
    at.text_input(key="m_city").set_value(city)
    at.text_input(key="m_state").set_value(state)
    at.number_input(key="m_budget").set_value(600_000)
    at.number_input(key="m_bed").set_value(3)
    at.form_submit_button[0].click().run()
    assert not at.exception
    assert len(at.dataframe) == 2 and len(at.dataframe[0].value) > 0         # listings, then score components
    assert "estimate_range" in at.dataframe[0].value.columns
    assert set(proto.weights) <= set(at.dataframe[1].value.columns)
    assert any("financial advice" in c.value and "audit log" in c.value for c in at.caption)
    assert any("do not reflect current market prices" in w.value for w in at.warning)   # data notice


def slots_for(proto, **values):
    slots = {s: None for s in proto.slots}
    slots.update(purchase_intent="unspecified", needs_clarification=False, in_scope=True)
    slots.update(values)
    return slots


@needs_artefacts
def test_unresolvable_places_get_a_question_not_a_guess():
    proto = services.Prototype(api_key="")
    state, city = busiest_city(proto)
    for slots, words in ((slots_for(proto, city=city), "Which state"),
                         (slots_for(proto, city="Nowhereville", state=state), "could not find"),
                         (slots_for(proto, zip_code="00000"), "could not find ZIP code")):
        result = proto.respond("place", manual_slots=slots)
        assert result["status"] == "needs_clarification" and words in result["message"]
        assert result["top"] is None


@needs_artefacts
def test_a_distance_limit_is_never_dropped():
    proto = services.Prototype(api_key="")
    # a city with listings but no map position: the old code fell back to the city name and ignored the limit
    centres = set(proto.city_centre.index)
    unplaced = next(r for r in proto.db.execute("SELECT DISTINCT state, city FROM listing") if r not in centres)
    slots = slots_for(proto, state=unplaced[0], city=unplaced[1], distance_km=10.0)
    result = proto.respond("near", manual_slots=slots)
    assert result["status"] == "needs_clarification" and "cannot place" in result["message"]
    assert proto.hard_filter(slots).empty
    assert proto.respond("in", manual_slots=slots_for(proto, state=unplaced[0], city=unplaced[1]))["status"] == "ok"


@needs_artefacts
def test_parser_replies_are_validated_like_the_notebook():
    proto = services.Prototype(api_key="")
    schema = proto.bundle["query_schema"]
    assert services.validate_slots(slots_for(proto, city="Austin", state="Texas", bed_min=3,
                                             budget_max=450_000), schema) is None
    assert "bed_min" in services.validate_slots(slots_for(proto, bed_min="3"), schema)
    assert "property_type" in services.validate_slots(slots_for(proto, property_type="castle"), schema)
    assert "purchase_intent" in services.validate_slots(slots_for(proto, purchase_intent="maybe"), schema)
    assert "exactly" in services.validate_slots({"city": "Austin"}, schema)
    assert services.validate_slots(slots_for(proto, needs_clarification="no"), schema)


@needs_artefacts
def test_audit_log_upgrade_and_replay(tmp_path, monkeypatch):
    # an audit.db written by the first version of the prototype keeps its rows and gains the new columns
    old = tmp_path / "old_audit.db"
    with sqlite3.connect(old) as con:
        con.executescript(services.Audit.SCHEMA)
        con.execute("INSERT INTO user_query VALUES ('q0', 's', '2026-11-13T00:00:00', 'old request')")
    con.close()
    monkeypatch.setenv("HP_PROTOTYPE_AUDIT_DB", str(old))
    proto = services.Prototype(api_key="")
    state, city = busiest_city(proto)
    result = proto.respond("form", manual_slots=slots_for(proto, city=city, state=state, bed_min=3,
                                                          budget_max=600_000.0))
    with sqlite3.connect(old) as con:
        assert con.execute("SELECT COUNT(*) FROM user_query").fetchone()[0] == 2
        for table, columns in services.Audit.ADDED_COLUMNS.items():
            present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            assert {name for name, _ in columns} <= present
        flags, = con.execute("SELECT constraint_flags FROM recommendation WHERE query_id = ? AND rank = 1",
                             (result["query_id"],)).fetchone()
        version, = con.execute("SELECT prompt_version FROM explanation WHERE query_id = ?",
                               (result["query_id"],)).fetchone()
        run = dict(con.execute("SELECT key, value FROM model_run"))
    con.close()
    assert json.loads(flags)["budget_max"].startswith("hard") and version.startswith("template_explanation:")
    assert {"split_definition", "features", "shap_method", "app_libraries", "prompt_versions"} <= set(run)
    replay = proto.replay(result["query_id"])
    assert replay["identical"] and replay["same_model_run"] and len(replay["stored"]) > 0


# ---------------------------------------------------------------- recsys_core (no artefacts needed)
import numpy as np
import pandas as pd

import recsys_core as core


def toy_candidates(n=40, seed=1):
    rng = np.random.default_rng(seed)
    proxy = rng.uniform(200_000, 600_000, n)
    return pd.DataFrame({
        "price": proxy * rng.uniform(0.7, 1.3, n), "sold_status_proxy": proxy,
        "bed": rng.integers(1, 6, n).astype(float), "bath": rng.integers(1, 4, n).astype(float),
        "house_size": rng.uniform(800, 3500, n), "acre_lot": rng.uniform(0.05, 1.0, n),
        "zip_code": [f"{77000 + i % 8}" for i in range(n)], "latitude": 29.7 + rng.uniform(-0.2, 0.2, n),
        "longitude": -95.3 + rng.uniform(-0.2, 0.2, n), "zip_median_asking": rng.uniform(250_000, 450_000, n),
        "sold_records_in_zip": rng.integers(0, 300, n).astype(float)})


def test_components_are_min_max_normalised_and_weights_sum_to_one():
    c = core.add_approx_distance(toy_candidates(), (29.76, -95.37))
    scored = core.score_candidates(c, {"budget_max": 500_000, "bed_min": 2, "distance_km": 30})
    for name in core.COMPONENT_LABELS:
        assert scored[name].min() >= 0 and scored[name].max() <= 1
    for profile in core.INTENT_PROFILES.values():
        assert abs(sum(core.normalised(profile["weights"]).values()) - 1) < 1e-9


def test_cap_and_intent_change_the_list():
    c = core.add_approx_distance(toy_candidates(), (29.76, -95.37))
    slots = {"budget_max": 500_000, "bed_min": 2, "distance_km": 30}
    top = core.recommend(c, slots, "unspecified", max_per_zip=2)
    assert top.groupby("zip_code").size().max() <= 2 and len(top) == core.TOP_K
    lists = {p: set(core.recommend(c, slots, p).index) for p in ("investment", "owner_occupier")}
    assert lists["investment"] != lists["owner_occupier"]


def test_family_profile_implies_three_bedrooms_only_when_none_stated():
    assert core.resolve_profile({"purchase_intent": "owner_occupier"}, "a home for my family") == "family"
    assert core.resolve_profile({"purchase_intent": "investment"}, "for my family") == "investment"
    slots, notes = core.apply_profile_filters({"bed_min": None}, "family")
    assert slots["bed_min"] == 3 and notes
    slots, notes = core.apply_profile_filters({"bed_min": 2}, "family")
    assert slots["bed_min"] == 2 and not notes


def test_flagged_listing_gains_nothing_from_a_low_price():
    c = toy_candidates(4)
    c["sold_status_proxy"], c["price"] = [50_000, 300_000, 300_000, 300_000], [30_000, 290_000, 300_000, 310_000]
    raw = core.raw_components(c, {"budget_max": 400_000})
    assert raw.loc[0, "high_error_segment"] and raw.loc[0, "raw_benchmark_fit"] == 0


def test_no_match_diagnosis_tells_conflict_from_no_suitable():
    c = toy_candidates(60)
    search = lambda s: c[((s.get("budget_max") is None) | (c["price"] <= (s.get("budget_max") or 0)))
                         & ((s.get("bed_min") is None) | (c["bed"] >= (s.get("bed_min") or 0)))]
    cheapest, most_beds = c["price"].min(), c["bed"].max()
    conflict = core.diagnose_no_match({"budget_max": cheapest, "bed_min": most_beds + 0}, lambda s: search(s).iloc[0:0]
                                      if s.get("budget_max") is not None and s.get("bed_min") is not None else search(s))
    assert conflict["kind"] == "conflict" and conflict["suggestions"]
    none = core.diagnose_no_match({"bed_min": 99}, search)
    assert none["kind"] == "no_suitable" and len(none["alternatives"]) > 0


def test_limits_the_schema_cannot_hold_are_reported_not_applied():
    said = core.unsupported_limits("Can you find an apartment to buy in Boca Raton, Florida, ZIP 33432? "
                                   "I don't need more than one bedroom and I have $310,000 to spend.")
    assert said == ["a maximum number of rooms"]
    assert core.unsupported_limits("Houses in Dallas, Texas with a pool and a big yard, at least 4 bedrooms") == [
        "a pool", "a yard or garden"]
    for fine in ("townhouse 3 bed 2 bath max 475k", "want 3 beds min 2 bath", "a condo in Miami Beach, FL", None):
        assert core.unsupported_limits(fine) == []
    flags = services.Prototype.constraint_flags({"city": "Boca Raton", "budget_max": 310000.0}, text="no more than 2 bedrooms")
    assert flags["not applied"].endswith("no field for a maximum number of rooms")
    assert "not applied" not in services.Prototype.constraint_flags({"city": "Boca Raton"}, text="at least 2 bedrooms")
