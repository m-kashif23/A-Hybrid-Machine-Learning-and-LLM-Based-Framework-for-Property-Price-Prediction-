"""Shared recommendation core for the notebook (House_Price_OSEMN_Workflow_v2.ipynb) and the app (app_v2).

Both import this module, so the ranking that the notebook evaluates is the ranking the app serves.
Nothing here talks to a database or a language model. The caller supplies the candidate listings that
passed the hard filter, with these columns:

    price                  listed price (observation date unknown), USD
    sold_status_proxy      model estimate of a sold-status price (proxy, 2021-2022), USD
    bed, bath, house_size, acre_lot
    zip_code, latitude, longitude          (ZIP-centroid coordinates)
    zip_median_asking      median listed price of the ZIP code
    sold_records_in_zip    sold-status training records behind the ZIP code

Pipeline:  hard filter (caller)  ->  raw components  ->  min-max normalisation  ->  weighted sum
           ->  per-ZIP cap  ->  top k.
"""
import re

import numpy as np
import pandas as pd

EARTH_RADIUS_KM = 6371.0088
TOP_K = 10
MAX_PER_ZIP = 2                      # default cap; a parameter everywhere

# ---------------------------------------------------------------- labels used in every output
LABEL_SOLD = "sold-status price (proxy, 2021–2022)"
LABEL_LISTED = "listed price (observation date unknown)"
LABEL_DISTANCE = "approximate ZIP-level distance (km)"
DATA_NOTICE = ("Prices are based on 2021–2022 sold-status records (a proxy, not verified transaction prices) "
               "and listings with unknown observation dates. They do not reflect current market prices or "
               "current availability.")
BELOW_ESTIMATE_NOTE = "Listed below the model estimate. This is not investment advice."
CONFIDENCE_FLAG_TEXT = "Low-confidence estimate: this segment has a high model error."

# ---------------------------------------------------------------- weights and intent profiles
BASE_WEIGHTS = {"benchmark_fit": 0.35, "feature_fit": 0.30, "locality_fit": 0.20, "confidence": 0.15}
COMPONENT_LABELS = {
    "benchmark_fit": "Benchmark fit (listed price against the model estimate)",
    "feature_fit": "Feature fit (living area, bedrooms, bathrooms)",
    "locality_fit": "Locality fit (ZIP price level against the budget, approximate distance)",
    "confidence": "Data confidence (sold records behind the ZIP code, listing completeness)",
    "space_fit": "Space fit (living area and lot size)",
}
INTENT_PROFILES = {
    "unspecified": {
        "weights": dict(BASE_WEIGHTS), "min_bed": None,
        "summary": "Declared base weights; no filter added."},
    "owner_occupier": {
        "weights": {"benchmark_fit": 0.20, "feature_fit": 0.30, "locality_fit": 0.35, "confidence": 0.15},
        "min_bed": None,
        "summary": "Own stay: more weight on locality fit (distance and ZIP price level), less on the price gap."},
    "family": {
        "weights": {"benchmark_fit": 0.20, "feature_fit": 0.20, "locality_fit": 0.25, "confidence": 0.15,
                    "space_fit": 0.20},
        "min_bed": 3,
        "summary": ("Own stay with a family: at least 3 bedrooms when the request gives no bedroom count, "
                    "plus a space component (living area and lot size).")},
    "investment": {
        "weights": {"benchmark_fit": 0.45, "feature_fit": 0.15, "locality_fit": 0.15, "confidence": 0.25},
        "min_bed": None,
        "summary": ("Investment: more weight on the listed price against the model estimate and on data "
                    "confidence; a listing in a high-error segment gains nothing from being below the estimate.")},
}
FAMILY_PATTERN = re.compile(r"\b(famil(y|ies)|kids?|child(ren)?|baby|toddlers?|sons?|daughters?)\b", re.I)


def normalised(weights):
    total = float(sum(weights.values()))
    return {k: float(v) / total for k, v in weights.items()}


