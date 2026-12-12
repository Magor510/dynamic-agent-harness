"""DeepSeek-compatible API integration, tested against mocked HTTP responses.

No test here needs an API key or sends a request over the network: every response comes from a fake session, and the
autouse fixture in conftest.py makes any non-loopback connection fail the test.
"""
from __future__ import annotations

import copy
import json
import logging
import socket

import pytest
import requests

from harness.agent import Agent, AgentConfig
from harness.llm import (LLMAuthError, LLMConfigError, LLMContextOverflow, LLMError, LLMTransientError, OpenAIClient,
                         _parse_response)
from harness.skills import Skill, SkillRegistry
from tests.test_llm import FakeResponse, FakeSession

KEY = "sk-test-dummy-key-not-real-0000"  # obviously fake: must not look like a real key to secret scanners


def usage(prompt=120, completion=30, cached=64, total=None, native_hit=None):
    data = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion if total is None else total,
            "prompt_tokens_details": {"cached_tokens": cached}, "completion_tokens_details": {"reasoning_tokens": 0},
            "prompt_cache_hit_tokens": cached if native_hit is None else native_hit,
            "prompt_cache_miss_tokens": prompt - cached}
    return data


def reply_json(content="", tool_calls=None, reasoning=None, finish="stop", **usage_kwargs):
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {"id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": "deepseek-chat",
            "choices": [{"index": 0, "message": message, "logprobs": None, "finish_reason": finish}],
            "usage": usage(**usage_kwargs), "system_fingerprint": "fp_test"}


