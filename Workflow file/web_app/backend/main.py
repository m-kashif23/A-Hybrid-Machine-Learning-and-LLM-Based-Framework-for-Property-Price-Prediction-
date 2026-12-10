"""HTTP API and static site of the Groundwork web app.

Run from the web_app folder with:  python run.py
"""
import base64
import json
import logging
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import config, data_access, exports, llm, rag
from .pipeline import SORTABLE, engine

log = logging.getLogger("groundwork")


@asynccontextmanager
async def lifespan(application):
    """Load the artefacts and build the retrieval index in the background, so the server answers at once."""
    threading.Thread(target=engine.warm, name="load-artefacts", daemon=True).start()
    threading.Thread(target=rag.index, name="build-retrieval-index", daemon=True).start()
    yield


app = FastAPI(title="Groundwork", docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
if config.HOST in ("127.0.0.1", "localhost", "::1"):
    # Bound to this machine only: refuse requests that arrive under another host name, so a web page
    # that re-points its own domain at 127.0.0.1 (DNS rebinding) cannot use the key or read the request log.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])


@app.middleware("http")
async def headers_and_timing(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if not path.startswith("/api/"):                              # pages only: a policy on a PDF would block its viewer
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            # the map: CARTO's vector style, tiles, fonts and sprites are fetched; MapLibre runs a worker from a blob
            "connect-src 'self' https://basemaps.cartocdn.com https://tiles.basemaps.cartocdn.com; worker-src 'self' blob:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
    if path.startswith("/fonts/"):
        response.headers["Cache-Control"] = "public, max-age=604800"
    elif not path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"          # revalidated with the ETag on every load
    elif "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    if path.startswith("/api/"):
        log.info("%s %s -> %s in %.0f ms", request.method, path, response.status_code,
                 1000 * (time.perf_counter() - started))
    return response


ACCESS_REALM = 'Basic realm="Groundwork (examiners)", charset="UTF-8"'
ACCESS_MESSAGE = ("Groundwork is open to examiners only. Enter any user name and, as the password, "
                  "the access code supplied with the research report.")


def access_granted(request: Request, code: str) -> bool:
    """True when the request carries HTTP Basic credentials whose password is the access code."""
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "basic" or not value.strip():
        return False
    try:
        decoded = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    _, _, password = decoded.partition(":")
    return secrets.compare_digest(password.encode("utf-8"), code.encode("utf-8"))


@app.middleware("http")
async def examiner_access(request: Request, call_next):
    """With GROUNDWORK_ACCESS_CODE set, every page and API request needs the code (the dataset's terms do not
    clearly permit showing its listings to the public). Without it the site is open, as before."""
    code = config.access_code()
    if code and not access_granted(request, code):
        headers = {"WWW-Authenticate": ACCESS_REALM, "Cache-Control": "no-store"}
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": {"code": "access_code_required", "message": ACCESS_MESSAGE}},
                                status_code=401, headers=headers)
        return PlainTextResponse(ACCESS_MESSAGE, status_code=401, headers=headers)
    return await call_next(request)


def problem(status, code, message, **extra):
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    first = error.errors()[0]
    where = ".".join(str(p) for p in first["loc"] if p not in ("body", "query"))
    return problem(422, "invalid_request", f"{where}: {first['msg']}" if where else first["msg"], field=where)


@app.exception_handler(HTTPException)
async def http_problem(request, error):
    detail = error.detail if isinstance(error.detail, dict) else {"code": "error", "message": str(error.detail)}
    return JSONResponse({"error": detail}, status_code=error.status_code, headers=error.headers)


@app.exception_handler(Exception)
async def unexpected(request, error):
    log.exception("unhandled error on %s", request.url.path)
    return problem(500, "server_error", "Something went wrong on the server. The error has been logged.")


def load_in_request():
    """On Vercel, load the artefacts inside the request that needs them (about 20 s after a cold start).

    A serverless instance may never run the start-up hook, and may pause background threads between requests,
    so waiting for the background loader could leave the site 'loading' for good. Locally nothing changes."""
    if config.ON_VERCEL and not engine.ready and not engine.load_error:
        engine.warm()


def loaded():
    """Dependency: the artefacts, or a 503 that the page turns into a 'still loading' state."""
    load_in_request()
    if engine.load_error:
        raise HTTPException(503, {"code": "artefacts_unavailable",
                                  "message": "The notebook's prototype artefacts could not be loaded: " + engine.load_error})
    if not engine.ready:
        raise HTTPException(503, {"code": "loading", "message": "The inventory and the price model are still loading."},
                            headers={"Retry-After": "3"})
    return engine


def llm_allowed(request: Request):
    """Dependency: enforce the per-client limit on language-model calls."""
    wait = llm.limiter.check(request.client.host if request.client else "unknown")
    if wait:
        raise HTTPException(429, {"code": "rate_limited", "retry_after": wait,
                                  "message": f"Too many language-model requests. Try again in {wait} seconds."},
                            headers={"Retry-After": str(wait)})


# ---------------------------------------------------------------------------------------- status
@app.get("/api/health")
def health():
    load_in_request()
    key = config.api_key()
    body = {"status": "error" if engine.load_error else "ready" if engine.ready else "loading",
            "detail": engine.load_error,
            "llm": {"configured": bool(key), "key_source": config.key_source(), "variable": "OPENAI_API_KEY"}}
    if engine.ready:
        proto = engine.proto()
        body.update(inventory_rows=proto.inventory_rows, model=proto.bundle.get("model_run", {}),
                    typical_error_pct=proto.bundle["typical_error_pct"], load_seconds=round(engine.load_seconds or 0, 1))
        body["llm"]["model"] = config.chat_model(proto.bundle["llm_model"])
    return body


# ---------------------------------------------------------------------------------------- notebook results
@app.get("/api/overview")
def overview():
    return data_access.overview()


@app.get("/api/manifest")
def manifest():
    return data_access.manifest()


@app.get("/api/tables")
def tables():
    return data_access.table_index()


@app.get("/api/tables/{name}")
def table(name: str, format: Literal["json", "csv"] = "json"):
    path = data_access.table_path(name)
    if path is None:
        raise HTTPException(404, {"code": "not_found", "message": f"There is no notebook table named '{name}'."})
    if format == "csv":
        return FileResponse(path, media_type="text/csv", filename=f"{name}.csv")
    return data_access.read_table(name)


@app.get("/api/figures")
def figures():
    return data_access.figure_index()


@app.get("/api/figures/{name}")
def figure(request: Request, name: str, w: Optional[int] = Query(None, ge=160, le=2400), original: bool = False):
    version = data_access.figure_version(name)
    if version is None:
        raise HTTPException(404, {"code": "not_found", "message": f"There is no notebook figure named '{name}'."})
    if original:
        return FileResponse(config.FIGURES_DIR / f"{name}.png", media_type="image/png", filename=f"{name}.png")
    width = data_access.figure_width(w)
    # The tag changes when the notebook rewrites the figure, so a rerun is never hidden by the browser cache.
    headers = {"ETag": f'"{version}-{width}"', "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return Response(data_access.figure_bytes(name, width), media_type="image/webp", headers=headers)


@app.get("/api/map/zips")
def zip_map(eng=Depends(loaded)):
    return JSONResponse(eng.zip_map(), headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------------------------------- data explorer
def listing_filters(
    state: Optional[str] = Query(None, max_length=60), city: Optional[str] = Query(None, max_length=80),
    zip_code: Optional[str] = Query(None, pattern=r"^\d{5}$"), q: Optional[str] = Query(None, max_length=60),
    price_min: Optional[float] = Query(None, ge=0), price_max: Optional[float] = Query(None, ge=0),
    bed_min: Optional[float] = Query(None, ge=0, le=50), bath_min: Optional[float] = Query(None, ge=0, le=50),
    size_min: Optional[float] = Query(None, ge=0), size_max: Optional[float] = Query(None, ge=0),
    price_evidence_level: Optional[Literal["ZIP", "city", "ZIP3", "state", "global"]] = None,
    below_estimate: bool = False,
):
    if price_min is not None and price_max is not None and price_min > price_max:
        raise HTTPException(422, {"code": "invalid_request", "field": "price_min",
                                  "message": "The minimum price is above the maximum price."})
    return {"state": state, "city": city, "zip_code": zip_code, "q": (q or "").strip() or None,
            "price_min": price_min, "price_max": price_max, "bed_min": bed_min, "bath_min": bath_min,
            "size_min": size_min, "size_max": size_max, "price_evidence_level": price_evidence_level,
            "below_estimate": below_estimate or None}


@app.get("/api/listings")
def listings(filters=Depends(listing_filters), sort: str = "price", order: Literal["asc", "desc"] = "asc",
             page: int = Query(1, ge=1, le=100_000), page_size: int = Query(25, ge=5, le=100), eng=Depends(loaded)):
    if sort not in SORTABLE:
        raise HTTPException(422, {"code": "invalid_request", "field": "sort", "message": f"Cannot sort by '{sort}'."})
    return eng.listings(filters, sort, order == "desc", page, page_size)


@app.get("/api/listings/columns")
def listing_columns(eng=Depends(loaded)):
    return eng.column_profile()


@app.get("/api/locations/states")
def states(eng=Depends(loaded)):
    return eng.states()


@app.get("/api/locations/cities")
def cities(state: Optional[str] = Query(None, max_length=60), q: str = Query("", max_length=60), eng=Depends(loaded)):
    return eng.cities(state, q.strip())


@app.get("/api/locations/zips")
def zips(state: str = Query(..., max_length=60), city: str = Query(..., max_length=80), eng=Depends(loaded)):
    return eng.zips(state, city)


# ---------------------------------------------------------------------------------------- studio
class Slots(BaseModel):
    """The requirement profile of the notebook's parser schema (bundle.json)."""
    city: Optional[str] = Field(None, max_length=80)
    state: Optional[str] = Field(None, max_length=60)
    zip_code: Optional[str] = Field(None, pattern=r"^\d{5}$")
    budget_min: Optional[float] = Field(None, ge=0, le=1e9)
    budget_max: Optional[float] = Field(None, ge=0, le=1e9)
    bed_min: Optional[int] = Field(None, ge=0, le=20)
    bath_min: Optional[int] = Field(None, ge=0, le=20)
    property_type: Optional[Literal["house", "apartment", "condo", "townhouse"]] = None
    distance_km: Optional[float] = Field(None, gt=0, le=config.MAX_DISTANCE_KM)
    purchase_intent: Literal["owner_occupier", "investment", "unspecified"] = "unspecified"
    needs_clarification: bool = False
    in_scope: bool = True

    @field_validator("city", "state", "zip_code", mode="before")
    @classmethod
    def blank_is_none(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value


class PreviousProfile(BaseModel):
    """The profile of the previous answer, sent back with a follow-up.

    It may have come from the language-model parser, whose schema sets types but no ranges, so the
    ranges of the form (`Slots`) are not applied here: a profile the site returned is always accepted back."""
    city: Optional[str] = Field(None, max_length=120)
    state: Optional[str] = Field(None, max_length=120)
    zip_code: Optional[str] = Field(None, max_length=20)
    budget_min: Optional[float] = None
    budget_max: Optional[float] = None
    bed_min: Optional[int] = None
    bath_min: Optional[int] = None
    property_type: Optional[Literal["house", "apartment", "condo", "townhouse"]] = None
    distance_km: Optional[float] = None
    purchase_intent: Literal["owner_occupier", "investment", "unspecified"] = "unspecified"
    needs_clarification: bool = False
    in_scope: bool = True


class RecommendRequest(BaseModel):
    text: Optional[str] = Field(None, max_length=config.QUERY_MAX_CHARS)
    manual: Optional[Slots] = None
    previous_profile: Optional[PreviousProfile] = None
    session_id: Optional[str] = Field(None, pattern=r"^[0-9a-f]{32}$")
    household_family: Optional[bool] = None          # the form's "buying for a family" box; None lets the text decide


@app.post("/api/recommend")
def recommend(body: RecommendRequest, request: Request, eng=Depends(loaded)):
    text = (body.text or "").strip()
    if body.manual is None and not text:
        raise HTTPException(422, {"code": "invalid_request", "field": "text", "message": "Describe the home you want, or fill in the form."})
    key = config.api_key()
    if body.manual is None and not key:
        raise HTTPException(503, {"code": "llm_not_configured", "variable": "OPENAI_API_KEY",
                                  "message": "Reading a request in plain English needs the language model, and no API key is "
                                             "configured. Set OPENAI_API_KEY on the server, or use the form instead."})
    if body.manual is not None and body.manual.city and not body.manual.state and not body.manual.zip_code:
        raise HTTPException(422, {"code": "invalid_request", "field": "state",
                                  "message": "Give the state as well as the city, or a ZIP code."})
    if key:
        llm_allowed(request)
    manual = None
    if body.manual is not None:
        manual = body.manual.model_dump()
        if manual["state"]:                                         # accept any capitalisation of a known state
            match = [s["state"] for s in eng.states() if s["state"].lower() == manual["state"].lower()]
            manual["state"] = match[0] if match else manual["state"]
        low, high = manual["budget_min"], manual["budget_max"]
        manual["needs_clarification"] = bool(low is not None and high is not None and low > high)
        if manual["city"] and manual["state"]:                      # accept any capitalisation of a known city
            match = [c["city"] for c in eng.cities(manual["state"], manual["city"], limit=50)
                     if c["city"].lower() == manual["city"].lower()]
            manual["city"] = match[0] if match else manual["city"]
    previous = body.previous_profile.model_dump() if body.previous_profile else None
    return eng.recommend(text or "Requirements entered in the form", previous_profile=previous, manual_slots=manual,
                         session_id=body.session_id or uuid.uuid4().hex, household_family=body.household_family)


class EstimateRequest(BaseModel):
    state: str = Field(..., min_length=2, max_length=60)
    city: str = Field(..., min_length=1, max_length=80)
    zip_code: str = Field(..., pattern=r"^\d{5}$")
    bed: Optional[int] = Field(None, ge=0, le=20)
    bath: Optional[int] = Field(None, ge=0, le=20)
    house_size: Optional[float] = Field(None, ge=100, le=50_000)
    acre_lot: Optional[float] = Field(None, gt=0, le=1_000)


@app.post("/api/estimate")
def estimate(body: EstimateRequest, eng=Depends(loaded)):
    result = eng.estimate(body.state.strip(), body.city.strip(), body.zip_code, body.bed, body.bath,
                          body.house_size, body.acre_lot)
    if result is None:
        raise HTTPException(404, {"code": "unknown_location", "field": "zip_code",
                                  "message": f"The inventory has no listing in {body.city}, {body.state} with ZIP code "
                                             f"{body.zip_code}, so the model has no locality evidence for it. "
                                             "Pick a ZIP code from the list."})
    return result


# ---------------------------------------------------------------------------------------- assistant
class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1, max_length=400)    # only the last CHAT_MAX_TURNS are used


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@app.post("/api/chat")
def chat(body: ChatRequest, request: Request):
    history = [m.model_dump() for m in body.messages][-config.CHAT_MAX_TURNS:]
    if history[-1]["role"] != "user":
        raise HTTPException(422, {"code": "invalid_request", "field": "messages", "message": "The last message must be a question."})
    if any(m["role"] == "user" and len(m["content"]) > config.CHAT_MAX_CHARS for m in history):
        raise HTTPException(422, {"code": "invalid_request", "field": "messages",
                                  "message": f"Questions are limited to {config.CHAT_MAX_CHARS:,} characters."})
    if not config.api_key():
        raise HTTPException(503, {"code": "llm_not_configured", "variable": "OPENAI_API_KEY",
                                  "message": "The assistant needs a language model, and no API key is configured. Set "
                                             "OPENAI_API_KEY in the environment or in web_app/.env and ask again."})
    llm_allowed(request)
    # Older turns are dropped until the history fits the budget, so a long conversation cannot grow the prompt
    # (and its cost) without limit. The question itself is always kept.
    while len(history) > 1 and (history[0]["role"] != "user"
                                or sum(len(m["content"]) for m in history) > config.CHAT_MAX_HISTORY_CHARS):
        history.pop(0)
    try:
        bundle = json.loads((config.OUTPUTS_DIR / "prototype" / "bundle.json").read_text(encoding="utf-8"))
        model, url = config.chat_model(bundle["llm_model"]), config.llm_api_url(bundle["llm_api_url"])
        messages, sources = rag.build_messages(history)
    except (OSError, ValueError, KeyError) as error:
        log.warning("assistant material unavailable: %s", type(error).__name__)
        raise HTTPException(503, {"code": "artefacts_unavailable",
                                  "message": "The notebook's outputs could not be read, so the assistant has nothing "
                                             "to answer from. Run the notebook first."})

    def events():
        started = time.perf_counter()
        yield sse("sources", {"sources": sources, "model": model})
        try:
            for piece in llm.stream_chat(messages, model, url):
                yield sse("delta", {"text": piece})
            yield sse("done", {"seconds": round(time.perf_counter() - started, 2)})
        except llm.LLMError as error:
            log.warning("chat failed: %s", error.code)
            yield sse("error", {"code": error.code, "message": str(error)})
        except Exception:                        # a broken stream must still end with a message the page can show
            log.exception("chat stream failed")
            yield sse("error", {"code": "stream_failed", "message": "The answer was interrupted. Please ask again."})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------------------- exports
def attachment(content, media_type, filename):
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.get("/api/export/listings.csv")
def export_listings_csv(filters=Depends(listing_filters), sort: str = "price", order: Literal["asc", "desc"] = "asc",
                        eng=Depends(loaded)):
    frame, total = eng.export_frame(filters, sort if sort in SORTABLE else "price", order == "desc", config.EXPORT_MAX_ROWS)
    return StreamingResponse(exports.listings_csv(frame), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="groundwork_listings.csv"',
        "X-Total-Rows": str(total), "X-Exported-Rows": str(len(frame))})


@app.get("/api/export/listings.xlsx")
def export_listings_xlsx(filters=Depends(listing_filters), sort: str = "price", order: Literal["asc", "desc"] = "asc",
                         eng=Depends(loaded)):
    limit = min(config.EXPORT_MAX_ROWS, 50_000)
    frame, total = eng.export_frame(filters, sort if sort in SORTABLE else "price", order == "desc", limit)
    stated = ", ".join(f"{k}={v}" for k, v in filters.items() if v not in (None, "")) or "none"
    note = f"{len(frame):,} of {total:,} matching listings (filters: {stated}; the export is capped at {limit:,} rows)."
    return attachment(exports.listings_xlsx(frame, note), XLSX, "groundwork_listings.xlsx")


@app.get("/api/export/results.xlsx")
def export_results():
    return attachment(exports.results_workbook(), XLSX, "groundwork_notebook_results.xlsx")


@app.get("/api/export/summary.pdf")
def export_summary(inline: bool = False):
    content = exports.summary_pdf()
    if inline:
        return Response(content, media_type="application/pdf")
    return attachment(content, "application/pdf", "groundwork_summary_report.pdf")


@app.get("/api/export/tables.zip")
def export_tables():
    return attachment(exports.tables_zip(), "application/zip", "groundwork_notebook_tables.zip")


@app.get("/api/export/figures.zip")
def export_figures():
    return attachment(exports.figures_zip(), "application/zip", "groundwork_notebook_figures.zip")


@app.get("/api/export/audit.csv")
def export_audit(request: Request):
    # The log holds what every visitor typed, so it is handed only to the machine the server runs on.
    # On Vercel every visitor arrives through Vercel's proxy, so the log is never handed out there.
    if config.ON_VERCEL or (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, {"code": "local_only", "message": "The request log can be downloaded only on the "
                                                                   "computer that runs Groundwork."})
    return attachment(exports.audit_csv(), "text/csv", "groundwork_request_log.csv")


@app.get("/api/{rest:path}")
def unknown_api(rest: str):
    raise HTTPException(404, {"code": "not_found", "message": f"There is no API endpoint at /api/{rest}."})


app.mount("/", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="site")