def resolve_profile(slots, text=None, household_family=None):
    """Which intent profile applies. The parser's purchase_intent decides investment versus own stay;
    a family household is read from the request wording (a fixed keyword rule, not the language model)."""
    intent = slots.get("purchase_intent") or "unspecified"
    family = bool(household_family) if household_family is not None else bool(text and FAMILY_PATTERN.search(text))
    if intent == "investment":
        return "investment"
    if family:
        return "family"
    if intent == "owner_occupier":
        return "owner_occupier"
    return "unspecified"


def apply_profile_filters(slots, profile):
    """Hard constraints implied by a profile. Returns (slots, notes). A stated value is never overridden."""
    slots, notes = dict(slots), []
    min_bed = INTENT_PROFILES[profile]["min_bed"]
    if min_bed is not None and slots.get("bed_min") is None:
        slots["bed_min"] = min_bed
        notes.append(f"at least {min_bed} bedrooms, implied by the family intent (no bedroom count was given)")
    return slots, notes


def intent_effect_table():
    """What each intent changes: weights and filters (the table reported in Chapter 3)."""
    rows = []
    for name, spec in INTENT_PROFILES.items():
        w = normalised(spec["weights"])
        rows.append({"intent profile": name, **{k: round(w.get(k, 0.0), 2) for k in COMPONENT_LABELS},
                     "added filter": f"bed >= {spec['min_bed']} if no count given" if spec["min_bed"] else "none",
                     "summary": spec["summary"]})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- distance and confidence flag
def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance between points in degrees. With ZIP centroids it approximates the distance
    between ZIP areas, not between a property and a place."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = (np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def add_approx_distance(candidates, anchor):
    c = candidates.copy()
    if anchor is None:
        c["approx_zip_distance_km"] = np.nan
    else:
        c["approx_zip_distance_km"] = haversine_km(c["latitude"].to_numpy(dtype=float),
                                                   c["longitude"].to_numpy(dtype=float), *anchor)
    return c


DEFAULT_FLAG_RULE = {"low_proxy_below": 100_000, "high_proxy_above": 2_000_000, "missing_living_area": True,
                     "min_sold_records_in_zip": 10}


def high_error_flag(candidates, rule=None):
    """True where the price model's error is high (segments set by the notebook's RO1 error analysis).

    The segment is read from the model estimate and the listing, because the true price is unknown."""
    rule = rule or DEFAULT_FLAG_RULE
    proxy = candidates["sold_status_proxy"]
    flag = (proxy < rule["low_proxy_below"]) | (proxy > rule["high_proxy_above"])
    if rule.get("missing_living_area"):
        flag |= candidates["house_size"].isna()
    flag |= candidates["sold_records_in_zip"].fillna(0) < rule["min_sold_records_in_zip"]
    return flag.fillna(True)


# ---------------------------------------------------------------- components
def minmax(series):
    """Min-max scale to [0, 1] over the candidate set; a constant column becomes 0.5 (it cannot rank)."""
    s = series.astype(float)
    lo, hi = s.min(), s.max()
    if not np.isfinite(lo) or not np.isfinite(hi) or hi - lo < 1e-12:
        return pd.Series(0.5, index=s.index)
    return (s - lo) / (hi - lo)


