"""Retrieval for the project assistant.

The corpus is built from the project's own material: the notebook's markdown cells and printed
readings, the results manifest, the result tables and the README files. Passages are ranked with
BM25 (no embedding calls, so retrieval costs nothing and works offline); the best passages are
sent to the language model together with a short fact sheet copied from the manifest.
"""
import json
import math
import re
import threading
from collections import Counter

from . import config, data_access

TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
STOP = set("a an and are as at be by do does for from how i in is it its of on or that the this to was were what "
           "when where which who why with you your me my can could would should did about tell explain show give "
           "please there their than then them these those into have has had not".split())
EXPAND = {  # query word -> extra terms that the project's own text uses for the same idea
    "accuracy": ["rmse", "mae", "r2", "mdape", "exact", "match"], "accurate": ["rmse", "mae", "r2", "mdape"],
    "performance": ["rmse", "mae", "r2", "test"], "error": ["rmse", "mae", "mdape"], "best": ["selected", "final", "lowest"],
    "model": ["catboost", "configuration"], "models": ["catboost", "forest", "xgboost", "ridge", "candidates"],
    "dataset": ["records", "realtor", "raw"], "data": ["records", "dataset"], "cleaning": ["scrub", "removed", "excluded"],
    "cleaned": ["scrub", "removed", "excluded"], "features": ["feature", "importance", "shap", "permutation"],
    "important": ["importance", "permutation", "shap"], "llm": ["parser", "gpt", "grounded", "explanation"],
    "parser": ["slot", "exact", "match", "schema"], "hallucination": ["unsupported", "claims", "grounded", "ungrounded"],
    "hallucinations": ["unsupported", "claims", "grounded", "ungrounded"], "ranking": ["ndcg", "proposed", "ranker", "precision", "baseline"],
    "recommendation": ["ranking", "proposed", "ndcg"], "recommender": ["ranking", "proposed", "ndcg"],
    "limitations": ["remaining", "pending", "verified", "limits"], "limitation": ["remaining", "pending", "verified"],
    "missing": ["missingness", "imputed", "missing"], "speed": ["latency", "seconds", "response"],
    "fast": ["latency", "seconds", "response"], "latency": ["seconds", "response", "stage"],
    "validation": ["grouped", "folds", "held", "test", "zip"], "leakage": ["grouped", "fold", "safe"],
    "tuning": ["optuna", "hyperparameter", "tuned"], "tuned": ["optuna", "hyperparameter", "tuning"],
    "baseline": ["median", "locality", "global"], "explanations": ["grounded", "template", "claims", "faithfulness"],
    "explanation": ["grounded", "template", "claims", "faithfulness"], "prototype": ["latency", "response", "sqlite"],
    "human": ["people", "labels", "rater", "pending"], "objective": ["ro1", "ro2", "ro3", "ro4"],
    "objectives": ["ro1", "ro2", "ro3", "ro4"], "price": ["sold", "listed", "proxy"],
}


def tokens(text):
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP and len(t) > 1]