def call(call_id, name, arguments, index=0):
    return {"index": index, "id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


class SnapshotSession(FakeSession):
    """Records a deep copy of each request body: what was sent must not change when the agent extends its history."""

    def post(self, url, json=None, headers=None, timeout=None):
        return super().post(url, json=copy.deepcopy(json), headers=headers, timeout=timeout)


def client(*outcomes, **kwargs):
    session = SnapshotSession(*outcomes)
    kwargs.setdefault("backoff_s", 0.0)
    return OpenAIClient("https://api.deepseek.com", KEY, "deepseek-chat", session=session, sleep=lambda s: None, **kwargs), session


def agent_for(llm, tmp_path, **config):
    registry = SkillRegistry([Skill("alpha-tool", "alpha", "Usage: a")])
    return Agent(llm, tmp_path, registry, AgentConfig(**config))


def ok(payload):
    return FakeResponse(200, payload)


# --- configuration -----------------------------------------------------------------------------------------------

def test_from_env_reads_all_three_variables_and_trims_whitespace(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", " https://api.deepseek.com/v1 \n")
    monkeypatch.setenv("LLM_API_KEY", f"{KEY}\r\n")
    monkeypatch.setenv("LLM_MODEL", " deepseek-chat ")
    session = FakeSession(ok(reply_json("hi")))
    built = OpenAIClient.from_env(session=session)
    built.chat([{"role": "user", "content": "x"}], [])
    sent = session.calls[0]
    assert sent["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert sent["json"]["model"] == "deepseek-chat"
    assert sent["headers"]["Authorization"] == f"Bearer {KEY}" and sent["headers"]["Content-Type"] == "application/json"


@pytest.mark.parametrize("base", ["https://api.deepseek.com", "https://api.deepseek.com/", "https://api.deepseek.com/v1",
                                  "https://api.deepseek.com/v1/"])
def test_base_url_variants_all_resolve_to_the_chat_completions_endpoint(base):
    built = OpenAIClient(base, KEY, "m")
    assert built.url.endswith("/chat/completions") and "//chat" not in built.url.replace("https://", "")


@pytest.mark.parametrize("missing", ["LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"])
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_each_missing_or_blank_variable_is_reported_by_name_without_leaking_others(monkeypatch, missing, blank):
    values = {"LLM_BASE_URL": "https://api.deepseek.com", "LLM_API_KEY": KEY, "LLM_MODEL": "deepseek-chat"}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    if blank is None:
        monkeypatch.delenv(missing)
    else:
        monkeypatch.setenv(missing, blank)
    with pytest.raises(LLMConfigError) as failure:
        OpenAIClient.from_env()
    assert missing in str(failure.value) and KEY not in str(failure.value)


# --- request format -----------------------------------------------------------------------------------------------

def test_request_carries_system_user_and_tool_messages_and_tool_definitions_unchanged():
    messages = [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "TASK"},
                {"role": "assistant", "content": None, "tool_calls": [call("c1", "bash", "{}")]},
                {"role": "tool", "tool_call_id": "c1", "content": "Exit code: 0\nhi"}]
    tools = [{"type": "function", "function": {"name": "bash", "description": "d", "parameters": {"type": "object"}}}]
    built, session = client(ok(reply_json("done")))
    built.chat(messages, tools)
    payload = session.calls[0]["json"]
    assert payload["messages"] == messages and payload["tools"] == tools and payload["tool_choice"] == "auto"
    assert payload["model"] == "deepseek-chat" and payload["temperature"] == 0.1 and payload["max_tokens"] == 4096
    json.dumps(payload)  # serializable exactly as it is sent


def test_request_has_no_tools_key_when_there_are_no_tools():
    built, session = client(ok(reply_json("done")))
    built.chat([{"role": "user", "content": "x"}], [])
    assert "tools" not in session.calls[0]["json"] and "tool_choice" not in session.calls[0]["json"]


def test_the_request_timeout_is_passed_to_the_http_layer():
    built, session = client(ok(reply_json("x")), timeout=7.5)
    built.chat([], [])
    assert session.calls[0]["timeout"] == 7.5


# --- response parsing -----------------------------------------------------------------------------------------------

def test_a_deepseek_text_response_is_parsed_with_usage():
    built, _ = client(ok(reply_json("  Final answer.  ")))
    response = built.chat([], [])
    assert response.content == "Final answer." and response.tool_calls == []
    assert (response.usage.prompt_tokens, response.usage.completion_tokens, response.usage.total_tokens,
            response.usage.cached_tokens, response.usage.source) == (120, 30, 150, 64, "api")


def test_a_tool_call_response_keeps_ids_names_and_arguments_and_ignores_reasoning_content():
    payload = reply_json("", [call("call_0_abc", "bash", "{\"command\": \"echo hi\"}")], reasoning="thinking...", finish="tool_calls")
    response = _parse_response(payload)
    assert response.content == "" and response.tool_calls[0]["id"] == "call_0_abc"
    assert response.tool_calls[0]["function"] == {"name": "bash", "arguments": "{\"command\": \"echo hi\"}"}
    assert "thinking" not in json.dumps(response.content)


def test_cached_tokens_fall_back_to_the_deepseek_native_field():
    payload = reply_json("x")
    del payload["usage"]["prompt_tokens_details"]
    assert _parse_response(payload).usage.cached_tokens == 64


def test_usage_without_any_cache_field_reports_none_not_zero():
    payload = reply_json("x")
    for field in ("prompt_tokens_details", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
        del payload["usage"][field]
    assert _parse_response(payload).usage.cached_tokens is None


@pytest.mark.parametrize("bad", [None, [], "tokens", {}, {"prompt_tokens": "12", "completion_tokens": 3},
                                 {"prompt_tokens": -1, "completion_tokens": 3}, {"prompt_tokens": True, "completion_tokens": 3}])
def test_missing_or_invalid_usage_yields_none_so_callers_estimate_locally(bad):
    payload = reply_json("x")
    payload["usage"] = bad
    assert _parse_response(payload).usage is None


def test_empty_assistant_message_is_accepted_as_an_empty_final_answer(tmp_path):
    built, _ = client(ok(reply_json("")))
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "finished" and result.final_message == ""


# --- the agent loop on top of API-shaped responses ----------------------------------------------------------------

def test_tool_call_then_final_answer_continues_the_loop_with_matching_ids_and_real_usage(tmp_path):
    first = reply_json("", [call("call_0_x", "bash", "{\"command\": \"echo hello-from-tool\"}")], reasoning="r", finish="tool_calls",
                       prompt=100, completion=20, cached=0)
    second = reply_json("All done.", prompt=160, completion=10, cached=128)
    built, session = client(ok(first), ok(second))
    result = agent_for(built, tmp_path).run("do it")
    assert result.status == "finished" and result.final_message == "All done."
    follow_up = session.calls[1]["json"]["messages"]
    assert [m["role"] for m in follow_up] == ["system", "user", "assistant", "tool"]
    assert follow_up[2]["tool_calls"][0]["id"] == follow_up[3]["tool_call_id"] == "call_0_x"
    assert "index" not in follow_up[2]["tool_calls"][0] and "reasoning_content" not in follow_up[2]
    assert "hello-from-tool" in follow_up[3]["content"]
    summary = result.metrics.summary()
    assert (summary["input_tokens"], summary["output_tokens"], summary["total_tokens"]) == (260, 30, 290)
    assert summary["api_total_tokens"] == 290 and summary["cached_tokens"] == 128 and summary["token_sources"] == ["api"]
    assert summary["requests"] == 2 and summary["tool_calls"] == 1


def test_parallel_tool_calls_from_the_api_produce_ordered_results_with_their_ids(tmp_path):
    first = reply_json("", [call("a", "bash", "{\"command\": \"echo one\"}", 0), call("b", "bash", "{\"command\": \"echo two\"}", 1)],
                       finish="tool_calls")
    built, session = client(ok(first), ok(reply_json("ok")))
    agent_for(built, tmp_path).run("task")
    follow_up = session.calls[1]["json"]["messages"]
    assert [m["role"] for m in follow_up] == ["system", "user", "assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in follow_up[3:]] == ["a", "b"]
    assert "one" in follow_up[3]["content"] and "two" in follow_up[4]["content"]


def test_invalid_json_arguments_from_the_model_do_not_stop_the_run(tmp_path):
    first = reply_json("", [call("a", "bash", "{\"command\": \"echo x")], finish="length")  # truncated arguments
    built, session = client(ok(first), ok(reply_json("recovered")))
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "finished" and "not a valid JSON" in session.calls[1]["json"]["messages"][-1]["content"]


def test_load_skill_roundtrip_through_the_api_shaped_loop(tmp_path):
    first = reply_json("", [call("s1", "load_skill", "{\"name\": \"alpha-tool\"}")], finish="tool_calls")
    built, session = client(ok(first), ok(reply_json("done")))
    result = agent_for(built, tmp_path).run("task")
    assert "### Skill: alpha-tool" in session.calls[1]["json"]["messages"][-1]["content"]
    assert result.metrics.skills_loaded == ["alpha-tool"]


def test_usage_totals_are_summed_per_request_across_a_longer_run(tmp_path):
    responses = [ok(reply_json("", [call(f"c{i}", "bash", "{\"command\": \"echo x\"}")], prompt=100 + i, completion=10, cached=64,
                               finish="tool_calls")) for i in range(3)] + [ok(reply_json("end", prompt=200, completion=5, cached=128))]
    built, _ = client(*responses)
    summary = agent_for(built, tmp_path).run("task").metrics.summary()
    assert summary["input_tokens"] == 100 + 101 + 102 + 200 and summary["output_tokens"] == 35
    assert summary["total_tokens"] == summary["api_total_tokens"] == 538 and summary["cached_tokens"] == 64 * 3 + 128


# --- HTTP errors ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", [400, 402, 404, 422])
def test_non_retryable_client_errors_fail_fast_with_the_status_and_without_the_key(status):
    built, session = client(FakeResponse(status, text="{\"error\": {\"message\": \"nope\"}}"))
    with pytest.raises(LLMError) as failure:
        built.chat([], [])
    assert f"HTTP {status}" in str(failure.value) and KEY not in str(failure.value) and len(session.calls) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_authorization_errors_are_not_retried_and_map_to_auth_error_in_the_agent(status, tmp_path):
    built, session = client(FakeResponse(status, text="invalid key"))
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "auth_error" and len(session.calls) == 1 and KEY not in result.detail


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_rate_limits_and_server_errors_are_retried_then_reported(status, tmp_path):
    built, session = client(*[FakeResponse(status, text="busy")] * 4)
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "llm_error" and len(session.calls) == 4 and "4 attempts" in result.detail


def test_a_transient_error_followed_by_success_is_invisible_to_the_agent(tmp_path):
    built, session = client(FakeResponse(503, text="busy"), ok(reply_json("fine")))
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "finished" and result.final_message == "fine" and len(session.calls) == 2


def test_deepseek_style_context_length_error_is_recognised():
    body = "{\"error\": {\"message\": \"This model's maximum context length is 65536 tokens. However, you requested 70000 tokens\"}}"
    built, session = client(FakeResponse(400, text=body))
    with pytest.raises(LLMContextOverflow):
        built.chat([], [])
    assert len(session.calls) == 1


# --- invalid responses and timeouts ---------------------------------------------------------------------------------

@pytest.mark.parametrize("payload", [{}, {"choices": []}, {"choices": [{}]}, {"choices": [{"message": None}]},
                                      {"choices": [{"message": {"content": ["not", "text"]}}]},
                                      {"choices": [{"message": {"content": "", "tool_calls": [{"id": "x", "function": {}}]}}]},
                                      {"choices": [{"message": {"content": "", "tool_calls": [{"function": {"name": "bash", "arguments": "{}"}}]}}]},
                                      {"choices": [{"message": {"content": "", "tool_calls": [{"id": "x", "function": {"name": "bash", "arguments": {"a": 1}}}]}}]},
                                      ["unexpected", "list"]])
def test_structurally_invalid_responses_are_retried_and_then_reported(payload):
    built, session = client(*[ok(payload)] * 4)
    with pytest.raises(LLMTransientError, match="malformed"):
        built.chat([], [])
    assert len(session.calls) == 4


def test_non_json_and_html_bodies_are_malformed_responses():
    built, _ = client(*[FakeResponse(200, None, text="<html>gateway</html>")] * 4)
    with pytest.raises(LLMTransientError, match="malformed"):
        built.chat([], [])


def test_a_malformed_response_followed_by_a_valid_one_recovers():
    built, session = client(ok({"choices": []}), ok(reply_json("fine")))
    assert built.chat([], []).content == "fine" and len(session.calls) == 2


def test_timeouts_and_connection_errors_are_retried_with_backoff_then_reported(tmp_path):
    sleeps = []
    session = FakeSession(requests.Timeout("read timed out"), requests.ConnectionError("reset"), requests.Timeout("again"),
                          requests.Timeout("last"))
    built = OpenAIClient("https://api.deepseek.com", KEY, "m", session=session, backoff_s=1.0, sleep=sleeps.append)
    result = agent_for(built, tmp_path).run("task")
    assert result.status == "llm_error" and len(session.calls) == 4 and sleeps == [1.0, 2.0, 4.0]


def test_a_timeout_followed_by_success_recovers():
    built, _ = client(requests.Timeout("slow"), ok(reply_json("fine")))
    assert built.chat([], []).content == "fine"


# --- secrets and network hygiene --------------------------------------------------------------------------------------

def test_the_api_key_never_reaches_logs_errors_results_or_repr(tmp_path, caplog):
    built, _ = client(*[FakeResponse(500, text="boom")] * 4)
    with caplog.at_level(logging.DEBUG):
        result = agent_for(built, tmp_path).run("task")
    haystack = " ".join([caplog.text, result.detail, result.status, repr(built), str(built), json.dumps(result.metrics.summary())])
    assert KEY not in haystack and "sk-test-dummy" not in haystack


def test_a_missing_key_stops_the_real_benchmark_before_any_request(monkeypatch, tmp_path, capsys):
    import run_bench
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setattr(run_bench, "RESULTS_DIR", tmp_path)
    assert run_bench.main(["--real"]) == 2
    assert "LLM_API_KEY" in capsys.readouterr().out and list(tmp_path.iterdir()) == []


def test_the_test_suite_blocks_non_loopback_connections():
    with pytest.raises(RuntimeError, match="must not use the network"):
        socket.create_connection(("api.deepseek.com", 443), timeout=1)
