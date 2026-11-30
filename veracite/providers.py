"""LLM provider layer.

Stack (outermost first):  Retrying -> Chaos (failure injection) -> Caching (record/replay) -> real provider

  * Real providers: Gemini (google-genai SDK, free tier) and any OpenAI-compatible endpoint (Groq, OpenRouter,
    a local Ollama). Swapping vendors is a config change, not a code change.
  * Caching: every request is hashed; responses are stored as JSON "cassettes". `auto` records on miss and replays
    on hit, so the eval suite is reproducible and re-runs cost zero tokens. `replay` never touches the network.
  * Chaos: deterministic failure injection used by tests and the demo. Sits *outside* the cache, so corrupted
    responses are never written to cassettes.
  * Retrying: exponential backoff with jitter for rate limits and timeouts.

Message format is provider-neutral:
  {"role": "user", "content": str}
  {"role": "assistant", "content": str | None, "tool_calls": [{"id", "name", "args", "signature"?}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": dict}
"""
from __future__ import annotations

import base64
import contextvars
import copy
import hashlib
import hmac
import logging
import json
import random
import re
import secrets
import socket
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .config import settings

logger = logging.getLogger(__name__)
_MODEL_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar("veracite_model_deadline", default=None)
_DEMO_CACHE_SECRET = secrets.token_bytes(32)
_DEMO_CACHE_LOCK = threading.Lock()
_DEMO_CACHE: OrderedDict[str, tuple[float, ProviderResponse]] = OrderedDict()
_DEMO_CACHE_TTL_S = 900
_DEMO_CACHE_MAX_ENTRIES = 128


@contextmanager
def model_time_budget(seconds: float):
    token = _MODEL_DEADLINE.set(time.monotonic() + max(0.1, seconds))
    try:
        yield
    finally:
        _MODEL_DEADLINE.reset(token)


def _gemini_httpx_client(connect_timeout_s: float):
    """Build a Gemini transport with distinct connect and response timeouts.

    google-genai passes its scalar HttpOptions timeout to every request. This
    client preserves that value for read/write waits while keeping connection
    establishment bounded separately.
    """
    import httpx2

    class GeminiHttpxClient(httpx2.Client):
        def request(self, *args, timeout=None, **kwargs):
            if isinstance(timeout, (int, float)):
                deadline = _MODEL_DEADLINE.get()
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Veracite model time budget expired")
                    timeout = min(float(timeout), remaining)
                timeout = httpx2.Timeout(
                    float(timeout),
                    connect=min(connect_timeout_s, float(timeout)),
                )
            return super().request(*args, timeout=timeout, **kwargs)

    return GeminiHttpxClient(timeout=httpx2.Timeout(120.0, connect=connect_timeout_s))


class ProviderError(Exception):
    retryable = False
    category = "provider_error"


class RateLimitError(ProviderError):
    retryable = True
    category = "rate_limit"


class ProviderTimeout(ProviderError):
    retryable = True
    category = "timeout"


class AuthenticationError(ProviderError):
    category = "authentication"


class InvalidModelError(ProviderError):
    category = "invalid_model"


class InvalidRequestError(ProviderError):
    category = "invalid_request"


class QuotaError(ProviderError):
    category = "quota_exhausted"


class ProviderNetworkError(ProviderError):
    retryable = True
    category = "network"


class ProviderUnavailableError(ProviderError):
    retryable = True
    category = "provider_unavailable"


class CassetteMiss(ProviderError):
    pass


def _retryable_transport_error(exc: Exception) -> bool:
    """Identify connection-layer failures that can recover on a later attempt."""
    name = type(exc).__name__.lower()
    return isinstance(exc, (ConnectionError, socket.gaierror)) or any(
        token in name for token in ("connecterror", "networkerror", "transporterror", "readerror", "writeerror", "remoteprotocolerror")
    )


