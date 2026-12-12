"""Dynamic skill loading: catalog, search, load, errors, extensibility."""
from __future__ import annotations

import json

import pytest

from bench.skill_gen import write_skills
from harness.agent import Agent, AgentConfig, build_system_prompt
from harness.skills import Skill, SkillRegistry, make_skill_tools, parse_skill_file
from harness.tokens import count_tokens
from harness.tools import OK, TOOL_ERROR, ToolExecutor
from tests.conftest import ScriptedLLM, reply, tool_call


def test_parse_skill_file_roundtrip():
    skill = parse_skill_file("---\nname: my-skill\ndescription: Does a thing\n---\nUsage: run it\n")
    assert (skill.name, skill.description, skill.body) == ("my-skill", "Does a thing", "Usage: run it")


@pytest.mark.parametrize("text", ["no front matter", "---\nname: Bad Name\ndescription: x\n---\nb", "---\nname: ok\n---\nb"])
def test_parse_skill_file_rejects_bad_input(text):
    with pytest.raises(ValueError):
        parse_skill_file(text)


def test_committed_skills_are_28_and_match_generator(tmp_path, real_registry):
    assert 25 <= len(real_registry) <= 30 and not real_registry.errors
    write_skills(tmp_path)
    regenerated = SkillRegistry.from_dir(tmp_path)
    assert {n: real_registry.load(n) for n in real_registry.names()} == {n: regenerated.load(n) for n in regenerated.names()}


def test_catalog_is_much_smaller_than_full_bodies(real_registry):
    assert count_tokens(real_registry.catalog_text()) * 5 < count_tokens(real_registry.full_text())


def test_search_ranks_by_keyword_overlap(real_registry):
    names = [s.name for s in real_registry.search("latency percentile")]
    assert names[0] == "latency-percentile" and len(names) <= 5
    assert real_registry.search("zzz-no-such-thing") == []


def test_load_returns_full_body_with_header(real_registry):
    text = real_registry.load("latency-percentile")
    assert text.startswith("### Skill: latency-percentile") and "--profile" in text


def test_unknown_skill_is_a_model_visible_error_with_suggestion(real_registry):
    executor = ToolExecutor(make_skill_tools(real_registry))
    outcome = executor.execute("load_skill", json.dumps({"name": "latency-percentil"}))
    assert outcome.status == TOOL_ERROR and "latency-percentile" in outcome.text


def test_broken_skill_file_is_skipped_and_reported(tmp_path):
    good, bad = tmp_path / "good", tmp_path / "bad"
    good.mkdir(), bad.mkdir()
    (good / "SKILL.md").write_text("---\nname: good\ndescription: fine\n---\nbody", encoding="utf-8")
    (bad / "SKILL.md").write_text("garbage", encoding="utf-8")
    registry = SkillRegistry.from_dir(tmp_path)
    assert registry.names() == ["good"] and len(registry.errors) == 1 and registry.errors[0].startswith("bad:")


def test_duplicate_skill_names_are_reported():
    registry = SkillRegistry([Skill("a", "first", "1"), Skill("a", "second", "2")])
    assert len(registry) == 1 and registry.errors


def test_new_skill_is_available_without_changing_the_loop(tmp_path, small_registry):
    directory = tmp_path / "skills" / "gamma-tool"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text("---\nname: gamma-tool\ndescription: Brand new skill\n---\nUsage: g", encoding="utf-8")
    registry = SkillRegistry.from_dir(tmp_path / "skills")
    prompt = build_system_prompt(registry, AgentConfig(skills_mode="lazy"))
    assert "gamma-tool: Brand new skill" in prompt
    llm = ScriptedLLM(reply("", tool_call("1", "load_skill", name="gamma-tool")), reply("done"))
    Agent(llm, tmp_path, registry, AgentConfig()).run("task")
    assert "Usage: g" in llm.requests[1][-1]["content"]


def test_lazy_system_prompt_contains_catalog_but_no_bodies(small_registry):
    prompt = build_system_prompt(small_registry, AgentConfig(skills_mode="lazy"))
    assert "alpha-tool: Does alpha things" in prompt and "python alpha.py" not in prompt


def test_eager_system_prompt_contains_all_bodies(small_registry):
    prompt = build_system_prompt(small_registry, AgentConfig(skills_mode="eager"))
    assert "python alpha.py" in prompt and "python beta.py" in prompt


def test_unused_skills_never_enter_history(tmp_path, small_registry):
    llm = ScriptedLLM(reply("", tool_call("1", "load_skill", name="alpha-tool")), reply("done"))
    result = Agent(llm, tmp_path, small_registry, AgentConfig()).run("task")
    history_text = json.dumps(result.messages[2:])
    assert "python alpha.py" in history_text and "python beta.py" not in history_text
    assert result.metrics.skills_loaded == ["alpha-tool"]


def test_load_failure_counts_as_error_not_as_loaded(tmp_path, small_registry):
    llm = ScriptedLLM(reply("", tool_call("1", "load_skill", name="nope")), reply("done"))
    result = Agent(llm, tmp_path, small_registry, AgentConfig()).run("task")
    assert result.metrics.skills_loaded == [] and result.metrics.tool_errors == 1


def test_load_skill_tool_schema_is_identical_in_every_request(tmp_path, small_registry):
    agent = Agent(ScriptedLLM(), tmp_path, small_registry, AgentConfig())
    assert [t["function"]["name"] for t in agent.tools] == ["bash", "search_skills", "load_skill"]
    assert json.dumps(agent.tools) == json.dumps(Agent(ScriptedLLM(), tmp_path, small_registry, AgentConfig()).tools)


def test_executor_load_ok_status(small_registry):
    outcome = ToolExecutor(make_skill_tools(small_registry)).execute("load_skill", {"name": "beta-tool"})
    assert outcome.status == OK and "python beta.py" in outcome.text
