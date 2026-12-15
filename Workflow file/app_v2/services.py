"""Services behind the prototype application (app_v2).

There is no user-interface code in this module, so every service can be called and tested on
its own. The services read the artefacts written by Section 9 of the workflow notebook
(`House_Price_OSEMN_Workflow_v2.ipynb`) and apply the same rules as the notebook:

    parse the request  ->  intent profile  ->  hard filter  ->  score components  ->  rank  ->  evidence  ->  explain

Scoring, ranking, the intent profiles, the confidence flag, the edge-case diagnosis, the evidence object and
the template explanation come from `recsys_core.py`, the module the notebook imports, so both run the same code.

The inventory lives in an embedded SQLite database. The SQL used here is plain and portable,
so it could move to a PostgreSQL/PostGIS server by changing only the database connection.
"""
import hashlib
import inspect
import json
import os
import platform
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

import recsys_core as core

APP_DIR = Path(__file__).resolve().parent
EARTH_RADIUS_KM = 6371.0088


def artifact_dir():
    """Folder with the artefacts built by the notebook (overridable for tests)."""
    return Path(os.environ.get("HP_PROTOTYPE_ARTIFACTS", APP_DIR.parent / "osemn_outputs_v2" / "prototype"))


def audit_path():
    return Path(os.environ.get("HP_PROTOTYPE_AUDIT_DB", APP_DIR / "audit.db"))


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in kilometres between points given in degrees."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = (np.sin((p2 - p1) / 2) ** 2
         + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def usable_key(key):
    """The key, or None when it is empty or still the placeholder from secrets.toml.

    The app framework also copies top-level secrets into the environment, so the placeholder can arrive either way."""
    return key if key and "paste-your" not in key else None


def number_or_none(value, digits=0):
    if value is None or pd.isna(value):
        return None
    return int(round(value)) if digits == 0 else round(float(value), digits)


