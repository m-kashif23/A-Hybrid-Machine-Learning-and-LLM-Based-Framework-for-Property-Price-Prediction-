"""Server-side client for the chat assistant, and the usage limiter for every language-model call.

The request goes to the same chat-completions endpoint and model the notebook pinned in bundle.json.
The key never leaves the server: the browser talks to /api/chat only.
"""
import json
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque

from . import config

MESSAGES = {
    400: "The language model rejected the request.",
    401: "The API key was rejected. Check OPENAI_API_KEY on the server.",
    403: "The API key is not allowed to use this model.",
    404: "The configured model was not found for this API key.",
    429: "The language model is rate-limited or the account is out of quota. Try again shortly.",
}


class LLMError(Exception):
    def __init__(self, message, code="llm_error"):
        super().__init__(message)
        self.code = code


class RateLimiter:
    """At most `limit` language-model requests per client in a sliding window."""

    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, client):
        """Seconds to wait before the next request is allowed, or 0 when this one may proceed."""
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 2048:           # forget clients whose window has passed, so the table stays small
                for name in [n for n, h in self._hits.items() if not h or now - h[-1] > self.window]:
                    del self._hits[name]
            hits = self._hits[client]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, int(self.window - (now - hits[0])) + 1)
            hits.append(now)
            return 0


limiter = RateLimiter(config.LLM_REQUESTS_PER_WINDOW, config.LLM_WINDOW_SECONDS)


def stream_chat(messages, model, api_url, max_tokens=config.CHAT_MAX_OUTPUT_TOKENS):
    """Yield the answer piece by piece. Raises LLMError with a message that is safe to show."""
    key = config.api_key()
    if not key:
        raise LLMError("No API key is configured. Set OPENAI_API_KEY on the server.", "llm_not_configured")
    payload = {"model": model, "messages": messages, "temperature": 0.2, "stream": True,
               "max_completion_tokens": max_tokens}
    request = urllib.request.Request(api_url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                              "Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    choices = json.loads(data).get("choices") or []
                except json.JSONDecodeError:
                    continue
                piece = (choices[0].get("delta") or {}).get("content") if choices else None
                if piece:
                    yield piece
    except urllib.error.HTTPError as error:
        raise LLMError(MESSAGES.get(error.code, f"The language model service returned HTTP {error.code}."),
                       f"http_{error.code}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
        raise LLMError("The language model service could not be reached. Check the internet connection and try again.",
                       "unreachable") from None
