"""Tests of the Groundwork backend. Run from the web_app folder with:  python -m pytest tests -q

They need the artefacts written by Section 9.1 of the notebook. No request leaves the machine: the
language-model URL is pointed at a closed local port, so the tests also cover what the site does
when the model cannot be reached. The real API key is never read by these tests.
"""
import json
import os
import re
import tempfile
import time
from pathlib import Path

import numpy as np
import pytest

os.environ["GROUNDWORK_LLM_API_URL"] = "http://127.0.0.1:9/v1/chat/completions"      # nothing listens here
os.environ["GROUNDWORK_LLM_REQUESTS"] = "1000"

from fastapi.testclient import TestClient                                            # noqa: E402

from backend import config, data_access, llm, rag                                    # noqa: E402
from backend.main import app                                                         # noqa: E402
from backend.pipeline import STRUCT_FIELDS, engine                                   # noqa: E402

pytestmark = pytest.mark.skipif(not (config.OUTPUTS_DIR / "prototype" / "bundle.json").is_file(),
                                reason="the notebook has not written the prototype artefacts yet")
FAKE_KEY = "sk-test-not-a-real-key"


@pytest.fixture(scope="session")
def client():
    os.environ["HP_PROTOTYPE_AUDIT_DB"] = str(Path(tempfile.mkdtemp(prefix="groundwork-test-")) / "audit.db")   # not the site's own log
    with TestClient(app) as test_client:
        for _ in range(240):
            if test_client.get("/api/health").json()["status"] != "loading":
                break
            time.sleep(0.5)
        assert test_client.get("/api/health").json()["status"] == "ready"
        yield test_client


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.setattr(config, "api_key", lambda: None)


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setattr(config, "api_key", lambda: FAKE_KEY)


def events(response):
    out, event = [], None
    for line in response.text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            out.append((event, json.loads(line[5:])))
    return out


# ------------------------------------------------------------------ notebook results are passed through unchanged
def test_overview_matches_the_manifest(client):
    manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
    overview = client.get("/api/overview").json()
    assert overview["model"]["test"] == manifest["final"]["test"]
    assert overview["records"]["raw"] == manifest["obtain"]["raw_records"]
    assert overview["records"]["inventory"] == manifest["prototype_artefacts"]["listings"]
    assert overview["explanations"]["judge"] == manifest["explanations"]["scores_shown"]
    auto = {r["variant"]: r for r in manifest["explanation_auto"]["rows"]}
    assert overview["explanations"]["grounded"] == auto["Grounded LLM"]
    mean = {r["method"]: r for r in manifest["ranking"]["mean"]}
    assert overview["ranking"]["proposed"] == mean["Proposed (this study)"]
    assert overview["ranking"]["best"] == mean[manifest["ranking"]["best_baseline"]]
    assert overview["parser"]["freeform_verified"]["verified"] == manifest["freeform_verified"]["verified"]
    assert overview["title"].startswith("A Hybrid Machine Learning and LLM-Based Framework")
    assert client.get("/api/manifest").json() == manifest


def test_tables_and_figures(client):
    tables = client.get("/api/tables").json()
    assert len(tables) == len(list(config.TABLES_DIR.glob("*.csv")))
    table = client.get("/api/tables/41_held_out_test_results").json()
    assert table["column_names"][0] == "configuration" and len(table["data"]) == table["rows"] == 20
    assert client.get("/api/tables/41_held_out_test_results?format=csv").text.startswith("configuration,")
    assert client.get("/api/tables/..%2F..%2Fsecrets").status_code == 404
    assert client.get("/api/tables/nope").json()["error"]["code"] == "not_found"
    figures = client.get("/api/figures").json()
    assert len(figures) == len(list(config.FIGURES_DIR.glob("*.png")))
    image = client.get(f"/api/figures/{figures[0]['name']}?w=640")
    assert image.status_code == 200 and image.headers["content-type"] == "image/webp"
    assert client.get("/api/figures/nope").status_code == 404