def raw_components(candidates, slots, flag_rule=None):
    """The five raw components (equations 3.1 to 3.5 of the report) and the confidence flag."""
    c = candidates.copy()
    c["asking_vs_proxy_pct"] = 100 * (c["price"] / c["sold_status_proxy"] - 1)
    c["high_error_segment"] = high_error_flag(c, flag_rule)
    gap = ((c["sold_status_proxy"] - c["price"]) / c["sold_status_proxy"]).clip(-0.30, 0.30)
    # In a high-error segment the estimate is not trusted, so being below it earns nothing.
    c["raw_benchmark_fit"] = np.where(c["high_error_segment"], np.minimum(gap, 0.0), gap)

    bed_min = slots.get("bed_min") or 0
    size_pct = c["house_size"].rank(pct=True).fillna(0.0)
    bed_surplus = ((c["bed"] - bed_min).clip(0, 2) / 2).fillna(0.0)
    bath_level = (c["bath"].clip(upper=3) / 3).fillna(0.0)
    c["raw_feature_fit"] = 0.5 * size_pct + 0.3 * bed_surplus + 0.2 * bath_level

    budget = slots.get("budget_max") or float(c["price"].max())
    affordability = (1 - (c["zip_median_asking"] - 0.8 * budget).abs() / budget).clip(0, 1).fillna(0.5)
    d = c["approx_zip_distance_km"] if "approx_zip_distance_km" in c else pd.Series(np.nan, index=c.index)
    if d.notna().any():
        limit = slots.get("distance_km") or float(np.nanpercentile(d, 95)) or 1.0
        closeness = (1 - d / max(limit, 1e-6)).clip(0, 1).fillna(0.0)
    else:
        closeness = pd.Series(0.5, index=c.index)
    c["raw_locality_fit"] = 0.5 * affordability + 0.5 * closeness

    support = (np.log1p(c["sold_records_in_zip"].fillna(0)) / np.log1p(200)).clip(0, 1)
    c["completeness"] = c[["bed", "bath", "house_size", "acre_lot"]].notna().mean(axis=1)
    c["raw_confidence"] = 0.5 * support + 0.5 * c["completeness"]

    lot_pct = c["acre_lot"].rank(pct=True).fillna(0.0)
    c["raw_space_fit"] = 0.6 * size_pct + 0.4 * lot_pct
    return c


def score_candidates(candidates, slots, weights=None, flag_rule=None):
    """Raw components, min-max normalisation over the candidates, weighted sum (equation 3.7)."""
    weights = normalised(weights or BASE_WEIGHTS)
    c = raw_components(candidates, slots, flag_rule)
    for name in COMPONENT_LABELS:
        c[name] = minmax(c[f"raw_{name}"]) if len(c) else c[f"raw_{name}"]
    c["score"] = sum(w * c[name] for name, w in weights.items())
    return c


def take_top(ordered, k=TOP_K, max_per_zip=MAX_PER_ZIP):
    """Greedy top k with at most max_per_zip listings per ZIP code (None = no cap)."""
    if max_per_zip is None:
        return ordered.head(k)
    kept, per_zip = [], {}
    for index, zip_code in zip(ordered.index, ordered["zip_code"]):
        if per_zip.get(zip_code, 0) < max_per_zip:
            kept.append(index)
            per_zip[zip_code] = per_zip.get(zip_code, 0) + 1
        if len(kept) == k:
            break
    return ordered.loc[kept]


def rank(scored, k=TOP_K, max_per_zip=MAX_PER_ZIP):
    return take_top(scored.sort_values("score", ascending=False, kind="stable"), k, max_per_zip)


def recommend(candidates, slots, profile="unspecified", weights=None, k=TOP_K, max_per_zip=MAX_PER_ZIP,
              flag_rule=None):
    """Score and rank the hard-filtered candidates under an intent profile (or explicit weights)."""
    w = weights or INTENT_PROFILES[profile]["weights"]
    return rank(score_candidates(candidates, slots, w, flag_rule), k, max_per_zip)


# ---------------------------------------------------------------- edge cases
GROUPS = {"budget": ("budget_min", "budget_max"), "rooms": ("bed_min", "bath_min"), "distance": ("distance_km",)}


def _without(slots, group):
    out = dict(slots)
    for field in GROUPS[group]:
        out[field] = None
    return out