def _retry_after_seconds(exc: Exception) -> float | None:
    """Read Google RetryInfo or Retry-After without retaining response text."""
    candidates = []
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers:
        candidates.append(headers.get("retry-after"))
    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        error = details.get("error", details)
        for item in error.get("details", []) if isinstance(error, dict) else []:
            if isinstance(item, dict) and item.get("@type", "").endswith("google.rpc.RetryInfo"):
                candidates.append(item.get("retryDelay"))
    for value in candidates:
        if isinstance(value, (float, int)):
            return max(0.0, float(value))
        if isinstance(value, str):
            match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*s?\s*", value)
            if match:
                return max(0.0, float(match.group(1)))
    return None


def _safe_provider_detail(value: object, api_key: str | None = None) -> str:
    """Keep useful provider diagnostics while removing credentials and common PII patterns."""
    detail = str(value or "")
    if api_key:
        detail = detail.replace(api_key, "[REDACTED_KEY]")
    detail = re.sub(r"(?i)AIza[0-9A-Za-z_-]{20,}", "[REDACTED_KEY]", detail)
    detail = re.sub(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@", r"\1[REDACTED]@", detail)
    for pattern, label in (
        (r"\b\d{3}-\d{2}-\d{4}\b", "SSN"),
        (r"\b(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]?\d{3}[-. ]?\d{4}\b", "PHONE"),
        (r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", "EMAIL"),
        (r"\b(?:MRN|Medical record(?: number)?)[:#\s]*[A-Z0-9-]{4,}\b", "MRN"),
        (r"\bSYN-\d{3}\b", "PATIENT"),
        (r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b", "DATE"),
    ):
        detail = re.sub(pattern, f"[{label}]", detail, flags=re.IGNORECASE)
    return detail[:400]


def _gemini_error_detail(exc: Exception, status_code: int | None = None) -> tuple[str, str | None]:
    """Return a safe summary from Google's structured error, never raw provider text/body.

    Provider error messages are untrusted and may echo request details. Keep only a
    category summary, HTTP status, and Google's machine-readable status enum.
    """
    payload = getattr(exc, "response_json", None)
    if not isinstance(payload, dict):
        payload = getattr(exc, "details", None)
    error = payload.get("error", payload) if isinstance(payload, dict) else {}
    raw = error.get("message", "") if isinstance(error, dict) else ""
    if not raw:
        # Some SDK/APIError versions retain the JSON in `.message`; parse only
        # recognized structured fields and never log the serialized body.
        raw_message = getattr(exc, "message", None)
        try:
            parsed = json.loads(raw_message) if isinstance(raw_message, str) else {}
            raw_error = parsed.get("error", parsed) if isinstance(parsed, dict) else {}
            raw = raw_error.get("message", "") if isinstance(raw_error, dict) else ""
            if not isinstance(error, dict):
                error = raw_error
        except (TypeError, ValueError):
            raw = ""
    lowered = str(raw).lower()
    if "api key" in lowered and any(x in lowered for x in ("invalid", "not valid", "incorrect")):
        summary = "API key rejected by Gemini."
    elif status_code == 404:
        summary = "Requested model or API resource was not found."
    elif status_code == 400:
        summary = "Gemini rejected the request configuration."
    elif status_code == 429 and _is_quota_exhaustion(str(raw)):
        summary = "Gemini quota or billing limit is exhausted."
    elif status_code == 429:
        summary = "Gemini rate limit reached."
    elif status_code in (408, 504):
        summary = "Gemini request timed out upstream."
    elif status_code in (500, 502, 503):
        summary = "Gemini reported a temporary service error."
    else:
        summary = "Gemini returned an API error."
    api_status = error.get("status") if isinstance(error, dict) else None
    if not isinstance(api_status, str) or not re.fullmatch(r"[A-Z_]{1,48}", api_status):
        api_status = None
    return summary, api_status


def _is_quota_exhaustion(detail: str) -> bool:
    lowered = detail.lower()
    if any(token in lowered for token in ("per minute", "rate limit", "too many requests", "retry after")):
        return False
    return any(token in lowered for token in ("quota exceeded", "quota has been", "billing", "daily limit", "per day"))


def openai_compat_ready() -> tuple[bool, str]:
    """Validate the target before constructing a client, including local keyless Ollama."""
    if not settings.model.strip():
        return False, "Set VERACITE_MODEL to a model name supported by the configured endpoint."
    url = (settings.openai_base_url or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, "Set OPENAI_BASE_URL to an OpenAI-compatible endpoint."
    local_hosts = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    is_local = parsed.hostname.lower() in local_hosts or parsed.hostname.lower().endswith((".localhost", ".local"))
    if not settings.openai_api_key and not is_local:
        return False, "OPENAI_API_KEY is required for a remote OpenAI-compatible endpoint."
    return True, "local endpoint" if is_local else "live"


@dataclass
class ProviderResponse:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cached: bool = False
    latency_ms: float = 0.0

    def to_cassette(self) -> dict:
        return {"text": self.text, "tool_calls": self.tool_calls, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out}


class BaseProvider:
    name = "base"
    model = ""

    def chat(self, system: str, messages: list[dict], tools: list[dict] | None = None, json_mode: bool = False) -> ProviderResponse:
        raise NotImplementedError


# ---------------------------------------------------------------- Gemini
class GeminiProvider(BaseProvider):
    name = "gemini"

    def __init__(self, model: str | None = None, api_key: str | None = None):
        from google import genai
        from google.genai import types
        self.types = types
        self.model = model or settings.model
        if not self.model.strip():
            raise ProviderError("VERACITE_MODEL must name a Gemini model.")
        key = api_key or settings.gemini_api_key
        if not key:
            raise ProviderError("GEMINI_API_KEY is not set. Add it to your .env file (see README, step 3).")
        self.client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                api_version=settings.gemini_api_version,
                timeout=int(settings.llm_read_timeout_s * 1000),
                httpx_client=_gemini_httpx_client(settings.llm_connect_timeout_s),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def _contents(self, messages: list[dict]):
        T = self.types
        out, pending_tool_parts = [], []
        for m in messages:
            if m["role"] != "tool" and pending_tool_parts:
                out.append(T.Content(role="user", parts=pending_tool_parts)); pending_tool_parts = []
            if m["role"] == "user":
                out.append(T.Content(role="user", parts=[T.Part(text=m["content"])]))
            elif m["role"] == "assistant":
                parts = [T.Part(text=m["content"])] if m.get("content") else []
                for tc in m.get("tool_calls", []):
                    kw = {"function_call": T.FunctionCall(name=tc["name"], args=tc["args"])}
                    if tc.get("signature"):   # Gemini thinking models require the signature to be echoed back
                        kw["thought_signature"] = base64.b64decode(tc["signature"])
                    parts.append(T.Part(**kw))
                out.append(T.Content(role="model", parts=parts))
            elif m["role"] == "tool":
                pending_tool_parts.append(T.Part.from_function_response(name=m["name"], response=m["content"]))
        if pending_tool_parts:
            out.append(T.Content(role="user", parts=pending_tool_parts))
        return out

    def chat(self, system, messages, tools=None, json_mode=False):
        from google.genai import errors
        T = self.types
        cfg = dict(system_instruction=system,
                   **({"thinking_config": T.ThinkingConfig(thinking_level=settings.thinking_level)} if settings.thinking_level else {}),
                   automatic_function_calling=T.AutomaticFunctionCallingConfig(disable=True),
                   max_output_tokens=settings.llm_max_output_tokens)
        # Gemini 3+ no longer uses sampling parameters such as temperature.
        # Keep the configured temperature for older Gemini model families.
        family = re.match(r"^gemini-(\d+)", self.model)
        if not family or int(family.group(1)) < 3:
            cfg["temperature"] = settings.temperature
        history_has_tools = any(m["role"] == "tool" or m.get("tool_calls") for m in messages)
        declared = tools
        if not tools and history_has_tools:
            # Turns after tool use keep the declarations (the history references them) but forbid new calls.
            from .tools import TOOL_DECLARATIONS
            declared = TOOL_DECLARATIONS
            cfg["tool_config"] = T.ToolConfig(function_calling_config=T.FunctionCallingConfig(mode="NONE"))
        if declared:
            cfg["tools"] = [T.Tool(function_declarations=[
                T.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["parameters"]) for t in declared])]
        elif json_mode:
            cfg["response_mime_type"] = "application/json"
        t0 = time.perf_counter()
        try:
            resp = self.client.models.generate_content(model=self.model, contents=self._contents(messages),
                                                       config=T.GenerateContentConfig(**cfg))
        except errors.APIError as e:
            code = getattr(e, "code", None)
            status = code if isinstance(code, int) else getattr(getattr(e, "response", None), "status_code", None)
            detail, api_status = _gemini_error_detail(e, status)
            suffix = f": {detail}" if detail else ""
            auth_invalid = "api key rejected" in detail.lower()
            if status in (401, 403) or auth_invalid:
                err = AuthenticationError(f"Gemini authentication failed (HTTP {status or code or 'unknown'}){suffix}")
                err.status_code = status
                err.api_status = api_status
                err.provider_detail = detail
                raise err from e
            if status == 404:
                err = InvalidModelError(f"Gemini model or API resource was not found (HTTP 404){suffix}")
                err.status_code = status
                err.api_status = api_status
                err.provider_detail = detail
                raise err from e
            if status == 400:
                err = InvalidRequestError(f"Gemini rejected the request (HTTP 400){suffix}")
                err.status_code = status
                err.api_status = api_status
                err.provider_detail = detail
                raise err from e
            if status == 429:
                if _is_quota_exhaustion(detail):
                    err = QuotaError(f"Gemini quota is exhausted (HTTP 429){suffix}")
                else:
                    err = RateLimitError(f"Gemini rate limit reached (HTTP 429){suffix}")
                err.status_code = status or code
                err.api_status = api_status
                err.provider_detail = detail
                err.retry_after_s = _retry_after_seconds(e)
                raise err from e
            if status in (408, 504):
                err = ProviderTimeout(f"Gemini request timed out (HTTP {status}){suffix}")
                err.status_code = status
                err.api_status = api_status
                err.provider_detail = detail
                err.retry_after_s = _retry_after_seconds(e)
                raise err from e
            if status in (500, 502, 503):
                err = ProviderUnavailableError(f"Gemini service unavailable (HTTP {status}){suffix}")
                err.status_code = status
                err.api_status = api_status
                err.provider_detail = detail
                err.retry_after_s = _retry_after_seconds(e)
                raise err from e
            err = ProviderError(f"Gemini API error (HTTP {status or 'unknown'}){suffix}")
            err.category = "api_error"
            err.status_code = status
            err.api_status = api_status
            err.provider_detail = detail
            raise err from e
        except Exception as e:  # httpx timeouts and network errors
            detail = _safe_provider_detail(str(e), settings.gemini_api_key)
            if "timeout" in type(e).__name__.lower() or "timed out" in detail.lower():
                err = ProviderTimeout(f"Gemini transport timeout ({type(e).__name__})" + (f": {detail}" if detail else "."))
                err.status_code = None
                raise err from e
            # The SDK can surface DNS, TLS and connection resets outside APIError.
            # Retry those transient transport failures with the same bounded backoff.
            retryable = _retryable_transport_error(e)
            if retryable:
                err = ProviderNetworkError(f"Gemini network connection failed ({type(e).__name__})" + (f": {detail}" if detail else "."))
            else:
                err = ProviderError(f"Gemini client error ({type(e).__name__})" + (f": {detail}" if detail else "."))
                err.category = "client_error"
            err.status_code = None
            raise err from e
        text, calls = "", []
        cand = (resp.candidates or [None])[0]
        for p in (cand.content.parts if cand and cand.content and cand.content.parts else []):
            if p.function_call:
                calls.append({"id": f"call_{len(calls)}", "name": p.function_call.name, "args": dict(p.function_call.args or {}),
                              "signature": base64.b64encode(p.thought_signature).decode() if p.thought_signature else None})
            elif p.text and not p.thought:
                text += p.text
        u = resp.usage_metadata
        tin = (u.prompt_token_count or 0) if u else 0
        tout = ((u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", 0) or 0)) if u else 0
        return ProviderResponse(text, calls, tin, tout, latency_ms=(time.perf_counter() - t0) * 1000)


# ---------------------------------------------------------------- OpenAI-compatible (Groq, OpenRouter, Ollama...)
class OpenAICompatProvider(BaseProvider):
    name = "openai_compat"

    def __init__(self, model: str | None = None):
        import openai
        ready, reason = openai_compat_ready()
        if not ready:
            raise ProviderError(reason)
        self.openai = openai
        self.model = model or settings.model
        self.client = openai.OpenAI(base_url=settings.openai_base_url, api_key=settings.openai_api_key or "not-needed",
                                    timeout=settings.llm_timeout_s)

    def chat(self, system, messages, tools=None, json_mode=False):
        msgs = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                d = {"role": "assistant", "content": m.get("content") or None}
                if m.get("tool_calls"):
                    d["tool_calls"] = [{"id": tc["id"], "type": "function",
                                        "function": {"name": tc["name"], "arguments": json.dumps(tc["args"])}} for tc in m["tool_calls"]]
                msgs.append(d)
            else:
                msgs.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": json.dumps(m["content"])})
        kw = {"model": self.model, "messages": msgs, "temperature": settings.temperature}
        if tools:
            kw["tools"] = [{"type": "function", "function": t} for t in tools]
        elif json_mode:
            kw["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        try:
            r = self.client.chat.completions.create(**kw)
        except self.openai.RateLimitError as e:
            raise RateLimitError(str(e)[:200]) from e
        except self.openai.APITimeoutError as e:
            raise ProviderTimeout(str(e)[:200]) from e
        except self.openai.APIStatusError as e:
            err = ProviderError(f"OpenAI-compatible API error {e.status_code}: {str(e)[:260]}")
            err.retryable = e.status_code >= 500 or e.status_code == 408
            raise err from e
        except self.openai.APIError as e:
            raise ProviderError(str(e)[:300]) from e
        msg = r.choices[0].message
        calls = [{"id": tc.id, "name": tc.function.name, "args": json.loads(tc.function.arguments or "{}")} for tc in (msg.tool_calls or [])]
        u = r.usage
        return ProviderResponse(msg.content or "", calls, u.prompt_tokens if u else 0, u.completion_tokens if u else 0,
                                latency_ms=(time.perf_counter() - t0) * 1000)


# ---------------------------------------------------------------- Scripted (tests)
class ScriptedProvider(BaseProvider):
    """Returns pre-written responses in order. Used by unit tests to exercise every code path offline."""
    name = "scripted"
    model = "scripted"

    def __init__(self, responses: list[ProviderResponse | Exception]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def chat(self, system, messages, tools=None, json_mode=False):
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools, "json_mode": json_mode})
        if not self.responses:
            raise ProviderError("ScriptedProvider ran out of responses")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


# ---------------------------------------------------------------- wrappers
class CachingProvider(BaseProvider):
    def __init__(self, inner: BaseProvider, mode: str | None = None, directory: Path | None = None):
        self.inner, self.mode = inner, (mode or settings.cache_mode)
        self.name, self.model = inner.name, inner.model
        self.dir = directory or settings.cassette_dir
        self.dir.mkdir(parents=True, exist_ok=True)

    def _key(self, system, messages, tools, json_mode) -> str:
        clean = [{k: v for k, v in m.items() if k != "tool_calls"} | (
            {"tool_calls": [{"name": t["name"], "args": t["args"]} for t in m["tool_calls"]]} if m.get("tool_calls") else {})
            for m in messages]
        blob = json.dumps({"p": self.inner.name, "m": self.inner.model, "think": settings.thinking_level, "s": system, "msgs": clean,
                           "t": [t["name"] for t in tools or []], "j": json_mode}, sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:24]

    def chat(self, system, messages, tools=None, json_mode=False):
        if self.mode == "off":
            return self.inner.chat(system, messages, tools, json_mode)
        path = self.dir / f"{self._key(system, messages, tools, json_mode)}.json"
        if path.exists() and self.mode in ("auto", "replay"):
            d = json.loads(path.read_text(encoding="utf-8"))
            return ProviderResponse(d["text"], d["tool_calls"], d["tokens_in"], d["tokens_out"], cached=True)
        if self.mode == "replay":
            raise CassetteMiss(f"No cassette for this request ({path.name}). Run once with VERACITE_CACHE=auto and an API key.")
        r = self.inner.chat(system, messages, tools, json_mode)
        path.write_text(json.dumps(r.to_cassette(), indent=1), encoding="utf-8")
        return r


class DemoMemoryCacheProvider(BaseProvider):
    """Opt-in, process-local cache. Stores successful provider responses only; never writes prompts or answers to disk."""

    def __init__(self, inner: BaseProvider):
        self.inner = inner
        self.name, self.model = inner.name, inner.model

    def _key(self, system, messages, tools, json_mode) -> str:
        clean = [{k: v for k, v in m.items() if k != "tool_calls"} | (
            {"tool_calls": [{"name": t["name"], "args": t["args"]} for t in m["tool_calls"]]} if m.get("tool_calls") else {})
            for m in messages]
        payload = json.dumps({"provider": self.inner.name, "model": self.inner.model,
                              "api_version": settings.gemini_api_version, "thinking": settings.thinking_level,
                              "system": system, "messages": clean,
                              "tools": tools or [], "json_mode": json_mode},
                             sort_keys=True, default=str, separators=(",", ":")).encode()
        return hmac.new(_DEMO_CACHE_SECRET, payload, hashlib.sha256).hexdigest()

    def chat(self, system, messages, tools=None, json_mode=False):
        key = self._key(system, messages, tools, json_mode)
        now = time.monotonic()
        with _DEMO_CACHE_LOCK:
            for old_key, (expires, _) in list(_DEMO_CACHE.items()):
                if expires <= now:
                    del _DEMO_CACHE[old_key]
            saved = _DEMO_CACHE.get(key)
            if saved:
                _DEMO_CACHE.move_to_end(key)
                response = copy.deepcopy(saved[1])
                response.cached = True
                response.tokens_in = response.tokens_out = 0
                response.latency_ms = 0.0
                return response
        response = self.inner.chat(system, messages, tools, json_mode)
        with _DEMO_CACHE_LOCK:
            _DEMO_CACHE[key] = (time.monotonic() + _DEMO_CACHE_TTL_S, copy.deepcopy(response))
            _DEMO_CACHE.move_to_end(key)
            while len(_DEMO_CACHE) > _DEMO_CACHE_MAX_ENTRIES:
                _DEMO_CACHE.popitem(last=False)
        return response


class ChaosProvider(BaseProvider):
    """Deterministic failure injection for demos and tests."""

    def __init__(self, inner: BaseProvider, chaos: set[str]):
        self.inner, self.chaos = inner, set(chaos)
        self.name, self.model = inner.name, inner.model
        self._rate_limited = 0
        self._corrupted = False

    def chat(self, system, messages, tools=None, json_mode=False):
        if "provider_timeout" in self.chaos:
            raise ProviderTimeout("Injected failure: provider did not respond before the timeout.")
        if "rate_limit" in self.chaos and self._rate_limited < 1:
            self._rate_limited += 1
            raise RateLimitError("Injected failure: HTTP 429 Too Many Requests.")
        r = self.inner.chat(system, messages, tools, json_mode)
        if not self._corrupted and r.text.strip() and not r.tool_calls:
            if "malformed_json" in self.chaos:
                self._corrupted = True
                return ProviderResponse(r.text[: max(10, len(r.text) // 2)], [], r.tokens_in, r.tokens_out, r.cached, r.latency_ms)
            if "schema_violation" in self.chaos:
                self._corrupted = True
                return ProviderResponse(json.dumps({"status": "probably_fine", "claims": "see notes"}), [], r.tokens_in, r.tokens_out, r.cached, r.latency_ms)
        return r


class RetryingProvider(BaseProvider):
    def __init__(self, inner: BaseProvider, max_retries: int | None = None, base_delay: float = 2.0,
                 max_delay: float = 30.0, log=None):
        self.inner = inner
        self.name, self.model = inner.name, inner.model
        self.max_retries = settings.llm_max_retries if max_retries is None else max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.events: list[dict] = []

    def chat(self, system, messages, tools=None, json_mode=False):
        attempt = 0
        while True:
            deadline = _MODEL_DEADLINE.get()
            if deadline is not None and time.monotonic() >= deadline:
                err = ProviderTimeout("The model request exceeded Veracite's overall time budget.")
                err.retryable = False
                raise err
            try:
                return self.inner.chat(system, messages, tools, json_mode)
            except ProviderError as e:
                attempt += 1
                if not e.retryable or attempt > self.max_retries:
                    if isinstance(e, ProviderError):
                        logger.error("LLM provider failed: provider=%s category=%s error_type=%s status=%s detail=%s",
                                     self.name, getattr(e, "category", "provider_error"), type(e).__name__,
                                     getattr(e, "status_code", None) or "unknown", _safe_provider_detail(e, settings.gemini_api_key))
                    raise
                exponential = self.base_delay * 2 ** (attempt - 1)
                retry_after = getattr(e, "retry_after_s", None)
                delay = max(exponential * (0.8 + 0.4 * random.random()),
                            min(self.max_delay, retry_after or 0.0))
                delay = min(self.max_delay, delay)
                if deadline is not None and time.monotonic() + delay >= deadline:
                    raise
                self.events.append({"type": type(e).__name__, "attempt": attempt, "backoff_s": round(delay, 2),
                                    "status_code": getattr(e, "status_code", None)})
                logger.warning("Retrying transient LLM provider failure: provider=%s category=%s error_type=%s status=%s detail=%s attempt=%s/%s backoff_s=%.2f",
                               self.name, getattr(e, "category", "provider_error"), type(e).__name__,
                               getattr(e, "status_code", None) or "unknown", _safe_provider_detail(e, settings.gemini_api_key), attempt,
                               self.max_retries, delay)
                time.sleep(delay)


def build_provider(chaos: set[str] | None = None, cache_mode: str | None = None, base: BaseProvider | None = None,
                   backoff: float = 2.0) -> RetryingProvider:
    chaos = settings.chaos if chaos is None else chaos
    if base is None:
        if (cache_mode or settings.cache_mode) == "replay":
            base = _ReplayOnly()
        elif settings.provider == "openai_compat":
            base = OpenAICompatProvider()
        elif settings.provider == "gemini":
            base = GeminiProvider()
        else:
            raise ProviderError(f"Unsupported VERACITE_PROVIDER: {settings.provider}")
    mode = cache_mode or settings.cache_mode
    if isinstance(base, ScriptedProvider):
        inner = base
    elif mode == "demo":
        inner = DemoMemoryCacheProvider(base)
    else:
        inner = CachingProvider(base, mode)
    provider = RetryingProvider(ChaosProvider(inner, chaos), base_delay=backoff)
    provider.cache_mode = mode
    return provider


class _ReplayOnly(BaseProvider):
    """Stand-in used in replay mode so no API key or network is needed."""
    def __init__(self):
        self.name = "gemini" if settings.provider == "gemini" else settings.provider
        self.model = settings.model

    def chat(self, *a, **k):
        raise CassetteMiss("Replay mode: request not found in cassettes.")