def _split(text, limit=1500):
    """Pieces of at most `limit` characters, cut at paragraph or line boundaries."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    parts, current = [], ""
    for block in re.split(r"\n\s*\n", text):
        for line in ([block] if len(block) <= limit else block.split("\n")):
            line = line[:limit]
            if len(current) + len(line) + 2 > limit and current:
                parts.append(current.strip())
                current = ""
            current += line + "\n\n" if line is block else line + "\n"
    if current.strip():
        parts.append(current.strip())
    return parts


def _notebook_passages():
    notebook = json.loads(config.NOTEBOOK_PATH.read_text(encoding="utf-8"))
    passages, section = [], "Notebook"
    for cell in notebook["cells"]:
        source = "".join(cell["source"])
        if cell["cell_type"] == "markdown":
            heading = re.search(r"^#{1,3}\s+(.+)$", source, flags=re.M)
            if heading:
                section = heading.group(1).strip()
            for piece in _split(source):
                passages.append({"title": f"Notebook · {section}", "origin": "notebook (written section)", "text": piece})
            continue
        lines = source.splitlines()
        title = lines[1].lstrip("# ").strip() if len(lines) > 1 else section
        printed = []
        for output in cell.get("outputs", []):
            if output.get("output_type") == "stream":
                printed.append("".join(output.get("text", "")))
            elif "text/markdown" in output.get("data", {}):
                printed.append("".join(output["data"]["text/markdown"]))
        text = "\n".join(p.strip() for p in printed if p.strip())
        for piece in _split(text)[:4]:
            passages.append({"title": f"Notebook {title}", "origin": "notebook (printed output)", "text": piece})
    return passages


def _manifest_passages():
    passages = []
    for key, value in data_access.manifest().items():
        if key in ("results_table", "test_results_table"):      # the same rows are in tables 38 and 41
            continue
        text = json.dumps(value, indent=1, default=str)
        for piece in _split(text, 1400)[:6]:
            passages.append({"title": f"Results manifest · {key}", "origin": "results_manifest.json",
                             "text": f"{key}:\n{piece}"})
    return passages


def _table_passages():
    passages = []
    for entry in data_access.table_index():
        text = (config.TABLES_DIR / f"{entry['name']}.csv").read_text(encoding="utf-8")[:1800]
        if entry["bytes"] > 1800:
            text = text.rsplit("\n", 1)[0] + f"\n... ({entry['rows']} rows in total)"
        passages.append({"title": f"Table {entry['name'].split('_')[0]} · {entry['title']}",
                         "origin": f"tables/{entry['name']}.csv", "text": f"{entry['title']} ({entry['section']})\n{text}"})
    return passages


def _document_passages():
    documents = [(config.PROTOTYPE_APP_DIR / "README.md", "Prototype application README"),
                 (config.WORKFLOW_DIR / "labelling_app" / "README.md", "Labelling app README"),
                 (config.PROJECT_DIR / "DataSet" / "human_labels" / "README.txt", "Human labels README"),
                 (config.PROJECT_DIR / "Flow" / "README.txt", "Workflow diagrams README")]
    passages = []
    for path, title in documents:
        if path.is_file():
            for piece in _split(path.read_text(encoding="utf-8", errors="replace")):
                passages.append({"title": title, "origin": path.name, "text": piece})
    return passages


class Index:
    """BM25 over the project passages."""

    def __init__(self, passages, k1=1.5, b=0.75):
        self.passages, self.k1, self.b = passages, k1, b
        self.counts = [Counter(tokens(p["title"] + " " + p["title"] + " " + p["text"])) for p in passages]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = sum(self.lengths) / max(1, len(self.lengths))
        frequency = Counter(term for c in self.counts for term in c)
        n = len(passages)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in frequency.items()}

    def search(self, query, top=6):
        terms = Counter(tokens(query))
        for term in list(terms):
            for extra in EXPAND.get(term, ()):
                terms[extra] += 0.5                       # expansion terms count for half
        scored = []
        for i, counts in enumerate(self.counts):
            score = 0.0
            for term, weight in terms.items():
                f = counts.get(term)
                if f:
                    norm = f + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.average)
                    score += weight * self.idf[term] * f * (self.k1 + 1) / norm
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        picked, per_origin = [], Counter()
        for score, i in scored:
            origin = self.passages[i]["title"]
            if per_origin[origin] >= 2:                    # at most two passages from one section or table
                continue
            per_origin[origin] += 1
            picked.append({**self.passages[i], "score": round(score, 2)})
            if len(picked) == top:
                break
        return picked


_index, _stamp, _lock = None, None, threading.Lock()


def index():
    """The retrieval index, rebuilt only when the notebook or the manifest changes."""
    global _index, _stamp
    stamp = (config.NOTEBOOK_PATH.stat().st_mtime_ns, config.MANIFEST_PATH.stat().st_mtime_ns)
    with _lock:
        if _index is None or stamp != _stamp:
            passages = _notebook_passages() + _manifest_passages() + _table_passages() + _document_passages()
            _index, _stamp = Index(passages), stamp
        return _index


def fact_sheet():
    """Headline facts copied from the manifest, sent with every question."""
    o = data_access.overview()
    model, test = o["model"], o["model"]["test"]
    main = next(r for r in o["parser"]["template"] if "4.1-2025" in r["parser"] and "mini" not in r["parser"])
    rules = o["parser"]["template"][0]
    fv, rk, ex = o["parser"]["freeform_verified"], o["ranking"], o["explanations"]
    zipg, stateg = model["transfer"]["zip"], model["transfer"]["state"]
    by_parser = lambda rows, rules=False: next((r for r in rows or [] if (r["parser"].startswith("Rules") if rules
                                                                          else r["parser"] == o["parser"]["main"])), None)
    ff_main, ff_rules = by_parser(o["parser"].get("freeform_scores")), by_parser(o["parser"].get("freeform_scores"), True)
    rq = o["parser"].get("researcher_queries") or {}
    rq_main, rq_rules = by_parser(rq.get("scores")), by_parser(rq.get("scores"), True)
    if fv["reportable"] and ff_main and ff_rules:
        freeform = (f"The researcher checked all {fv['total']} gold labels of the free-form queries drafted by an AI "
                    f"assistant; on them exact match is {ff_main['exact_match_pct']}% (rules baseline "
                    f"{ff_rules['exact_match_pct']}%).")
    else:
        freeform = (f"Of the {fv['total']} free-form queries drafted by an AI assistant, {fv['verified']} have "
                    "researcher-verified labels, so no free-form accuracy is reported yet.")
    if rq_main and rq_rules:
        freeform += (f" On the {rq['queries']} requests written by the researcher it is {rq_main['exact_match_pct']}% "
                     f"(rules baseline {rq_rules['exact_match_pct']}%); so few requests describe cases rather than "
                     "estimate accuracy.")
    nc, prop = rk.get("no_cap"), rk["proposed"]
    trade_off = (f" Without the per-ZIP cap NDCG@10 is {nc['ndcg_at_10']:.3f} but each list spans "
                 f"{nc['distinct_zip_codes']:.1f} ZIP codes, against {prop['ndcg_at_10']:.3f} and "
                 f"{prop['distinct_zip_codes']:.1f} with the cap, so the cap trades some relevance for locality "
                 "diversity." if nc and nc["ndcg_at_10"] > prop["ndcg_at_10"] else "")
    labels = o.get("researcher_labels") or {}
    rel, rat = labels.get("relevance"), labels.get("ratings")
    relevance_check = (f" The author graded {rel['labelled']} of the proposed listings: {rel['exact_agreement_pct']:.0f}% "
                       f"matched the rule's grade exactly and {rel['within_one_pct']:.0f}% within one grade (weighted "
                       f"kappa {rel['weighted_kappa']:.2f}), so the rule is a proxy, not a buyer's judgement."
                       if rel else "")
    ratings = (f"The author rated all {rat['author_rated']} grounded explanations twice (one rater; no second rater "
               f"took part): mean faithfulness {rat['author_means']['faithfulness']:.2f} in the first round and "
               f"{rat['round2_means']['faithfulness']:.2f} in the second, which showed the full evidence object."
               if rat else "Ratings by people are not yet collected.")
    return "\n".join([
        f"Project: {config.TITLE} (WQD7025 research project, Universiti Malaya). All results come from the "
        "notebook House_Price_OSEMN_Workflow_v2.ipynb; the prototype application in app_v2 uses the same ranking module.",
        f"Data: USA Real Estate Dataset (realtor.com listings via Kaggle), {o['records']['raw']:,} raw records; "
        f"{o['records']['cleaned']:,} kept after cleaning ({o['records']['retained_pct']}%); "
        f"{o['records']['for_sale']:,} for-sale records (listed prices whose observation date is unknown) and "
        f"{o['records']['sold']:,} sold-status records (a price proxy from 2021 to 2022), of which "
        f"{o['records']['modelling']:,} form the price-model population. The two are never pooled, and no price is "
        f"current. The searchable inventory holds {o['records']['inventory']:,} for-sale listings: the "
        f"{o['records']['for_sale_outside_band']['total']:,} whose listed price lies outside "
        f"${o['records']['for_sale_outside_band']['band'][0]:,} to ${o['records']['for_sale_outside_band']['band'][1]:,} "
        f"({o['records']['for_sale_outside_band']['below']:,} below, {o['records']['for_sale_outside_band']['above']:,} "
        "above) are left out, the same band that is applied to sold-status prices.",
        f"RO1 price model: {model['name']} on the {model['treatment']} target, {model['settings']}; "
        f"{model['features']} features; validated on ZIP codes never seen in training. Held-out test: "
        f"MAE ${test['MAE']:,.0f}, RMSE ${test['RMSE']:,.0f}, R2 {test['R2']:.3f}, median absolute percentage error "
        f"{test['MdAPE']:.1f}%. In cross-validation R2 falls from {zipg['R2']:.3f} with unseen ZIP codes to "
        f"{stateg['R2']:.3f} with unseen states. A confidence flag removes the price reward from listings whose "
        f"estimate is below ${model['flag_rule']['low_proxy_below']:,.0f} or whose living area is missing, the "
        f"segments whose held-out error is more than {model['flag_rule']['factor']} times the overall MdAPE "
        f"({model['flag'].get('error_based', model['flag'])['flagged_share_pct']:.1f}% of held-out records), and from "
        f"listings whose ZIP code has fewer than {model['flag_rule']['min_sold_records_in_zip']} sold-status training "
        "records, a fixed condition that also covers every ZIP code held out for testing.",
        f"RO2 intent parser ({o['parser']['main']}): exact match {main['exact_match_pct']}% on {o['parser']['queries']} "
        f"template-generated queries (rules baseline {rules['exact_match_pct']}%). " + freeform,
        f"RO3 ranking: against an independent rule-based relevance ({rk['relevance']}), the proposed ranker scores "
        f"NDCG@10 {rk['proposed']['ndcg_at_10']:.3f} and the strongest baseline ({rk['best_baseline']}) "
        f"{rk['best']['ndcg_at_10']:.3f}; {rk['reading']}. Intent profiles (investment, own stay, family) change the "
        f"weights; at most two listings per ZIP code are shown.{trade_off} "
        f"{rk['sensitivity']['declared_vs_best_reading'][0].upper()}{rk['sensitivity']['declared_vs_best_reading'][1:]}."
        + relevance_check,
        f"RO4 explanations: the deterministic check passes {ex['grounded']['faithful_pct']:.0f}% of grounded and "
        f"{ex['ungrounded']['faithful_pct']:.0f}% of ungrounded explanations. As a supplement, an LLM judge found "
        f"{ex['grounded_judge']['unsupported_claim_rate_pct']}% of grounded and "
        f"{ex['ungrounded_judge']['unsupported_claim_rate_pct']}% of ungrounded claims unsupported. " + ratings,
        "Open items in this run: " + " | ".join(f"{r['item']}: {r['status in this run']}" for r in o["remaining_work"]) + ".",
        "Limits: property type cannot be enforced (the dataset has no such field); distances are approximate "
        "ZIP-level distances between ZIP centroids"
        + (f"; sold dates span about {o['run']['sold_date_span_months']:g} months (1st to 99th percentile)."
           if isinstance(o["run"]["sold_date_span_months"], (int, float)) else "."),
    ])


SYSTEM_PROMPT = """You are the assistant inside Groundwork, the website of a university research project on \
property price prediction and locality recommendation. Answer questions about the project's notebook, dataset, models, \
methodology and results.