# Limits the query schema cannot hold: it has minimum bedrooms and bathrooms but no maximum, and no field for
# features. The parser does not extract them (rule 1 of its instructions) and the gold labels leave them empty;
# these patterns let the application tell the buyer that such a limit was read but not applied.
UNSUPPORTED_LIMITS = [
    (r"(?:\bno|\bnot|n't)\s+(?:need|want)?\s*more than\s+\w+\s+(?:bed|bath)|\bat most\s+\w+\s+(?:bed|bath)"
     r"|\bmaximum of\s+\w+\s+(?:bed|bath)|\b(?:fewer|less) than\s+\w+\s+(?:bed|bath)|\bup to\s+\w+\s+(?:bed|bath)"
     r"|\b(?:bed|bath)(?:room)?s?\s+(?:max(?:imum)?|at most|or fewer|or less)\b(?!\s*\$?\d)", "a maximum number of rooms"),
    (r"\b\d[\d,]*\s*(?:square f(?:ee|oo)t|sq\.?\s?ft)\b", "a living-area size"),
    (r"\bpool\b", "a pool"),
    (r"\byard\b|\bgarden\b", "a yard or garden"),
    (r"\bgarage\b|\bparking\b", "a garage or parking"),
    (r"\bschools?\b", "schools"),
    (r"\b(?:near|close to|by|on) the (?:beach|water|ocean|sea|lake)\b|\bwaterfront\b", "being near water"),
    (r"\bquiet\b|\bsafe(?:ty)?\b|\bwalkable\b", "the character of the neighbourhood"),
    (r"\bcommute\b|\bwhere I work\b|\bnear (?:my )?(?:work|office|job)\b", "a commute"),
    (r"\bnew(?:ly)?[ -](?:build|built|construction)\b|\bbuilt (?:after|since|in)\b", "the year built"),
    (r"\bpets?\b", "pets"),
]


def unsupported_limits(text):
    """Limits stated in a request that the search cannot apply, in plain words (an empty list when none)."""
    if not text:
        return []
    return [label for pattern, label in UNSUPPORTED_LIMITS if re.search(pattern, text, re.I)]


def clarification_message(slots):
    """The question to ask when the request cannot be searched as it stands (ambiguous or inconsistent)."""
    problems = []
    if not (slots.get("city") or slots.get("zip_code")):
        problems.append("a location (a city and state, or a ZIP code)")
    lo, hi = slots.get("budget_min"), slots.get("budget_max")
    if lo is not None and hi is not None and lo > hi:
        return (f"Your minimum budget (${lo:,.0f}) is above your maximum (${hi:,.0f}), so no listing can meet "
                "both. Which of the two should I change?")
    if problems:
        return "Before I search, please tell me " + " and ".join(problems) + "."
    return "Could you say a little more about what you need (location, budget, bedrooms)?"


def room_relaxation(slots, rest):
    """The lower room minimum(s) to suggest when the room requirements cannot be met together with the others.

    `rest` holds the listings that meet every requirement except the room minimums. The suggestion names the
    largest minimums that at least one of them meets (the listing with the most bedrooms, then bathrooms), and how
    many listings would then qualify."""
    wanted = [(f, unit) for f, unit in (("bed_min", "bedroom"), ("bath_min", "bathroom")) if slots.get(f) is not None]
    cols = [{"bed_min": "bed", "bath_min": "bath"}[f] for f, _ in wanted]
    rooms = rest.dropna(subset=cols) if len(rest) else rest
    if not wanted or not len(rooms):
        return None
    best = rooms.sort_values(cols, ascending=False, kind="stable").iloc[0]
    parts, keep = [], pd.Series(True, index=rooms.index)
    for (field, unit), col in zip(wanted, cols):
        level = int(min(best[col], slots[field]))
        keep &= rooms[col] >= level
        if level < slots[field]:
            parts.append(f"{level} {unit}{'' if level == 1 else 's'}")
    if not parts:
        return None
    n = int(keep.sum())
    return (f"lower the minimum{'s' if len(parts) > 1 else ''} to {' and '.join(parts)} ({n} "
            f"listing{'' if n == 1 else 's'} meeting the other requirements would then qualify)")


