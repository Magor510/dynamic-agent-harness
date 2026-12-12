"""Bash tool behavior that depends on the platform shell, and the repeated-failure guard of the agent."""
from __future__ import annotations

import os

import pytest

from harness.agent import Agent, AgentConfig
from harness.skills import Skill, SkillRegistry
from harness.tools import OK, ToolExecutor, find_windows_bash, make_bash_tool
from tests.conftest import ScriptedLLM, reply, tool_call

ECHO = 'python -c "print(\'hello\')"'
FAILING = 'python -c "import sys; sys.exit(3)"'


@pytest.mark.skipif(os.name == "nt" and find_windows_bash() is None, reason="no bash available")
def test_bash_tool_really_runs_bash_syntax(tmp_path):
    outcome = ToolExecutor([make_bash_tool(tmp_path, 30)]).execute("bash", {"command": "echo $((1+2)) && echo ${HOME:+set}"})
    assert outcome.status == OK and outcome.text.splitlines()[1] == "3"


def make_agent(tmp_path, llm, **config):
    return Agent(llm, tmp_path, SkillRegistry([Skill("alpha-tool", "alpha", "Usage: alpha")]), AgentConfig(**config))


def test_identical_failing_call_is_not_executed_again_after_the_repeat_limit(tmp_path):
    script = [reply("", tool_call(f"c{i}", "bash", command=FAILING)) for i in range(5)] + [reply("gave up")]
    result = make_agent(tmp_path, ScriptedLLM(*script), repeat_limit=3, max_harness_errors=10).run("task")
    tool_texts = [m["content"] for m in result.messages if m["role"] == "tool"]
    assert sum("Exit code: 3" in t for t in tool_texts) == 3
    assert sum("was not executed again" in t for t in tool_texts) == 2 and result.status == "finished"


def test_changing_the_command_or_succeeding_resets_the_repeat_streak(tmp_path):
    script = [reply("", tool_call("a", "bash", command=FAILING)), reply("", tool_call("b", "bash", command=FAILING)),
              reply("", tool_call("c", "bash", command=FAILING.replace("3", "4"))),
              reply("", tool_call("d", "bash", command=FAILING)), reply("", tool_call("e", "bash", command=ECHO)),
              reply("", tool_call("f", "bash", command=FAILING)), reply("done")]
    result = make_agent(tmp_path, ScriptedLLM(*script), repeat_limit=3).run("task")
    assert not any("was not executed again" in str(m["content"]) for m in result.messages if m["role"] == "tool")