# ------------------------------------------------------------------ the estimator is the notebook's pipeline
def test_estimator_rebuilds_the_stored_model_matrix():
    """Rows rebuilt from a listing's raw fields and ANOTHER listing's locality equal the notebook's matrix."""
    proto, frame = engine.proto(), engine.frame()
    groups = frame.groupby(["state", "city", "zip_code"], observed=True)["row_position"]
    first, last = groups.transform("first").to_numpy(), groups.transform("last").to_numpy()
    sample = np.random.default_rng(11).choice(len(frame), 1500, replace=False)
    rows = []
    for position in sample:
        context = last[position] if last[position] != position else first[position]
        rows.append(engine.build_rows(int(context), [frame.iloc[position][STRUCT_FIELDS].to_numpy(dtype="float64")])[0])
    rows = np.array(rows)
    assert np.array_equal(rows, proto.matrix[sample].astype("float64"))
    stored = frame["sold_status_proxy"].to_numpy()[sample]
    assert np.allclose(proto.predict_usd(rows), stored, rtol=1e-9)


def test_estimate_endpoint(client):
    body = {"state": "Washington", "city": "Seattle", "zip_code": "98103", "bed": 3, "bath": 2, "house_size": 1800}
    result = client.post("/api/estimate", json=body).json()
    position = engine.find_context("Washington", "Seattle", "98103")
    expected = engine.proto().predict_usd(engine.build_rows(position, [[3, 2, 1800, float("nan")]]))[0]
    assert result["estimate_usd"] == round(float(expected), -2)
    assert result["imputed"] == ["acre_lot"] and len(result["contributions"]) == 6
    assert result["range_usd"][0] < result["estimate_usd"] < result["range_usd"][1]
    assert client.post("/api/estimate", json={**body, "zip_code": "99999"}).status_code == 404
    bad = client.post("/api/estimate", json={**body, "bed": -1})
    assert bad.status_code == 422 and bad.json()["error"]["field"] == "bed"


# ------------------------------------------------------------------ data explorer
def test_listing_filters_sorting_and_paging(client):
    frame = engine.frame()
    everything = client.get("/api/listings?page_size=5").json()
    assert everything["total"] == everything["inventory_rows"] == len(frame)
    data = client.get("/api/listings?state=Texas&city=houston&price_max=400000&bed_min=3&sort=price&order=desc&page_size=50").json()
    expected = frame[(frame["state"] == "Texas") & (frame["city"] == "Houston") & (frame["price"] <= 400000) & (frame["bed"] >= 3)]
    assert data["total"] == len(expected) and data["summary"]["median_price"] == round(float(expected["price"].median()))
    prices = [r["price"] for r in data["rows"]]
    assert prices == sorted(prices, reverse=True) and max(prices) <= 400000
    assert all(r["bed"] >= 3 and r["city"] == "Houston" for r in data["rows"])
    assert sum(b["count"] for b in data["summary"]["histogram"]) + data["summary"]["outside_histogram"] == data["total"]
    page_two = client.get("/api/listings?state=Texas&city=houston&price_max=400000&bed_min=3&sort=price&order=desc&page_size=50&page=2").json()
    assert page_two["rows"][0]["price"] <= prices[-1] and page_two["rows"][0]["listing_id"] != data["rows"][0]["listing_id"]
    assert client.get("/api/listings?q=zzzzqq").json()["total"] == 0
    assert client.get("/api/listings?price_min=9&price_max=3").status_code == 422
    assert client.get("/api/listings?sort=evil").status_code == 422
    assert client.get("/api/listings?page_size=5000").status_code == 422
    assert len(client.get("/api/listings/columns").json()) == 12


def test_exports(client):
    csv = client.get("/api/export/listings.csv?state=Texas&city=Houston&price_max=300000")
    lines = [line for line in csv.text.strip().splitlines() if not line.startswith("#")]      # two comment lines: title, provenance
    assert csv.status_code == 200 and int(csv.headers["x-exported-rows"]) == len(lines) - 1
    for path, magic in (("listings.xlsx?state=Vermont", b"PK"), ("results.xlsx", b"PK"), ("tables.zip", b"PK"),
                        ("figures.zip", b"PK"), ("summary.pdf", b"%PDF")):
        response = client.get(f"/api/export/{path}")
        assert response.status_code == 200 and response.content.startswith(magic), path
    assert client.get("/api/export/audit.csv").text.startswith("received_at,")


