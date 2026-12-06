"""One explicit HTTPS request per attempt. No SDK retries or redirects."""

import http.client
import json
import re
import time
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

RETRYABLE = {"network", "server_error", "rate_limit", "configuration", "interrupted"}
PAUSING = {"rate_limit", "configuration"}
TOKEN_FIELDS = ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount",
                "cachedContentTokenCount", "totalTokenCount")


@dataclass(frozen=True)
class Reply:
    elapsed: float
    text: str | None = None
    error: str | None = None
    http_status: int | None = None
    usage: dict[str, int] = field(default_factory=dict)
    model_version: str | None = None
    finish_reason: str | None = None
    cooldown_seconds: float = 0


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_delay(headers, body, now):
    value = headers.get("Retry-After", "")
    seconds = 60.0
    if value.isdecimal():
        seconds = max(seconds, int(value))
    elif value:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = max(seconds, date.timestamp() - now)
        except (TypeError, ValueError, OverflowError):
            pass
    try:
        details = json.loads(body)["error"]["details"]
        for detail in details:
            delay = detail.get("retryDelay", "")
            if isinstance(delay, str) and re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,9})?s", delay):
                seconds = max(seconds, float(delay[:-1]))
    except (ValueError, UnicodeError, AttributeError, KeyError, TypeError, RecursionError):
        pass
    return seconds


def safe_label(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value) else None


def request_payload(prompt, settings):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": settings.generation}
    return json.dumps(body, ensure_ascii=True).encode()


class Gemini:
    def __init__(self, settings, key):
        self.settings, self.key = settings, key
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.model_id}:generateContent"

    def generate(self, prompt, *, task, stage):
        request = Request(self.url, data=request_payload(prompt, self.settings),
                          headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        start = time.monotonic()
        try:
            with self.opener.open(request, timeout=self.settings.api_timeout_seconds) as response:
                raw = response.read(1024 * 1024 + 1)
        except HTTPError as error:
            with error:
                status = error.code
                kind = "http_error"
                cooldown = 0.0
                if status == 429:
                    kind = "rate_limit"
                    try:
                        cooldown = retry_delay(error.headers, error.read(65536), time.time())
                    except (OSError, http.client.HTTPException):
                        cooldown = 60.0
                elif status in (400, 401, 403, 404):
                    kind = "configuration"
                elif 500 <= status < 600 or status in (408, 425):
                    kind = "server_error"
                return Reply(time.monotonic() - start, error=kind, http_status=status,
                             cooldown_seconds=cooldown)
        except (URLError, OSError, http.client.HTTPException):
            return Reply(time.monotonic() - start, error="network")
        elapsed = time.monotonic() - start
        if len(raw) > 1024 * 1024:
            return Reply(elapsed, error="response_limit", http_status=200)
        try:
            data = json.loads(raw)
            metadata = data.get("usageMetadata") or {}
            usage = {name: metadata[name] for name in TOKEN_FIELDS
                     if type(metadata.get(name)) is int and metadata[name] >= 0}
            model = safe_label(data.get("modelVersion"))
            candidate = (data.get("candidates") or [{}])[0]
            finish = safe_label(candidate.get("finishReason"))
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "".join(part["text"] for part in parts
                           if isinstance(part.get("text"), str) and not part.get("thought"))
            text = text.replace(self.key, "[redacted]").strip()[:32768]
        except (ValueError, AttributeError, KeyError, TypeError, IndexError, RecursionError):
            return Reply(elapsed, error="response_format", http_status=200)
        if model and self.key in model:
            model = None
        if finish and self.key in finish:
            finish = None
        return Reply(elapsed, text=text or None, error=None if text else "empty_generation",
                     http_status=200, usage=usage, model_version=model, finish_reason=finish)