Rules:
- Use only the FACT SHEET and the numbered SOURCES below. If they do not contain the answer, say that the project \
material does not cover it; do not guess and do not use outside knowledge for project facts.
- Cite the sources you used with their numbers in square brackets, for example [2]. Facts from the fact sheet need no citation.
- Quote numbers exactly as the sources give them, with their units. Do not round differently or invent figures.
- Say plainly how a result was labelled (rule-based relevance, a deterministic check, an LLM judge, template-generated \
or AI-drafted queries, or people), as the fact sheet states it for this run.
- The sold-status proxy is a model estimate from 2021 to 2022 records, not a market value, and listed prices have no \
observation date. Never call a price current or a listing a good deal. Give no legal, mortgage, tax or investment advice.
- If the user wants to search for a home or estimate a price, tell them the Search section of this site does that.
- Write for a reader who may not be technical: short paragraphs or a short list, plain words, no headings."""


def build_messages(history, top=6):
    """Chat-completions messages for the latest question, plus the passages shown as sources."""
    questions = [m["content"] for m in history if m["role"] == "user"]
    query = " ".join(questions[-2:])                       # a follow-up is retrieved together with the question before it
    sources = index().search(query, top=top)
    numbered = "\n\n".join(f"[{i}] {s['title']} ({s['origin']})\n{s['text']}" for i, s in enumerate(sources, start=1))
    system = f"{SYSTEM_PROMPT}\n\nFACT SHEET\n{fact_sheet()}\n\nSOURCES\n{numbered or '(no passage matched the question)'}"
    messages = [{"role": "system", "content": system}] + [{"role": m["role"], "content": m["content"]} for m in history]
    shown = [{"n": i, "title": s["title"], "origin": s["origin"], "excerpt": s["text"][:700]}
             for i, s in enumerate(sources, start=1)]
    return messages, shown