# ------------------------------------------------------------------ recommendation pipeline
def test_recommend_form_path_without_a_key(client, no_key):
    response = client.post("/api/recommend", json={"manual": {"city": "seattle", "state": "Washington", "budget_max": 900000, "bed_min": 3, "distance_km": 15}})
    data = response.json()
    assert response.status_code == 200 and data["status"] == "ok" and data["explanation_mode"] == "template"
    assert 0 < len(data["listings"]) <= data["top_k"]
    assert all(l["price"] <= 900000 and l["bed"] >= 3 and l["approx_zip_distance_km"] <= 15 for l in data["listings"])
    assert all(l["estimate_low"] < l["sold_status_proxy"] < l["estimate_high"] for l in data["listings"])
    assert data["profile"] == "unspecified" and "2021" in data["data_notice"]
    zips = [l["zip_code"] for l in data["listings"]]
    assert max(zips.count(z) for z in zips) <= data["max_per_zip"]
    assert data["evidence"]["listing"]["listed_price_usd"] == int(data["listings"][0]["price"])
    scores = [l["score"] for l in data["listings"]]
    assert scores == sorted(scores, reverse=True)
    assert client.post("/api/recommend", json={"manual": {"bed_min": 3}}).json()["status"] == "needs_clarification"
    none = client.post("/api/recommend", json={"manual": {"city": "Seattle", "state": "Washington", "budget_max": 1}}).json()
    assert none["status"] in ("conflict", "no_suitable") and none["message"]
    assert none["suggestions"] or none["alternatives"]


