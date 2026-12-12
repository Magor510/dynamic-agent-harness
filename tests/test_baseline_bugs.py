"""Reproduction of the suspected defects in the ORIGINAL agent (baseline/agent_original.py).

Each test documents observed behavior of the unmodified code. A fix is only made in the new harness when the
corresponding test here confirmed the problem.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

import pytest

from harness.agent import Agent, AgentConfig
from harness.skills import render_lazy_section
from tests.conftest import ROOT, ScriptedLLM, reply, tool_call


@pytest.fixture
def original():
    spec = importlib.util.spec_from_file_location("agent_original_under_test", ROOT / "baseline" / "agent_original.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_original(module, monkeypatch, responses, capsys):
    """Drive the original loop with canned LLM responses; returns the message lists seen by each call."""
    seen = []
    queue = list(responses)

    def fake_llm(messages):
        seen.append(json.loads(json.dumps(messages)))
        return queue.pop(0)

    monkeypatch.setattr(module, "call_llm", fake_llm)
    monkeypatch.setattr(module, "call_tool", lambda name, arguments: "ok")
    module.agent_loop("task")
    capsys.readouterr()
    return seen


def test_original_splits_parallel_tool_calls_and_duplicates_content(original, monkeypatch, capsys):
    """CONFIRMED: one assistant turn with 2 tool calls becomes 2 assistant messages with duplicated content."""
    two_calls = ("Doing two things", [tool_call("a", "bash", command="x"), tool_call("b", "bash", command="y")])
    seen = _run_original(original, monkeypatch, [two_calls, ("done", [])], capsys)
    assistants = [m for m in seen[1] if m["role"] == "assistant"]
    assert len(assistants) == 2
    assert [m["content"] for m in assistants] == ["Doing two things", "Doing two things"]
    assert [len(m["tool_calls"]) for m in assistants] == [1, 1]


def test_original_pairing_is_still_valid_so_it_is_not_an_api_error(original, monkeypatch, capsys):
    """The split keeps each tool_call directly followed by its result: wasteful, but not an invalid history."""
    from harness.compaction import validate_history
    two_calls = ("x", [tool_call("a", "bash", command="x"), tool_call("b", "bash", command="y")])
    seen = _run_original(original, monkeypatch, [two_calls, ("done", [])], capsys)
    assert validate_history(seen[1]) == []


def test_new_agent_keeps_one_assistant_message_for_parallel_calls(tmp_path, small_registry):
    llm = ScriptedLLM(reply("Doing two things", tool_call("a", "bash", command="python -c \"print(1)\""),
                            tool_call("b", "bash", command="python -c \"print(2)\"")), reply("done"))
    Agent(llm, tmp_path, small_registry, AgentConfig(skills_mode="lazy")).run("task")
    assistants = [m for m in llm.requests[1] if m["role"] == "assistant"]
    assert len(assistants) == 1 and [c["id"] for c in assistants[0]["tool_calls"]] == ["a", "b"]


def test_original_crashes_on_malformed_tool_arguments(original, monkeypatch, capsys):
    """CONFIRMED: json.loads on model-produced arguments is unguarded."""
    bad = ("", [tool_call("a", "bash", raw_arguments="{not json")])
    with pytest.raises(json.JSONDecodeError):
        _run_original(original, monkeypatch, [bad], capsys)


def test_new_agent_survives_malformed_tool_arguments(tmp_path, small_registry):
    llm = ScriptedLLM(reply("", tool_call("a", "bash", raw_arguments="{not json")), reply("recovered"))
    result = Agent(llm, tmp_path, small_registry, AgentConfig()).run("task")
    assert result.status == "finished"
    assert "not a valid JSON" in llm.requests[1][-1]["content"]


def test_original_http_request_has_no_timeout(original, monkeypatch):
    """CONFIRMED: requests.post is called without a timeout, so a stalled server blocks the agent forever."""
    captured = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "hi"}}]}

    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(original.requests, "post", fake_post)
    original.call_llm([{"role": "user", "content": "x"}])
    assert "timeout" not in captured


def test_original_returns_unbounded_command_output(original, tmp_path, monkeypatch):
    """CONFIRMED: a command with huge output goes to the model untruncated."""
    monkeypatch.chdir(tmp_path)
    result = original.run_bash('python -c "print(\'x\' * 300000)"')
    assert len(result) > 300000


@pytest.mark.skipif(os.name != "nt", reason="Windows-specific")
def test_original_bash_tool_runs_cmd_exe_on_windows(original, tmp_path, monkeypatch):
    """CONFIRMED on Windows: the tool named `bash` executes commands in cmd.exe (POSIX syntax is not expanded)."""
    monkeypatch.chdir(tmp_path)
    assert "$0" in original.run_bash("echo $0")


def test_original_has_no_context_management(original):
    """The original keeps every message forever (no compaction hook exists)."""
    assert not hasattr(original, "compact") and "compact" not in Path(original.__file__).read_text(encoding="utf-8")


def test_lazy_prompt_is_much_smaller_than_every_skill_body(real_registry):
    assert len(render_lazy_section(real_registry)) < len(real_registry.full_text()) / 5
