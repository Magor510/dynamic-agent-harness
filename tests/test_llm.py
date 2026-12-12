"""OpenAI-compatible client: retries, backoff, auth, overflow, malformed responses, secret hygiene."""
from __future__ import annotations

import pytest
import requests

from harness.llm import (LLMAuthError, LLMConfigError, LLMContextOverflow, LLMError, LLMTransientError, OpenAIClient)

GOOD = {"choices": [{"message": {"content": " hello ", "tool_calls": [
    {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": "{\"command\": \"ls\"}"}}]}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 7, "prompt_tokens_details": {"cached_tokens": 64}}}


class FakeResponse:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text or str(payload)

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def client(session, retries=3, sleeps=None):
    return OpenAIClient("http://example.test/v1/", "KEY-123", "m", session=session, max_retries=retries,
                        backoff_s=1.0, sleep=(sleeps.append if sleeps is not None else lambda s: None))


def test_successful_call_parses_content_tool_calls_and_real_usage():
    session = FakeSession(FakeResponse(200, GOOD))
    response = client(session).chat([{"role": "user", "content": "x"}], [{"type": "function"}])
    assert response.content == "hello" and response.tool_calls[0]["id"] == "c1"
    assert (response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.cached_tokens) == (100, 7, 64)
    assert response.usage.source == "api"
    call = session.calls[0]
    assert call["url"] == "http://example.test/v1/chat/completions" and call["timeout"] == 120.0
    assert call["json"]["tool_choice"] == "auto"


def test_missing_usage_is_reported_as_none():
    payload = {"choices": [{"message": {"content": "hi"}}]}
    assert client(FakeSession(FakeResponse(200, payload))).chat([], []).usage is None


def test_retries_429_and_5xx_with_exponential_backoff_then_succeeds():
    sleeps = []
    session = FakeSession(FakeResponse(429), FakeResponse(503), FakeResponse(200, GOOD))
    assert client(session, sleeps=sleeps).chat([], []).content == "hello"
    assert len(session.calls) == 3 and sleeps == [1.0, 2.0]


def test_network_errors_are_retried_and_then_reported_without_looping_forever():
    session = FakeSession(*[requests.ConnectionError("down")] * 4)
    with pytest.raises(LLMTransientError, match="after 4 attempts"):
        client(session).chat([], [])
    assert len(session.calls) == 4


def test_timeout_is_retried():
    session = FakeSession(requests.Timeout("slow"), FakeResponse(200, GOOD))
    assert client(session).chat([], []).content == "hello"


@pytest.mark.parametrize("status", [401, 403])
def test_auth_errors_are_not_retried(status):
    session = FakeSession(FakeResponse(status, text="denied"))
    with pytest.raises(LLMAuthError):
        client(session).chat([], [])
    assert len(session.calls) == 1


def test_context_overflow_is_detected_and_not_retried():
    session = FakeSession(FakeResponse(400, text="This model's maximum context length is 8192 tokens"))
    with pytest.raises(LLMContextOverflow):
        client(session).chat([], [])
    assert len(session.calls) == 1


def test_other_client_errors_are_not_retried():
    session = FakeSession(FakeResponse(422, text="bad field"))
    with pytest.raises(LLMError, match="HTTP 422"):
        client(session).chat([], [])
    assert len(session.calls) == 1


@pytest.mark.parametrize("payload", [{"choices": []}, {"no": "choices"},
                                      {"choices": [{"message": {"tool_calls": [{"id": "x"}]}}]},
                                      {"choices": [{"message": {"content": 5}}]}])
def test_malformed_responses_are_retried_then_fail(payload):
    session = FakeSession(*[FakeResponse(200, payload)] * 4)
    with pytest.raises(LLMTransientError, match="malformed"):
        client(session).chat([], [])
    assert len(session.calls) == 4


def test_non_json_body_counts_as_malformed():
    session = FakeSession(*[FakeResponse(200, None, text="<html>")] * 4)
    with pytest.raises(LLMTransientError):
        client(session).chat([], [])


def test_api_key_never_appears_in_error_messages():
    session = FakeSession(*[FakeResponse(500, text="oops")] * 4)
    with pytest.raises(LLMTransientError) as failure:
        client(session).chat([], [])
    assert "KEY-123" not in str(failure.value)
    auth = FakeSession(FakeResponse(401, text="bad key"))
    with pytest.raises(LLMAuthError) as failure:
        client(auth).chat([], [])
    assert "KEY-123" not in str(failure.value)


def test_from_env_requires_all_variables(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMConfigError, match="LLM_BASE_URL"):
        OpenAIClient.from_env()
    monkeypatch.setenv("LLM_BASE_URL", "http://x/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "m")
    assert OpenAIClient.from_env().model == "m"