def test_plain_english_without_a_key_names_the_variable(client, no_key):
    response = client.post("/api/recommend", json={"text": "three bedrooms in Houston, Texas"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "llm_not_configured" and "OPENAI_API_KEY" in response.json()["error"]["message"]
    chat = client.post("/api/chat", json={"messages": [{"role": "user", "content": "Which model was selected?"}]})
    assert chat.status_code == 503 and chat.json()["error"]["variable"] == "OPENAI_API_KEY"
    assert client.get("/api/health").json()["llm"]["configured"] is False


def test_language_model_unreachable(client, fake_key):
    """With a key but no reachable service, the site degrades instead of failing."""
    data = client.post("/api/recommend", json={"text": "three bedrooms in Houston, Texas"}).json()
    assert data["status"] == "parser_unavailable" and data["listings"] == []
    form = client.post("/api/recommend", json={"manual": {"city": "Houston", "state": "Texas", "bed_min": 3}}).json()
    assert form["status"] == "ok" and form["explanation_mode"] == "template"       # falls back to the fixed template
    chat = client.post("/api/chat", json={"messages": [{"role": "user", "content": "Which model was selected?"}]})
    received = events(chat)
    assert chat.status_code == 200 and received[0][0] == "sources" and len(received[0][1]["sources"]) > 0
    assert received[-1][0] == "error" and received[-1][1]["code"] == "unreachable"
    assert FAKE_KEY not in chat.text


def test_chat_validation_and_rate_limit(client, fake_key, monkeypatch):
    assert client.post("/api/chat", json={"messages": []}).status_code == 422
    assert client.post("/api/chat", json={"messages": [{"role": "assistant", "content": "hello"}]}).status_code == 422
    assert client.post("/api/chat", json={"messages": [{"role": "user", "content": "x" * 2500}]}).status_code == 422
    monkeypatch.setattr(llm, "limiter", llm.RateLimiter(2, 600))
    question = {"messages": [{"role": "user", "content": "How many records were cleaned?"}]}
    assert [client.post("/api/chat", json=question).status_code for _ in range(3)] == [200, 200, 429]
    assert "Retry-After" in client.post("/api/chat", json=question).headers


# ------------------------------------------------------------------ retrieval
def test_retrieval_finds_the_right_material():
    def titles(question):
        return " | ".join(s["title"] for s in rag.index().search(question, top=6))
    assert re.search(r"4\.9|Table 41|final", titles("Which model was selected and how accurate is it on the held-out test set?"))
    assert re.search(r"ranking|Ranking|7\.2", titles("How does the proposed ranker compare with the baselines on NDCG?"))
    assert re.search(r"explanation|8\.2|faithfulness", titles("How many unsupported claims did grounded explanations have?"))
    messages, sources = rag.build_messages([{"role": "user", "content": "What is the test RMSE?"}])
    assert messages[0]["role"] == "system" and "FACT SHEET" in messages[0]["content"]
    assert f"{data_access.manifest()['final']['test']['RMSE']:,.0f}" in messages[0]["content"]
    assert [s["n"] for s in sources] == list(range(1, len(sources) + 1))


# ------------------------------------------------------------------ security
def test_the_key_never_reaches_the_browser(client):
    real = None
    try:
        import tomllib
        real = tomllib.loads(config.STREAMLIT_SECRETS.read_text(encoding="utf-8")).get("OPENAI_API_KEY")
    except OSError:
        pass
    health = client.get("/api/health")
    assert "sk-" not in health.text
    served = [p for p in config.FRONTEND_DIR.rglob("*") if p.is_file() and p.suffix in (".html", ".js", ".css", ".svg")]
    assert served
    for path in served:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"sk-[A-Za-z0-9_-]{20,}", text), path
        assert "api.openai.com" not in text, path
        if real:
            assert real not in text, path
    assert client.get("/.env").status_code == 404 and client.get("/../.env").status_code in (400, 404)
    assert "paste-your-key-here" in (config.WEB_DIR / ".env.example").read_text(encoding="utf-8")
    page = client.get("/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------------ loopholes closed on 2026-11-17
def test_follow_up_accepts_any_profile_the_parser_can_return(client, fake_key):
    """A parsed profile has types but no ranges; sending it back with a follow-up must not be refused."""
    profile = {"city": "Houston", "state": "Texas", "zip_code": None, "budget_min": None, "budget_max": 450000.0,
               "bed_min": 25, "bath_min": None, "property_type": None, "distance_km": 800.0,
               "purchase_intent": "unspecified", "needs_clarification": False, "in_scope": True}
    response = client.post("/api/recommend", json={"text": "make it cheaper", "previous_profile": profile})
    assert response.status_code == 200 and response.json()["status"] == "parser_unavailable"


def test_form_needs_a_state_with_a_city_and_accepts_any_capitalisation(client, no_key):
    bad = client.post("/api/recommend", json={"manual": {"city": "Seattle"}})
    assert bad.status_code == 422 and bad.json()["error"]["field"] == "state"
    data = client.post("/api/recommend", json={"manual": {"city": "SEATTLE", "state": "washington", "bed_min": 3}}).json()
    assert data["status"] == "ok" and data["slots"]["state"] == "Washington" and data["slots"]["city"] == "Seattle"


def test_long_conversations_stay_within_the_limits(client, fake_key, monkeypatch):
    seen = {}
    real = rag.build_messages
    monkeypatch.setattr(rag, "build_messages", lambda history: seen.update(history=history) or real(history))
    turns = []
    for i in range(30):                                   # 60 messages: more than the server uses
        turns += [{"role": "user", "content": f"Question {i} " + "x" * 1500}, {"role": "assistant", "content": "y" * 3000}]
    turns.append({"role": "user", "content": "What is the test RMSE?"})
    assert client.post("/api/chat", json={"messages": turns}).status_code == 200
    history = seen["history"]
    assert history[0]["role"] == "user" and history[-1]["content"] == "What is the test RMSE?"
    assert len(history) <= config.CHAT_MAX_TURNS and sum(len(m["content"]) for m in history) <= config.CHAT_MAX_HISTORY_CHARS
    turns[-3]["content"] = "x" * 2500                     # an oversized earlier question is refused, not only the last one
    assert client.post("/api/chat", json={"messages": turns}).status_code == 422


def test_request_log_export_cannot_carry_a_formula(client, no_key):
    client.post("/api/recommend", json={"text": "=HYPERLINK(\"http://example.invalid\",\"x\")", "manual": {"zip_code": "98103"}})
    log = client.get("/api/export/audit.csv").text
    assert "'=HYPERLINK" in log and ",=HYPERLINK" not in log and ',"=HYPERLINK' not in log


def test_figures_revalidate_and_sizes_are_bounded(client):
    name = client.get("/api/figures").json()[0]["name"]
    first = client.get(f"/api/figures/{name}?w=641")
    assert first.status_code == 200 and "no-cache" in first.headers["cache-control"]
    assert first.headers["etag"] == client.get(f"/api/figures/{name}?w=960").headers["etag"]      # 641 is served as 960
    assert client.get(f"/api/figures/{name}?w=641", headers={"If-None-Match": first.headers["etag"]}).status_code == 304
    assert [data_access.figure_width(w) for w in (None, 160, 640, 1601, 2400)] == [1600, 320, 640, 1600, 1600]


def test_requests_under_another_host_name_are_refused(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400




def test_request_log_is_local_only_and_reports_follow_the_manifest(client):
    assert client.get("/api/export/audit.csv").status_code == 200       # the test client counts as this machine
    manifest, overview = data_access.manifest(), client.get("/api/overview").json()
    assert overview["human_labels"] == {k: bool(manifest[f"human_{k}"]["provided"]) for k in ("queries", "relevance", "claims", "ratings")}
    from backend import exports
    rows = dict((r[0], r[1]) for r in exports._summary_rows())
    assert ("tuned" if manifest["final"]["tuned"] else "untuned") in rows["Selected price model"]
    assert any(manifest["ranking"]["relevance"] in name for name in rows) and any("deterministic check" in name for name in rows)
    facts = rag.fact_sheet()
    assert "deterministic check" in facts and "Suburb" not in facts and "asking" not in facts.lower()




def test_intent_profiles_reach_the_site(client, no_key):
    """The form's purpose and family box choose the ranking profile, as in the Streamlit application."""
    base = {"city": "Houston", "state": "Texas", "budget_max": 450000}
    family = client.post("/api/recommend", json={"manual": base, "household_family": True}).json()
    assert family["status"] == "ok" and family["profile"] == "family"
    assert family["weights"].get("space_fit", 0) > 0 and all(l["bed"] >= 3 for l in family["listings"])
    invest = client.post("/api/recommend", json={"manual": {**base, "purchase_intent": "investment"}}).json()
    assert invest["profile"] == "investment" and invest["weights"]["benchmark_fit"] > family["weights"]["benchmark_fit"]


# ------------------------------------------------------------------ the same pipeline as the notebook
PARITY_REQUESTS = [  # fields as the language-model parser returned them for the three example requests
    ("A three-bedroom house under $450,000 within 15 km of downtown Houston, Texas",
     {"city": "Houston", "state": "Texas", "budget_max": 450000, "bed_min": 3, "property_type": "house", "distance_km": 15}),
    ("Looking for 2 bed 2 bath in Seattle, WA, budget up to 700k, I plan to rent it out",
     {"city": "Seattle", "state": "Washington", "budget_max": 700000, "bed_min": 2, "bath_min": 2, "purchase_intent": "investment"}),
    ("Family home in ZIP 30309 with at least 4 bedrooms under $1.2 million",
     {"zip_code": "30309", "budget_max": 1200000, "bed_min": 4}),
]


def test_search_matches_the_notebooks_own_ranking_code(client, no_key, monkeypatch):
    """The notebook's hard_filter and pipeline (cell 7.1), run unchanged, give the same top ten, scores and components."""
    import importlib.util
    import numpy as np
    spec = importlib.util.spec_from_file_location("parity", Path(__file__).resolve().parent.parent / "tools" / "notebook_parity.py")
    parity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parity)
    proto = engine.proto()
    ns = parity.notebook_namespace(proto)
    for code in parity.notebook_functions().values():
        exec(code, ns)
    blank = {k: None for k in proto.slots}
    blank.update(purchase_intent="unspecified", needs_clarification=False, in_scope=True)
    monkeypatch.setattr(config, "api_key", lambda: FAKE_KEY)
    for text, fields in PARITY_REQUESTS:
        slots = {**blank, **fields}
        monkeypatch.setattr(proto, "parse", lambda t, s=dict(slots): (dict(s), 0.0, None))
        app = client.post("/api/recommend", json={"text": text}).json()
        nb = ns["pipeline"](dict(slots), text=text)
        assert app["status"] == "ok" and app["profile"] == nb["profile"] and app["candidates"] == len(nb["scored"])
        nb_top = nb["top"].reset_index()
        assert [l["listing_id"] for l in app["listings"]] == list(nb_top["listing_id"])
        for c in ("score", "benchmark_fit", "feature_fit", "locality_fit", "confidence", "space_fit"):
            if c in nb_top:
                assert np.allclose([l[c] if l[c] is not None else np.nan for l in app["listings"]],
                                   nb_top[c].to_numpy(dtype=float), equal_nan=True), (text, c)


def test_title_navigation_map_policy_and_exports(client):
    page = client.get("/")
    assert config.TITLE in page.text
    nav = re.findall(r'data-route="(\w+)"', page.text)
    assert nav == ["overview", "search", "insights", "data", "model", "assistant", "reports"]
    policy = page.headers["Content-Security-Policy"]
    assert "connect-src 'self' https://basemaps.cartocdn.com https://tiles.basemaps.cartocdn.com" in policy and "worker-src 'self' blob:" in policy
    assert client.get("/js/views/search.js").status_code == 200 and client.get("/vendor/maplibre/maplibre-gl.js").status_code == 200
    csv_text = client.get("/api/export/listings.csv?city=Seattle&state=Washington").text
    assert csv_text.startswith(f"# {config.TITLE}")
    import io, zipfile
    archive = zipfile.ZipFile(io.BytesIO(client.get("/api/export/tables.zip").content))
    assert config.TITLE in archive.read("README.txt").decode()


def test_answer_carries_the_requested_location_for_the_map(client, no_key):
    data = client.post("/api/recommend", json={"manual": {"city": "Houston", "state": "Texas", "budget_max": 450000, "distance_km": 15}}).json()
    assert data["anchor"] and data["anchor"]["label"].startswith("Houston, Texas")
    assert all(l["latitude"] is not None for l in data["listings"])


def test_room_relaxation_names_a_lower_minimum():
    """A conflict on rooms is answered with a lower minimum that a listing meets, never with 'at most'."""
    import pandas as pd
    from backend.pipeline import core
    rest = pd.DataFrame({"bed": [1, 2, 2, 3], "bath": [1, 1, 2, 1]})
    text = core.room_relaxation({"bed_min": 5, "bath_min": 4}, rest)
    assert text.startswith("lower the minimums to 3 bedrooms and 1 bathroom") and "(1 listing " in text
    assert "at most" not in text
    assert core.room_relaxation({"bed_min": 12}, rest).startswith("lower the minimum to 3 bedrooms (1 listing ")
    assert core.room_relaxation({"bed_min": 2}, rest) is None          # already met: nothing to lower
    assert core.room_relaxation({"bed_min": 5}, rest.iloc[0:0]) is None


def test_examiner_access_code_guards_pages_and_api(client, monkeypatch):
    """With GROUNDWORK_ACCESS_CODE set, nothing is served without the code (HTTP Basic, any user name)."""
    monkeypatch.setattr(config, "access_code", lambda: "exam-code-123")
    for path in ("/", "/api/health", "/api/listings?limit=1"):
        refused = client.get(path)
        assert refused.status_code == 401, path
        assert refused.headers["www-authenticate"].startswith("Basic")
        assert refused.headers["cache-control"] == "no-store"
        assert "examiners only" in refused.text
        assert client.get(path, auth=("examiner", "wrong-code")).status_code == 401, path
    assert client.get("/api/health", headers={"Authorization": "Basic not-base64!"}).status_code == 401
    assert client.get("/api/health", auth=("examiner", "exam-code-123")).status_code == 200
    assert client.get("/", auth=("anyone", "exam-code-123")).status_code == 200


def test_site_is_open_without_an_access_code(client, monkeypatch):
    monkeypatch.setattr(config, "access_code", lambda: None)
    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code == 200


def test_access_code_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv(config.ACCESS_CODE_SETTING, "from-env")
    assert config.access_code() == "from-env"
