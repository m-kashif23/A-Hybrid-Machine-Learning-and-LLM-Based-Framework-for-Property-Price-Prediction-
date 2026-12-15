"""Paths, settings and the API key lookup for the Groundwork web app.

Nothing in this module is sent to the browser. The key is looked up on the server each time a
language-model call is made, so a key that is added or rotated is picked up without a restart.
"""
import os
import sys
import tomllib
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent            # .../Workflow file/web_app
WORKFLOW_DIR = WEB_DIR.parent                               # .../Workflow file
PROJECT_DIR = WORKFLOW_DIR.parent
FRONTEND_DIR = WEB_DIR / "frontend"
# Vercel sets VERCEL=1 on its servers; there the code folder is read-only and only /tmp can be written.
ON_VERCEL = bool(os.environ.get("VERCEL"))
# Audit log and derived caches (safe to delete). GROUNDWORK_DATA_DIR overrides the location.
DATA_DIR = Path(os.environ.get("GROUNDWORK_DATA_DIR")
                or ("/tmp/groundwork" if ON_VERCEL else WEB_DIR / "data"))
CACHE_DIR = DATA_DIR / "cache"

NOTEBOOK_PATH = WORKFLOW_DIR / "House_Price_OSEMN_Workflow_v2.ipynb"
OUTPUTS_DIR = WORKFLOW_DIR / "osemn_outputs_v2"
MANIFEST_PATH = OUTPUTS_DIR / "results_manifest.json"
TABLES_DIR = OUTPUTS_DIR / "tables"
FIGURES_DIR = OUTPUTS_DIR / "figures"
PROTOTYPE_APP_DIR = WORKFLOW_DIR / "app_v2"    # services.py and recsys_core.py (the module the notebook evaluates)
PROTOTYPE_SECRETS = PROTOTYPE_APP_DIR / ".streamlit" / "secrets.toml"
ENV_FILE = WEB_DIR / ".env"

DATA_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# The pipeline services write their audit log where this variable points. Keep the web app's log
# apart from the prototype application's own audit.db.
os.environ.setdefault("HP_PROTOTYPE_AUDIT_DB", str(DATA_DIR / "audit.db"))

if str(PROTOTYPE_APP_DIR) not in sys.path:
    sys.path.insert(0, str(PROTOTYPE_APP_DIR))


def _read_env_file(path):
    """KEY=value lines of a .env file. Quotes around the value are removed."""
    values = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("'\"")
    except OSError:
        pass
    return values


def setting(name, default=None):
    """A setting from the environment, else from web_app/.env, else the default."""
    value = os.environ.get(name)
    if value is None or value == "":
        value = _read_env_file(ENV_FILE).get(name)
    return default if value is None or value == "" else value


ACCESS_CODE_SETTING = "GROUNDWORK_ACCESS_CODE"


def access_code():
    """The examiner access code, or None when the site is open to everyone.

    Set GROUNDWORK_ACCESS_CODE (on the hosted copy: a Vercel environment variable, then redeploy) and every page
    and data request needs it; the browser asks for a user name (any) and a password (the code). Read on every
    request, so the setting is never cached in the process."""
    return setting(ACCESS_CODE_SETTING)


def _usable(key):
    return key if key and "paste-your" not in key and "your-key" not in key else None


def api_key():
    """The OpenAI key, or None.

    Order: OPENAI_API_KEY in the environment, web_app/.env, then the secrets file the prototype
    application (app_v2) already uses, so an existing configuration keeps working without copying the key."""
    key = _usable(os.environ.get("OPENAI_API_KEY")) or _usable(_read_env_file(ENV_FILE).get("OPENAI_API_KEY"))
    if key:
        return key
    try:
        with open(PROTOTYPE_SECRETS, "rb") as handle:
            return _usable(tomllib.load(handle).get("OPENAI_API_KEY"))
    except (OSError, tomllib.TOMLDecodeError):
        return None


def key_source():
    """Where the key was found, for the status endpoint. Never returns the key itself."""
    if _usable(os.environ.get("OPENAI_API_KEY")):
        return "environment variable"
    if _usable(_read_env_file(ENV_FILE).get("OPENAI_API_KEY")):
        return "web_app/.env"
    return "app_v2/.streamlit/secrets.toml" if api_key() else None


TITLE = ("A Hybrid Machine Learning and LLM-Based Framework for Property"
         " Price Prediction and Locality Recommendation")

HOST = setting("GROUNDWORK_HOST", "0.0.0.0" if ON_VERCEL else "127.0.0.1")
PORT = int(setting("GROUNDWORK_PORT", "8600"))

# Usage controls for calls that reach the language model.
LLM_REQUESTS_PER_WINDOW = int(setting("GROUNDWORK_LLM_REQUESTS", "30"))
LLM_WINDOW_SECONDS = int(setting("GROUNDWORK_LLM_WINDOW_SECONDS", "600"))
CHAT_MAX_CHARS = 2000              # one chat message
CHAT_MAX_TURNS = 12                # messages of history sent with a question
CHAT_MAX_HISTORY_CHARS = 16_000    # ... and their total length; older turns are dropped first
CHAT_MAX_OUTPUT_TOKENS = 700
QUERY_MAX_CHARS = 600              # one home-search request
EXPORT_MAX_ROWS = 100_000          # rows in one listings export
MAX_DISTANCE_KM = 500              # widest search radius, for the form and for a parsed request alike


def llm_api_url(default):
    """Override for the chat-completions URL (a proxy, or a closed port when testing failures)."""
    return setting("GROUNDWORK_LLM_API_URL", default)


def chat_model(default):
    return setting("GROUNDWORK_CHAT_MODEL", default)