def diagnose_no_match(slots, search, n_alternatives=5):
    """Explain an empty result. `search(slots)` returns the listings passing the hard filter.

    conflict      : each requirement group can be met on its own in the place, but not together;
                    the cheapest change that gives results is suggested.
    no_suitable   : at least one requirement cannot be met in the place at all; the closest listings
                    are offered as alternatives that do not meet every requirement.
    """
    active = [g for g, fields in GROUPS.items() if any(slots.get(f) is not None for f in fields)]
    alone = {}
    for g in active:
        others = [h for h in active if h != g]
        s = dict(slots)
        for h in others:
            s = _without(s, h)
        alone[g] = len(search(s))
    place_only = slots
    for g in active:
        place_only = _without(place_only, g)
    in_place = search(place_only)
    if len(in_place) == 0:
        return {"kind": "no_suitable", "message": "No listing in the data is recorded for this place.",
                "suggestions": [], "alternatives": in_place}

    suggestions = []
    if "budget" in active and slots.get("budget_max") is not None:
        rest = search(_without(slots, "budget"))
        if len(rest):
            need = float(rest["price"].min())
            n = int((rest["price"] <= need * 1.10).sum())
            suggestions.append(f"raise the maximum budget to about ${need:,.0f} "
                               f"({n} listing(s) would qualify within 10% of that)")
    if "rooms" in active:
        suggestion = room_relaxation(slots, search(_without(slots, "rooms")))
        if suggestion:
            suggestions.append(suggestion)
    if "distance" in active:
        rest = search(_without(slots, "distance"))
        if len(rest):
            suggestions.append(f"drop or widen the distance limit ({len(rest)} listing(s) in the wider area "
                               "meet the other requirements)")
    if active and all(alone[g] > 0 for g in active):
        groups = ", ".join(active)
        return {"kind": "conflict",
                "message": (f"Each of your requirements ({groups}) can be met in this place on its own, but no "
                            "listing meets them all together."),
                "suggestions": suggestions, "alternatives": in_place.iloc[0:0]}

    # closest listings in the place: gap to the budget and to the room count, scaled
    alt = in_place.copy()
    gap = pd.Series(0.0, index=alt.index)
    if slots.get("budget_max"):
        gap += ((alt["price"] - slots["budget_max"]).clip(lower=0) / slots["budget_max"]).fillna(1.0)
    if slots.get("bed_min"):
        gap += ((slots["bed_min"] - alt["bed"]).clip(lower=0) / slots["bed_min"]).fillna(1.0)
    if slots.get("bath_min"):
        gap += ((slots["bath_min"] - alt["bath"]).clip(lower=0) / slots["bath_min"]).fillna(1.0)
    alt = alt.assign(requirement_gap=gap).sort_values(["requirement_gap", "price"], kind="stable")
    return {"kind": "no_suitable",
            "message": ("No listing in this place meets your requirements. These are the closest ones; "
                        "they do not meet every requirement."),
            "suggestions": suggestions, "alternatives": alt.head(n_alternatives)}


# ---------------------------------------------------------------- evidence and explanation
GROUNDED_INSTRUCTIONS = (
    "You explain a home recommendation to a buyer in 4 to 6 plain sentences. Use ONLY facts found in the "
    "evidence JSON supplied by the user. Do not add any fact, quality, amenity, school, safety, trend, forecast "
    "or advice that is not in the evidence. When a value is null, say it is not recorded. Call the asking price "
    "the listed price and never say it is current. Present the sold-status estimate as a model estimate based "
    "on 2021-2022 sold-status records, with its typical error, not as the market value. Never call the home a "
    "good deal, a bargain or a good investment. If price_model.high_error_segment is true, say that the "
    "estimate is low-confidence for this home. You may name the strongest ranking factors listed in "
    "ranking.strongest_factors, but do not quote ranking scores. Distances are approximate ZIP-level "
    "distances.")


def _num(value, digits=0):
    if value is None or (isinstance(value, float) and np.isnan(value)) or pd.isna(value):
        return None
    return int(round(float(value))) if digits == 0 else round(float(value), digits)


def strongest_factors(listing, weights, n=2):
    """The components that contributed most to this listing's score (weight times normalised value)."""
    w = normalised(weights)
    parts = {name: w[name] * float(listing[name]) for name in w}
    return [COMPONENT_LABELS[name] for name, _ in sorted(parts.items(), key=lambda kv: -kv[1])[:n]]