def short_hash(text):
    """First 12 hex digits of the SHA-256 of a text: a version stamp for prompts and run settings."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def validate_slots(data, schema):
    """Check a parsed reply against the query schema, field by field, as the notebook's validate_slots does.

    Returns None when the reply is valid, otherwise a short description of the first problem."""
    if not isinstance(data, dict):
        return "the reply is not a JSON object"
    if set(data) != set(schema["required"]):
        return "the reply does not have exactly the schema's fields"
    for key, rule in schema["properties"].items():
        value = data[key]
        types = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        ok = ((value is None and "null" in types)
              or ("string" in types and isinstance(value, str))
              or ("boolean" in types and isinstance(value, bool))
              or ("integer" in types and is_number and isinstance(value, int))
              or ("number" in types and is_number))
        if not ok:
            return f"{key} has the wrong type"
        if "enum" in rule and value not in rule["enum"]:
            return f"{key} is not one of the allowed values"
    return None


SCHEMA_ERROR = "the reply did not match the schema"


class Prototype:
    """Loads the artefacts once and exposes the pipeline services."""

    def __init__(self, directory=None, api_key=None):
        self.dir = Path(directory or artifact_dir())
        self.bundle = json.loads((self.dir / "bundle.json").read_text(encoding="utf-8"))
        self.slots, self.flags = self.bundle["slots"], self.bundle["flags"]
        self.weights = self.bundle["rank_weights"]
        self.profiles = self.bundle.get("intent_profiles", core.INTENT_PROFILES)
        self.flag_rule = self.bundle.get("flag_rule", core.DEFAULT_FLAG_RULE)
        self.top_k, self.max_per_zip = self.bundle["top_k"], self.bundle["max_per_zip"]
        self.feature_names = self.bundle["feature_names"]
        self.api_key = usable_key(api_key) or usable_key(os.environ.get("OPENAI_API_KEY"))
        self._lock = threading.Lock()
        self.db = sqlite3.connect(f"file:{(self.dir / 'property.db').as_posix()}?mode=ro", uri=True,
                                  check_same_thread=False)
        self.zip_area = pd.read_sql_query("SELECT * FROM zip_area", self.db, dtype={"zip_code": str}
                                          ).set_index("zip_code")
        self.city_centre = pd.read_sql_query("SELECT * FROM city_centre", self.db).set_index(["state", "city"])
        self.inventory_rows = int(self.db.execute("SELECT COUNT(*) FROM listing").fetchone()[0])
        self.price = joblib.load(self.dir / "price_model.joblib")
        with np.load(self.dir / "inventory_matrix.npz") as arrays:     # closed at once, so the notebook can rewrite it
            self.matrix, self.background = arrays["matrix"], arrays["background"].astype("float64")
        self._rng = np.random.default_rng(42)
        self.model_run = self.describe_run()
        self.model_run_id = short_hash(json.dumps(self.model_run, sort_keys=True, default=str))
        self.audit = Audit(audit_path(), {**self.model_run, "model_run_id": self.model_run_id})

    SHAP_PERMUTATIONS = 60

    def describe_run(self):
        """What produced every answer: the notebook's model run, split and libraries, plus this app's settings.

        Everything comes from the artefacts the notebook wrote (bundle.json and the results manifest),
        so nothing here is typed by hand."""
        run = dict(self.bundle.get("model_run", {}))
        manifest_path = self.dir.parent / "results_manifest.json"
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            split = manifest.get("validation", {})
            run["split_definition"] = {k: split[k] for k in (
                "group_column", "test_size", "outer_folds", "inner_folds", "dev_records", "dev_zips",
                "test_records", "test_zips") if k in split}
            run["training_libraries"] = manifest.get("environment", {})
        run["features"] = list(self.feature_names)
        run["shap_method"] = (f"permutation sampling of the US-dollar prediction, {self.SHAP_PERMUTATIONS} feature "
                              "orders per explanation, background rows from the training data")
        run["app_libraries"] = {"python": platform.python_version(), "pandas": pd.__version__,
                                "numpy": np.__version__, "joblib": joblib.__version__}
        run["rank_weights"] = self.weights
        run["top_k"], run["max_per_zip"] = self.top_k, self.max_per_zip
        run["llm_model"] = self.bundle.get("llm_model")
        run["prompt_versions"] = {"parser": short_hash(self.bundle["parser_instructions"]),
                                  "grounded_explanation": short_hash(self.bundle["grounded_instructions"]),
                                  "template_explanation": short_hash(inspect.getsource(core.template_explanation))}
        run["intent_profiles"] = self.profiles
        run["flag_rule"] = self.flag_rule
        return run

    @property
    def llm_ready(self):
        return bool(self.api_key)

    # ------------------------------------------------------------------ language model
    def _chat(self, messages, schema=None, schema_name="output", max_tokens=400):
        """One live chat completion at temperature 0. Returns (text or None, seconds, error or None)."""
        if not self.api_key:
            return None, 0.0, "no API key configured"
        payload = {"model": self.bundle["llm_model"], "temperature": 0, "seed": 42, "messages": messages,
                   "max_completion_tokens": max_tokens}
        if schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": schema_name, "strict": True, "schema": schema}}
        request = urllib.request.Request(
            self.bundle["llm_api_url"], data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"})
        started, error = time.perf_counter(), None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    body = json.loads(response.read())
                return body["choices"][0]["message"]["content"], time.perf_counter() - started, None
            except urllib.error.HTTPError as exc:
                error = f"HTTP {exc.code}"
                if exc.code not in (408, 409, 429, 500, 502, 503, 504):
                    break
            except Exception as exc:                                  # network errors, timeouts
                error = type(exc).__name__
            time.sleep(1 + attempt)
        return None, time.perf_counter() - started, error

    def parse(self, text):
        """Turn an English request into validated slots. Returns (slots or None, seconds, error)."""
        content, seconds, error = self._chat(
            [{"role": "system", "content": self.bundle["parser_instructions"]}, {"role": "user", "content": text}],
            schema=self.bundle["query_schema"], schema_name="home_query", max_tokens=300)
        if content is None:
            return None, seconds, error
        try:
            data = json.loads(content)
        except ValueError:
            return None, seconds, f"{SCHEMA_ERROR}: it is not valid JSON"
        problem = validate_slots(data, self.bundle["query_schema"])
        if problem:
            return None, seconds, f"{SCHEMA_ERROR}: {problem}"
        return data, seconds, None

    # ------------------------------------------------------------------ retrieval
    def resolve_anchor(self, slots):
        """Centre of the requested place: the ZIP centroid, or the centre of the city's listings."""
        zip_code = slots.get("zip_code")
        if zip_code and zip_code in self.zip_area.index:
            lat, lon = self.zip_area.loc[zip_code, ["latitude", "longitude"]]
            if not pd.isna(lat):
                return float(lat), float(lon)
        key = (slots.get("state"), slots.get("city"))
        if key in self.city_centre.index:
            return tuple(float(v) for v in self.city_centre.loc[key, ["latitude", "longitude"]])
        return None

    def location_problem(self, slots):
        """None when the requested place can be found; otherwise the clarification question to ask.

        A place is never guessed: an unknown ZIP code, a city without its state, a city that is not in
        the data, or a distance limit around a place that cannot be put on the map all lead to a question."""
        zip_code, city, state = slots.get("zip_code"), slots.get("city"), slots.get("state")
        if zip_code:
            if zip_code not in self.zip_area.index:
                return f"I could not find ZIP code {zip_code}. Please check it, or name a city and state instead."
            place = f"ZIP code {zip_code}"
        else:
            if not state:
                return f"Which state is {city} in? Please name the state as well, or give a ZIP code."
            with self._lock:
                known = self.db.execute("SELECT 1 FROM listing WHERE state = ? AND city = ? LIMIT 1",
                                        (state, city)).fetchone()
            if known is None and (state, city) not in self.city_centre.index:
                return (f"I could not find {city}, {state} among the places in the data. Please check the "
                        "spelling, or give a ZIP code.")
            place = f"{city}, {state}"
        if slots.get("distance_km") is not None and (
                not self.bundle["has_coordinates"] or self.resolve_anchor(slots) is None):
            return (f"I cannot place {place} on the map, so I cannot measure a {slots['distance_km']:g} km "
                    "distance from it. Please give a nearby city or a ZIP code, or drop the distance limit.")
        return None

    def hard_filter(self, slots):
        """Stage one. Listings that satisfy every stated hard constraint; a missing value never passes.

        Every candidate gets the approximate ZIP-level distance to the requested place (ZIP centroids)."""
        where, params = [], []
        anchor = self.resolve_anchor(slots) if self.bundle["has_coordinates"] else None
        if slots.get("distance_km") is not None and anchor is None:
            return self._empty()
        if slots.get("distance_km") is not None:
            located = self.zip_area[self.zip_area["latitude"].notna() & (self.zip_area["listings"] > 0)]
            distance = pd.Series(core.haversine_km(located["latitude"].to_numpy(), located["longitude"].to_numpy(),
                                                   *anchor), index=located.index)
            inside = distance[distance <= slots["distance_km"]]
            if inside.empty:
                return self._empty()
            where.append(f"zip_code IN ({','.join('?' * len(inside))})")
            params += list(inside.index)
        elif slots.get("zip_code"):
            where.append("zip_code = ?")
            params.append(slots["zip_code"])
        else:
            where.append("state = ? AND city = ?")
            params += [slots.get("state"), slots.get("city")]
        for field, clause in (("budget_max", "price <= ?"), ("budget_min", "price >= ?"),
                              ("bed_min", "bed >= ?"), ("bath_min", "bath >= ?")):
            if slots.get(field) is not None:
                where.append(clause)
                params.append(slots[field])
        with self._lock:
            found = pd.read_sql_query("SELECT * FROM listing WHERE " + " AND ".join(where) + " ORDER BY row_position",
                                      self.db, params=params, dtype={"zip_code": str})
        return self._with_context(found, anchor)

    def _with_context(self, found, anchor):
        found = found.copy()
        found["latitude"] = found["zip_code"].map(self.zip_area["latitude"])
        found["longitude"] = found["zip_code"].map(self.zip_area["longitude"])
        found["zip_median_asking"] = found["zip_code"].map(self.zip_area["median_asking"]).astype(float)
        found["sold_records_in_zip"] = found["zip_code"].map(self.zip_area["sold_records"]).astype(float).fillna(0.0)
        return core.add_approx_distance(found, anchor)

    def _empty(self):
        with self._lock:
            frame = pd.read_sql_query("SELECT * FROM listing WHERE 0", self.db, dtype={"zip_code": str})
        return self._with_context(frame, None)

    # ------------------------------------------------------------------ scoring and ranking (shared core)
    def score(self, candidates, slots, profile):
        return core.score_candidates(candidates, slots, self.profiles[profile]["weights"], self.flag_rule)

    def rank(self, scored):
        """Stage two. Highest score first, with at most `max_per_zip` listings per ZIP code."""
        return core.rank(scored, self.top_k, self.max_per_zip)

    # ------------------------------------------------------------------ evidence and explanation
    def predict_usd(self, matrix):
        """Selected price model, from the model matrix to US dollars."""
        frame = pd.DataFrame(matrix, columns=self.feature_names)
        out = np.asarray(self.price["model"].predict(frame), dtype="float64")
        if self.price["treatment"] == "log1p":
            out = np.expm1(out)
        elif self.price["treatment"] == "log1p + smearing":
            out = np.exp(out) * self.price["smear"] - 1
        return np.clip(out, self.price["y_min"], self.price["y_max"])

    def top_contributions(self, row, n_permutations=None, top=3):
        """SHAP values of one prediction by permutation sampling (as in the notebook)."""
        n_permutations = n_permutations or self.SHAP_PERMUTATIONS
        x = np.asarray(row, dtype="float64")
        phi = np.zeros(len(x))
        for _ in range(n_permutations):
            current = self.background[int(self._rng.integers(len(self.background)))].copy()
            previous = self.predict_usd(current[None, :])[0]
            order = self._rng.permutation(len(x))
            steps = np.repeat(current[None, :], len(x), axis=0)
            for position, j in enumerate(order):
                current[j] = x[j]
                steps[position] = current
            values = self.predict_usd(steps)
            phi[order] += np.diff(np.concatenate([[previous], values]))
        phi /= n_permutations
        best = np.argsort(-np.abs(phi))[:top]
        return [{"feature": self.feature_names[j], "contribution_usd": int(round(phi[j], -2))} for j in best]

    def build_evidence(self, slots, listing, profile, notes=()):
        """The only facts the explanation may use (shared builder in recsys_core)."""
        return core.evidence_object(slots, listing, profile, self.profiles[profile]["weights"],
                                    self.bundle["typical_error_pct"],
                                    self.top_contributions(self.matrix[int(listing["row_position"])]),
                                    listing["price_evidence_level"], notes)

    template_explanation = staticmethod(core.template_explanation)

    def explain(self, evidence):
        """Grounded explanation from the evidence object alone. Returns (text, mode, seconds)."""
        content, seconds, _ = self._chat(
            [{"role": "system", "content": self.bundle["grounded_instructions"]},
             {"role": "user", "content": json.dumps(evidence)}], max_tokens=400)
        if content:
            return content, "grounded LLM", seconds
        return core.template_explanation(evidence), "template", seconds

    # ------------------------------------------------------------------ one request, end to end
    def merge_follow_up(self, previous, new):
        """A follow-up such as 'make it under 700k' updates the confirmed profile instead of restarting."""
        if not previous or not new or not new.get("in_scope") or new.get("city") or new.get("zip_code"):
            return new, False
        merged = dict(previous)
        changed = False
        for slot in self.slots:
            value = new.get(slot)
            if value is not None and not (slot == "purchase_intent" and value == "unspecified"):
                merged[slot], changed = value, True
        if not changed:
            return new, False
        lo, hi = merged.get("budget_min"), merged.get("budget_max")
        merged["needs_clarification"] = bool(lo is not None and hi is not None and lo > hi)
        merged["in_scope"] = True
        return merged, True

    def respond(self, text, previous_profile=None, manual_slots=None, session_id=None, household_family=None):
        """Run the pipeline for one message. Every stage is timed and the result is written to the audit log.

        status: ok | needs_clarification | out_of_scope | conflict | no_suitable | parser_unavailable"""
        timings, started = {}, time.perf_counter()
        result = {"text": text, "status": "ok", "slots": None, "effective_slots": None, "profile": None,
                  "profile_notes": [], "top": None, "evidence": None, "explanation": None,
                  "explanation_mode": None, "parser_mode": None, "candidates": 0, "follow_up": False,
                  "message": None, "suggestions": [], "alternatives": None, "timings": timings,
                  "schema_valid": None, "validation_error": None, "constraint_flags": None, "prompt_version": None}
        if manual_slots is not None:
            slots, timings["parse_s"], result["parser_mode"] = manual_slots, 0.0, "entered by hand"
        else:
            slots, timings["parse_s"], error = self.parse(text)
            result["parser_mode"] = "LLM, strict schema"
            if slots is None:
                result.update(status="parser_unavailable", message=error)
            if slots is not None or (error or "").startswith(SCHEMA_ERROR):   # None: the model never answered
                result["schema_valid"] = slots is not None
                result["validation_error"] = None if slots is not None else error
        if slots is not None and manual_slots is None:
            slots, result["follow_up"] = self.merge_follow_up(previous_profile, slots)
        result["slots"] = slots
        if slots is not None:
            if not slots.get("in_scope", True):
                result["status"] = "out_of_scope"
            elif slots.get("needs_clarification") or not (slots.get("city") or slots.get("zip_code")):
                result.update(status="needs_clarification", message=core.clarification_message(slots))
            else:
                problem = self.location_problem(slots)
                if problem:
                    result.update(status="needs_clarification", message=problem)
        if result["status"] == "ok":
            profile = core.resolve_profile(slots, None if manual_slots is not None else text, household_family)
            effective, notes = core.apply_profile_filters(slots, profile)
            result.update(profile=profile, profile_notes=notes, effective_slots=effective,
                          constraint_flags=self.constraint_flags(effective, profile, notes,
                                                                 None if manual_slots is not None else text))
            t = time.perf_counter()
            found = self.hard_filter(effective)
            timings["filter_s"] = time.perf_counter() - t
            result["candidates"] = int(len(found))
            if found.empty:
                diag = core.diagnose_no_match(effective, self.hard_filter)
                result.update(status=diag["kind"], message=diag["message"], suggestions=diag["suggestions"],
                              alternatives=diag["alternatives"])
            else:
                t = time.perf_counter()
                scored = self.score(found, effective, profile)
                timings["score_s"] = time.perf_counter() - t
                t = time.perf_counter()
                top = self.rank(scored)
                timings["rank_s"] = time.perf_counter() - t
                t = time.perf_counter()
                evidence = self.build_evidence(effective, top.iloc[0], profile, notes)
                timings["evidence_s"] = time.perf_counter() - t
                if manual_slots is not None and not self.llm_ready:
                    explanation, mode, timings["explain_s"] = core.template_explanation(evidence), "template", 0.0
                else:
                    explanation, mode, timings["explain_s"] = self.explain(evidence)
                prompt = "grounded_explanation" if mode == "grounded LLM" else "template_explanation"
                result.update(top=top, evidence=evidence, explanation=explanation, explanation_mode=mode,
                              prompt_version=f"{prompt}:{self.model_run['prompt_versions'][prompt]}")
        timings["total_s"] = time.perf_counter() - started
        result["query_id"] = self.audit.record(session_id, result, self.model_run_id)
        return result

    @staticmethod
    def constraint_flags(slots, profile="unspecified", notes=(), text=None):
        """How each stated requirement was used: a hard filter, a ranking change, or parsed but not applied.

        A limit the query schema cannot hold (a maximum number of rooms, a pool, schools ...) is not extracted by
        the parser; when the request states one, the flags say it was read but not applied."""
        flags = {}
        if slots.get("zip_code") or slots.get("city"):
            flags["location"] = "hard filter (ZIP code, or city and state)"
        for slot in ("budget_min", "budget_max", "bed_min", "bath_min", "distance_km"):
            if slots.get(slot) is not None:
                flags[slot] = "hard filter (a missing listing value never passes)"
        for note in notes:
            flags["implied by intent"] = note
        if slots.get("property_type"):
            flags["property_type"] = "parsed, not applied: the data has no property-type field"
        unsupported = core.unsupported_limits(text)
        if unsupported:
            flags["not applied"] = ("read in the request but not applied, because the search has no field for "
                                    + "; ".join(unsupported))
        flags["intent profile"] = f"{profile}: {core.INTENT_PROFILES[profile]['summary']}"
        flags["ranking"] = "soft: weighted, min-max normalised components (see the ranking table)"
        return flags

    def replay(self, query_id):
        """Recreate a logged recommendation from its stored slots and compare it with what was logged."""
        with self.audit._connect() as con:
            row = con.execute("SELECT slots_json, status, model_run_id, profile FROM parsed_profile WHERE query_id = ?",
                              (query_id,)).fetchone()
            stored = [r[0] for r in con.execute(
                "SELECT listing_id FROM recommendation WHERE query_id = ? ORDER BY rank", (query_id,))]
        if row is None:
            raise KeyError(f"no logged query {query_id}")
        slots_json, status, run_id, profile = row
        replayed = []
        if status == "ok" and slots_json:
            slots, _ = core.apply_profile_filters(json.loads(slots_json), profile or "unspecified")
            found = self.hard_filter(slots)
            if not found.empty:
                replayed = [int(v) for v in self.rank(self.score(found, slots, profile or "unspecified"))["listing_id"]]
        return {"query_id": query_id, "stored": stored, "replayed": replayed, "identical": stored == replayed,
                "same_model_run": run_id == self.model_run_id}


