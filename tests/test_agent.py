"""Agent loop behavior: tool calls, error routing, limits, overflow recovery."""
from __future__ import annotations

from harness.agent import Agent, AgentConfig
from harness.compaction import CompactionConfig, validate_history
from harness.llm import LLMAuthError, LLMContextOverflow, LLMTransientError
from harness.skills import Skill, SkillRegistry
from tests.conftest import ScriptedLLM, reply, tool_call

ECHO = 'python -c "print(\'hello\')"'


def make_agent(tmp_path, llm, **config):
    registry = SkillRegistry([Skill("alpha-tool", "alpha", "Usage: alpha")])
    return Agent(llm, tmp_path, registry, AgentConfig(**config))


def test_single_tool_call_roundtrip(tmp_path):
    llm = ScriptedLLM(reply("running", tool_call("c1", "bash", command=ECHO)), reply("all done"))
    result = make_agent(tmp_path, llm).run("task")
    assert result.status == "finished" and result.final_message == "all done"
    tool_message = llm.requests[1][-1]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "c1" and "hello" in tool_message["content"]
    assert validate_history(result.messages) == []
    assert result.metrics.tool_calls == 1


def test_multiple_tool_calls_in_one_message_keep_ids_and_order(tmp_path):
    llm = ScriptedLLM(reply("two", tool_call("a", "bash", command=ECHO), tool_call("b", "bash", command=ECHO)), reply("ok"))
    result = make_agent(tmp_path, llm).run("task")
    roles = [m["role"] for m in llm.requests[1]]
    assert roles == ["system", "user", "assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in llm.requests[1][3:]] == ["a", "b"]
    assert validate_history(result.messages) == [] and result.metrics.tool_calls == 2


def test_assistant_message_has_content_none_when_empty_and_canonical_tool_calls(tmp_path):
    raw = tool_call("a", "bash", command=ECHO)
    raw["index"] = 0  # extra provider field must not leak into the history
    llm = ScriptedLLM(reply("", raw), reply("ok"))
    make_agent(tmp_path, llm).run("task")
    assistant = llm.requests[1][2]
    assert assistant["content"] is None and "index" not in assistant["tool_calls"][0]


def test_unknown_tool_and_invalid_arguments_do_not_stop_the_run(tmp_path):
    llm = ScriptedLLM(reply("", tool_call("a", "nope", x=1)), reply("", tool_call("b", "bash", wrong=1)), reply("ok"))
    result = make_agent(tmp_path, llm).run("task")
    assert result.status == "finished"
    assert result.metrics.harness_errors == 1 and result.metrics.tool_errors == 1


def test_command_failure_is_visible_to_the_model_for_self_correction(tmp_path):
    failing = 'python -c "import sys; sys.stderr.write(\'bad row at line 3\'); sys.exit(2)"'
    llm = ScriptedLLM(reply("", tool_call("a", "bash", command=failing)), reply("fixed"))
    make_agent(tmp_path, llm).run("task")
    assert "bad row at line 3" in llm.requests[1][-1]["content"]


def test_repeated_harness_errors_abort_instead_of_looping(tmp_path):
    llm = ScriptedLLM(*[reply("", tool_call(f"c{i}", "nope")) for i in range(20)])
    result = make_agent(tmp_path, llm, max_harness_errors=3, max_turns=50).run("task")
    assert result.status == "harness_errors" and len(llm.requests) == 3


def test_a_successful_call_resets_the_harness_error_streak(tmp_path):
    script = [reply("", tool_call("a", "nope")), reply("", tool_call("b", "nope")), reply("", tool_call("c", "bash", command=ECHO)),
              reply("", tool_call("d", "nope")), reply("", tool_call("e", "nope")), reply("done")]
    assert make_agent(tmp_path, ScriptedLLM(*script), max_harness_errors=3).run("task").status == "finished"


def test_max_turns_is_enforced(tmp_path):
    llm = ScriptedLLM(*[reply("", tool_call(f"c{i}", "bash", command=ECHO)) for i in range(10)])
    result = make_agent(tmp_path, llm, max_turns=4).run("task")
    assert result.status == "max_turns" and len(llm.requests) == 4 and result.metrics.tool_calls == 4


def test_auth_error_aborts_without_retrying(tmp_path):
    llm = ScriptedLLM(LLMAuthError("authorization failed (HTTP 401)"), reply("never"))
    result = make_agent(tmp_path, llm).run("task")
    assert result.status == "auth_error" and len(llm.requests) == 1


def test_persistent_network_failure_aborts_cleanly(tmp_path):
    result = make_agent(tmp_path, ScriptedLLM(LLMTransientError("down after 4 attempts"))).run("task")
    assert result.status == "llm_error" and "down" in result.detail


def test_tool_exception_is_contained_and_reported_briefly(tmp_path, monkeypatch):
    agent = make_agent(tmp_path, ScriptedLLM(reply("", tool_call("a", "bash", command=ECHO)), reply("ok")))
    monkeypatch.setattr("harness.tools.run_command", lambda *a, **k: 1 / 0)
    result = agent.run("task")
    tool_text = next(m["content"] for m in result.messages if m["role"] == "tool")
    assert result.status == "finished" and "internal failure" in tool_text and "ZeroDivision" not in tool_text


def test_context_overflow_triggers_forced_compaction_and_a_retry(tmp_path):
    script = [reply(f"s{i}", tool_call(f"c{i}", "bash", command=ECHO)) for i in range(6)]
    llm = ScriptedLLM(*script, LLMContextOverflow("too big"), reply("recovered"))
    compaction = CompactionConfig(context_limit=10_000_000, keep_recent_turns=4)
    result = make_agent(tmp_path, llm, compaction=compaction).run("task")
    assert result.status == "finished" and len(result.metrics.compactions) == 1
    assert validate_history(result.messages) == []


def test_context_overflow_without_compaction_aborts(tmp_path):
    result = make_agent(tmp_path, ScriptedLLM(LLMContextOverflow("too big"))).run("task")
    assert result.status == "context_overflow"


def test_overflow_that_compaction_cannot_fix_aborts_instead_of_looping(tmp_path):
    compaction = CompactionConfig(context_limit=10_000_000)
    llm = ScriptedLLM(LLMContextOverflow("too big"), LLMContextOverflow("still too big"))
    result = make_agent(tmp_path, llm, compaction=compaction).run("task")
    assert result.status == "context_overflow" and len(llm.requests) == 1  # short history: nothing to compact


def test_run_can_continue_from_existing_history(tmp_path):
    first = make_agent(tmp_path, ScriptedLLM(reply("", tool_call("a", "bash", command=ECHO)), reply("one"))).run("task")
    llm = ScriptedLLM(reply("two"))
    result = make_agent(tmp_path, llm).run(messages=first.messages)
    assert result.final_message == "two" and llm.requests[0][:len(first.messages)] == first.messages


def test_system_prompt_is_identical_across_requests_and_runs(tmp_path):
    llm = ScriptedLLM(reply("", tool_call("a", "bash", command=ECHO)), reply("ok"))
    make_agent(tmp_path, llm).run("task")
    assert llm.requests[0][0] == llm.requests[1][0]
    assert "Available skills" in llm.requests[0][0]["content"] and "alpha-tool" in llm.requests[0][0]["content"]
    assert make_agent(tmp_path, ScriptedLLM()).system_prompt == llm.requests[0][0]["content"]