def evidence_object(slots, listing, profile, weights, typical_error_pct, contributions, evidence_level,
                    profile_notes=()):
    """The only facts the explanation may use. Shared by the notebook and the app."""
    place = (f"{slots['city']}, {slots['state']}" if slots.get("city") else f"ZIP code {slots.get('zip_code')}")
    matched = []
    if slots.get("budget_max") is not None:
        matched.append(f"listed price is at or below the budget of ${slots['budget_max']:,.0f}")
    if slots.get("budget_min") is not None:
        matched.append(f"listed price is at or above ${slots['budget_min']:,.0f}")
    if slots.get("bed_min") is not None:
        matched.append(f"has at least {int(slots['bed_min'])} bedrooms")
    if slots.get("bath_min") is not None:
        matched.append(f"has at least {int(slots['bath_min'])} bathrooms")
    if slots.get("distance_km") is not None:
        matched.append(f"ZIP centroid is within {slots['distance_km']:.0f} km of the centre of {place} "
                       "(approximate ZIP-level distance)")
    return {
        "request": {"place": place, "budget_max_usd": _num(slots.get("budget_max")),
                    "bedrooms_min": _num(slots.get("bed_min")), "distance_limit_km": _num(slots.get("distance_km")),
                    "purchase_intent": slots.get("purchase_intent", "unspecified"), "intent_profile": profile,
                    "implied_requirements": list(profile_notes)},
        "listing": {"city": str(listing["city"]), "state": str(listing["state"]), "zip_code": str(listing["zip_code"]),
                    "listed_price_usd": int(listing["price"]),
                    "listed_price_note": LABEL_LISTED,
                    "bedrooms": _num(listing["bed"]), "bathrooms": _num(listing["bath"]),
                    "living_area_sqft": _num(listing["house_size"]), "lot_acres": _num(listing["acre_lot"], 2),
                    "approx_zip_distance_km": _num(listing.get("approx_zip_distance_km"), 1)},
        "matched_constraints": matched,
        "price_model": {"sold_status_estimate_usd": int(round(float(listing["sold_status_proxy"]), -2)),
                        "listed_vs_estimate_pct": round(float(listing["asking_vs_proxy_pct"]), 1),
                        "typical_model_error_pct": typical_error_pct,
                        "high_error_segment": bool(listing["high_error_segment"]),
                        "meaning": ("a model estimate of a sold-status price (proxy, 2021-2022), not a verified "
                                    "transaction price or a current market value")},
        "locality": {"zip_median_listed_usd": _num(listing.get("zip_median_asking")),
                     "sold_records_used_for_this_zip": int(listing["sold_records_in_zip"]),
                     "price_evidence_level": str(evidence_level)},
        "largest_price_contributions": contributions,
        "ranking": {"strongest_factors": strongest_factors(listing, weights)},
        "data_notice": DATA_NOTICE,
    }


def template_explanation(e):
    """Fixed sentences filled from the evidence object."""
    l, p, loc, r = e["listing"], e["price_model"], e["locality"], e["request"]
    direction = "below" if p["listed_vs_estimate_pct"] < 0 else "above"
    size = (f"{l['living_area_sqft']:,} sq ft of living area" if l["living_area_sqft"] is not None
            else "a living area that is not recorded")
    beds = f"{l['bedrooms']} bedrooms" if l["bedrooms"] is not None else "an unrecorded number of bedrooms"
    baths = f"{l['bathrooms']} bathrooms" if l["bathrooms"] is not None else "an unrecorded number of bathrooms"
    budget = (f", which is within your budget of ${r['budget_max_usd']:,}" if r["budget_max_usd"] is not None else "")
    flag = (" The estimate is low-confidence for this home, because the model's error is high in this segment."
            if p["high_error_segment"] else "")
    return (f"This listing in {l['city']}, {l['state']} (ZIP {l['zip_code']}) has a listed price of "
            f"${l['listed_price_usd']:,}{budget}. It has {beds}, {baths} and {size}. The price model estimates a "
            f"sold-status price of ${p['sold_status_estimate_usd']:,} from 2021-2022 records, so the listed price is "
            f"{abs(p['listed_vs_estimate_pct'])}% {direction} that estimate; the estimate has a typical error of "
            f"{p['typical_model_error_pct']}% and is not a verified market value.{flag} The estimate for this ZIP "
            f"code rests on {loc['sold_records_used_for_this_zip']} sold records. It ranked highly mainly on "
            f"{' and '.join(f.split(' (')[0].lower() for f in e['ranking']['strongest_factors'])}.")
