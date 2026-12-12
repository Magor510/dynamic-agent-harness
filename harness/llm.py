"""LLM client interface and an OpenAI-compatible implementation with bounded retries."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Protocol

import requests


class LLMError(Exception):
    """Non-retryable LLM failure."""


class LLMAuthError(LLMError):
    """401/403: retrying cannot help."""


class LLMContextOverflow(LLMError):
    """The request does not fit in the model context window."""


class LLMTransientError(LLMError):
    """Network/5xx/429/malformed-response failures that persisted after all retries."""


class LLMConfigError(LLMError):
    """Missing configuration (environment variables)."""


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int | None = None
    source: str = "api"  # "api" = reported by the provider; anything else is a local estimate
    total_tokens: int | None = None  # as reported by the provider, when present


@dataclass(frozen=True)
class LLMResponse:
    content: str
    tool_calls: list[dict]
    usage: Usage | None = None


class LLMClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


_OVERFLOW_HINTS = ("context length", "context_length", "maximum context", "too many tokens", "context window")


def _is_context_overflow(body: str) -> bool:
    lowered = body.lower()
    return any(hint in lowered for hint in _OVERFLOW_HINTS)


MAX_RETRY_AFTER_S = 30.0


def _parse_retry_after(headers) -> float | None:
    """Seconds from a numeric Retry-After header, capped so a hostile server cannot stall the agent."""
    try:
        return min(max(float(headers.get("Retry-After")), 0.0), MAX_RETRY_AFTER_S)
    except (AttributeError, TypeError, ValueError):
        return None


def _parse_response(data: dict) -> LLMResponse:
    """Validate the response structure; raises ValueError when it is malformed."""
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("response has no choices[0].message") from exc
    if not isinstance(message, dict):
        raise ValueError("choices[0].message is not an object")
    content = message.get("content") or ""
    if not isinstance(content, str):
        raise ValueError("message.content is not a string")
    tool_calls = message.get("tool_calls") or []
    for call in tool_calls:
        function = call.get("function") if isinstance(call, dict) else None
        if not (isinstance(function, dict) and call.get("id") and function.get("name")
                and isinstance(function.get("arguments", ""), str)):
            raise ValueError("malformed tool_call in response")
    return LLMResponse(content.strip(), tool_calls, _parse_usage(data.get("usage")))


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _parse_usage(raw) -> Usage | None:
    """Provider-reported usage, or None when it is absent or not made of valid counts (callers then estimate locally).

    Cached tokens: OpenAI-style `prompt_tokens_details.cached_tokens`, falling back to DeepSeek's own
    `prompt_cache_hit_tokens`. Reasoning tokens are already part of `completion_tokens` and are not added again.
    """
    if not isinstance(raw, dict):
        return None
    prompt, completion = raw.get("prompt_tokens"), raw.get("completion_tokens", 0)
    if not (_is_count(prompt) and _is_count(completion)):
        return None
    details = raw.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if not _is_count(cached):
        cached = raw.get("prompt_cache_hit_tokens")
    total = raw.get("total_tokens")
    return Usage(prompt, completion, cached if _is_count(cached) else None, "api", total if _is_count(total) else None)


class OpenAIClient:
    def __init__(self, base_url: str, api_key: str, model: str, *, timeout: float = 120.0,
                 max_retries: int = 3, backoff_s: float = 1.0, temperature: float = 0.1,
                 max_tokens: int = 4096, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_s = backoff_s
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        self._session = session or requests.Session()
        self._sleep = sleep

    def __repr__(self) -> str:  # the API key lives in the headers: never expose it through repr/logging
        return f"OpenAIClient(url={self.url!r}, model={self.model!r})"

    @classmethod
    def from_env(cls, **kwargs) -> "OpenAIClient":
        names = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")
        values = {name: os.environ.get(name, "").strip() for name in names}  # a pasted trailing newline would break the header
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise LLMConfigError(f"missing environment variables: {', '.join(missing)}")
        return cls(values["LLM_BASE_URL"], values["LLM_API_KEY"], values["LLM_MODEL"], **kwargs)

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        payload = {"model": self.model, "messages": messages, "temperature": self.temperature,
                   "max_tokens": self.max_tokens}
        if tools:
            payload.update(tools=tools, tool_choice="auto")
        last_failure = "unknown"
        retry_after: float | None = None
        for attempt in range(self.max_retries + 1):
            retry_after = None
            try:
                response = self._session.post(self.url, json=payload, headers=self._headers,
                                              timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_failure = f"network error ({type(exc).__name__})"
            else:
                status = response.status_code
                if status in (401, 403):
                    raise LLMAuthError(f"authorization failed (HTTP {status})")
                if status == 400 and _is_context_overflow(response.text):
                    raise LLMContextOverflow("request exceeds the model context window")
                if status == 429 or status >= 500:
                    last_failure = f"HTTP {status}"
                    retry_after = _parse_retry_after(getattr(response, "headers", None))
                elif status >= 400:
                    raise LLMError(f"HTTP {status}: {response.text[:200]}")
                else:
                    try:
                        return _parse_response(response.json())
                    except ValueError as exc:  # includes JSON decode errors
                        last_failure = f"malformed response ({exc})"
            if attempt < self.max_retries:
                delay = self.backoff_s * 2 ** attempt
                self._sleep(max(delay, retry_after) if retry_after is not None else delay)
        raise LLMTransientError(f"LLM request failed after {self.max_retries + 1} attempts: {last_failure}")