class Audit:
    """Append-only record of what the prototype was asked and what it answered."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS model_run (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS user_query (query_id TEXT PRIMARY KEY, session_id TEXT, received_at TEXT, text TEXT);
    CREATE TABLE IF NOT EXISTS parsed_profile (query_id TEXT, parser_mode TEXT, status TEXT, follow_up INTEGER,
                                               slots_json TEXT);
    CREATE TABLE IF NOT EXISTS recommendation (query_id TEXT, rank INTEGER, listing_id INTEGER, score REAL,
        benchmark_fit REAL, feature_fit REAL, locality_fit REAL, confidence REAL, asking_price REAL,
        sold_status_proxy REAL);
    CREATE TABLE IF NOT EXISTS explanation (query_id TEXT, listing_id INTEGER, mode TEXT, text TEXT,
                                            evidence_json TEXT);
    CREATE TABLE IF NOT EXISTS latency_log (query_id TEXT, status TEXT, candidates INTEGER, parse_s REAL,
        filter_s REAL, score_s REAL, rank_s REAL, evidence_s REAL, explain_s REAL, total_s REAL);
    """

    # Columns added after the first version of the log. They are added to an existing audit.db in place,
    # so earlier records are kept (with these fields empty).
    ADDED_COLUMNS = {
        "parsed_profile": [("schema_valid", "INTEGER"), ("validation_error", "TEXT"), ("model_run_id", "TEXT"),
                           ("profile", "TEXT")],
        "recommendation": [("constraint_flags", "TEXT")],
        "explanation": [("prompt_version", "TEXT")],
    }

    def __init__(self, path, model_run):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as con:
            con.executescript(self.SCHEMA)
            for table, columns in self.ADDED_COLUMNS.items():
                present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns:
                    if name not in present:
                        con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            con.executemany("INSERT OR REPLACE INTO model_run VALUES (?, ?)",
                            [(str(k), json.dumps(v)) for k, v in model_run.items()])

    def _connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def record(self, session_id, result, model_run_id=None):
        query_id = uuid.uuid4().hex
        t = result["timings"]
        valid = result.get("schema_valid")
        with self._lock, self._connect() as con:
            con.execute("INSERT INTO user_query (query_id, session_id, received_at, text) VALUES (?, ?, ?, ?)",
                        (query_id, session_id, time.strftime("%Y-%m-%dT%H:%M:%S"), result["text"]))
            con.execute("INSERT INTO parsed_profile (query_id, parser_mode, status, follow_up, slots_json, "
                        "schema_valid, validation_error, model_run_id, profile) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (query_id, result["parser_mode"], result["status"], int(result["follow_up"]),
                         json.dumps(result["slots"]), None if valid is None else int(valid),
                         result.get("validation_error"), model_run_id, result.get("profile")))
            if result["top"] is not None:
                flags = json.dumps(result.get("constraint_flags"))
                con.executemany(
                    "INSERT INTO recommendation (query_id, rank, listing_id, score, benchmark_fit, feature_fit, "
                    "locality_fit, confidence, asking_price, sold_status_proxy, constraint_flags) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(query_id, rank, int(row.listing_id), float(row.score), float(row.benchmark_fit),
                      float(row.feature_fit), float(row.locality_fit), float(row.confidence), float(row.price),
                      float(row.sold_status_proxy), flags)
                     for rank, row in enumerate(result["top"].itertuples(), start=1)])
                con.execute("INSERT INTO explanation (query_id, listing_id, mode, text, evidence_json, prompt_version) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (query_id, int(result["top"].iloc[0]["listing_id"]), result["explanation_mode"],
                             result["explanation"], json.dumps(result["evidence"]), result.get("prompt_version")))
            con.execute("INSERT INTO latency_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (query_id, result["status"], result["candidates"], t.get("parse_s"), t.get("filter_s"),
                         t.get("score_s"), t.get("rank_s"), t.get("evidence_s"), t.get("explain_s"), t.get("total_s")))
        return query_id
