"""Context compaction: trigger, preservation rules, guards, and the tool_call/tool invariant."""
from __future__ import annotations

import json

import pytest

from harness.agent import Agent, AgentConfig
from harness.compaction import (SUMMARY_MARKER, CompactionConfig, Compactor, extract_facts, is_summary,
                                split_history, validate_history)
from harness.skills import Skill, SkillRegistry
from tests.conftest import ScriptedLLM, exchange, history, reply, tool_call


def make_compactor(**overrides) -> Compactor:
    return Compactor(CompactionConfig(context_limit=1000, keep_recent_turns=2, **overrides))


# --- trigger and guards -----------------------------------------------------------------------

def test_triggers_at_configured_threshold():
    compactor = make_compactor(threshold=0.7)
    assert not compactor.should_compact(699) and compactor.should_compact(700)


def test_does_not_compact_again_until_enough_new_content():
    compactor = make_compactor(threshold=0.7, min_growth_ratio=0.1)
    compactor.mark_done(tokens_after=720)  # still above the threshold after compaction
    assert not compactor.should_compact(800) and compactor.should_compact(820)


def test_compaction_count_is_capped():
    compactor = make_compactor(max_compactions=1)
    messages = history(6)
    assert compactor.compact(messages) is not None
    compactor.mark_done(100)
    assert compactor.compact(messages) is None and not compactor.should_compact(10_000)


def test_nothing_to_compact_when_history_is_short():
    assert make_compactor().compact(history(2)) is None


def test_recompacting_a_summary_only_middle_is_a_noop():
    compactor = make_compactor()
    once = compactor.compact(history(6))
    assert once is not None and compactor.compact(once) is None


# --- preservation -------------------------------------------------------------------------------

def test_head_is_preserved_verbatim():
    messages = history(6, system="SYSTEM + CATALOG", task="ORIGINAL TASK")
    compacted = make_compactor().compact(messages)
    assert compacted[0] == messages[0] and compacted[1] == messages[1]


def test_recent_tail_is_preserved_verbatim_and_middle_is_removed():
    messages = history(6)
    compacted = make_compactor().compact(messages)
    assert compacted[-4:] == messages[-4:]
    assert len(compacted) == 2 + 1 + 4 < len(messages)
    assert "python step0.py" not in json.dumps(compacted[3:])  # old raw history is gone


def test_facts_steps_and_failures_survive_in_the_summary():
    messages = history(0)
    messages += exchange(0, "python tools/show.py repo/manifest.json", "Exit code: 0\nrelease=R-1234\nservice=a path=s/a")
    messages += exchange(1, "python run.py", "Exit code: 2\n\nSTDERR:\nerror: bad row at line 17")
    messages += exchange(2, "python x.py", "Exit code: 0\nok")
    messages += exchange(3, "python y.py", "Exit code: 0\nok")
    messages += exchange(4, "python z.py", "Exit code: 0\nok", content="Now I will publish")
    summary = make_compactor().compact(messages)[2]["content"]
    assert is_summary({"role": "user", "content": summary})
    assert "release=R-1234" in summary and "service=a path=s/a" in summary
    assert "bash: python tools/show.py repo/manifest.json -> exit 0" in summary
    assert "python run.py -> exit 2 | error: bad row at line 17" in summary


def test_second_compaction_merges_the_previous_summary():
    compactor = make_compactor()
    first = compactor.compact(history(6))
    compactor.mark_done(0)
    more = first + [m for i in range(6, 10) for m in exchange(i, f"python step{i}.py", f"Exit code: 0\nresult_{i}=value{i}")]
    second = compactor.compact(more)
    summary = second[2]["content"]
    assert summary.count(SUMMARY_MARKER) == 1 and "compaction #2" in summary
    assert "result_0=value0" in summary and "result_7=value7" in summary
    assert validate_history(second) == []


def test_skill_bodies_are_dropped_and_listed_for_reload():
    messages = history(0)
    messages += exchange(0, "x", "Exit code: 0\nok")
    messages[-2]["tool_calls"] = [tool_call("skill_1", "load_skill", name="alpha-tool")]
    messages[-1] = {"role": "tool", "tool_call_id": "skill_1", "content": "### Skill: alpha-tool\nUsage: python alpha.py --x=SECRET"}
    for i in range(1, 5):
        messages += exchange(i, f"python s{i}.py", "Exit code: 0\nok")
    summary = make_compactor().compact(messages)[2]["content"]
    assert "## Skills loaded earlier\n- alpha-tool" in summary and "python alpha.py" not in summary
    assert "load_skill" in summary


def test_skill_still_in_the_tail_is_not_listed_as_dropped():
    messages = history(4)
    messages += exchange(4, "x", "ok")
    messages[-2]["tool_calls"] = [tool_call("s", "load_skill", name="alpha-tool")]
    messages[-1] = {"role": "tool", "tool_call_id": "s", "content": "### Skill: alpha-tool\nbody"}
    messages += exchange(5, "y", "Exit code: 0\nok")
    compacted = make_compactor().compact(messages)
    assert "## Skills loaded earlier" not in compacted[2]["content"]
    assert any(m.get("content") == "### Skill: alpha-tool\nbody" for m in compacted)


def test_extract_facts_keeps_key_value_lines_only():
    text = "Exit code: 0\nrelease=R-1\nplain prose line\nname=a owner=OWN-1 metrics=m.csv"
    assert extract_facts(text, 10, 200) == ["release=R-1", "name=a owner=OWN-1 metrics=m.csv"]


def test_aggressive_strategy_drops_facts_but_keeps_step_names():
    messages = history(6)
    summary = Compactor(CompactionConfig(1000, keep_recent_turns=2, strategy="aggressive")).compact(messages)[2]["content"]
    assert "## Facts" not in summary and "python step0.py -> exit 0" in summary and "value0" not in summary


# --- tool_call / tool integrity ----------------------------------------------------------------

def parallel_history(turns: int) -> list[dict]:
    messages = history(0)
    for i in range(turns):
        a, b = f"a{i}", f"b{i}"
        messages.append({"role": "assistant", "content": "two calls", "tool_calls": [
            tool_call(a, "bash", command="one"), tool_call(b, "bash", command="two")]})
        messages += [{"role": "tool", "tool_call_id": a, "content": f"Exit code: 0\nx={i}"},
                     {"role": "tool", "tool_call_id": b, "content": f"Exit code: 0\ny={i}"}]
    return messages


@pytest.mark.parametrize("keep", [1, 2, 3, 5])
def test_invariant_holds_for_every_cut_with_parallel_calls(keep):
    messages = parallel_history(8)
    assert validate_history(messages) == []
    compacted = Compactor(CompactionConfig(1000, keep_recent_turns=keep)).compact(messages)
    assert compacted is not None and validate_history(compacted) == []


def test_tail_keeps_tool_call_ids_and_never_starts_with_a_tool_result():
    messages = parallel_history(6)
    compacted = make_compactor().compact(messages)
    tail = compacted[3:]
    assert tail[0]["role"] == "assistant"
    assert [c["id"] for c in tail[0]["tool_calls"]] == ["a4", "b4"]
    assert [m["tool_call_id"] for m in tail[1:3]] == ["a4", "b4"]


def test_split_never_separates_a_call_from_its_results():
    messages = parallel_history(6)
    for keep in range(1, 6):
        head, middle, tail = split_history(messages, keep)
        assert validate_history(head + middle) == [] and validate_history(head + tail) == []


def test_validate_history_detects_broken_histories():
    base = history(2)
    orphan = base + [{"role": "tool", "tool_call_id": "ghost", "content": "x"}]
    assert any("orphan" in p for p in validate_history(orphan))
    missing = base[:-1]
    assert any("without results" in p for p in validate_history(missing))
    duplicate = base + exchange(0, "again", "x")
    assert any("duplicate" in p for p in validate_history(duplicate))
    assert any("system" in p for p in validate_history(base[1:]))


# --- integration with the agent ----------------------------------------------------------------

def long_script(turns: int):
    return [reply(f"step {i}", tool_call(f"c{i}", "bash", command=f"python -c \"print('result_{i}=value{i}')\"")) for i in range(turns)] + [reply("done")]


def make_agent(tmp_path, llm, limit, threshold=0.7):
    registry = SkillRegistry([Skill("alpha-tool", "alpha", "body")])
    config = AgentConfig(skills_mode="lazy", compaction=CompactionConfig(limit, threshold=threshold, keep_recent_turns=3))
    return Agent(llm, tmp_path, registry, config)


def test_agent_compacts_only_when_the_threshold_is_reached_and_not_every_step(tmp_path):
    llm = ScriptedLLM(*long_script(30))
    result = make_agent(tmp_path, llm, limit=2500).run("task")
    compactions = len(result.metrics.compactions)
    assert result.status == "finished" and 1 <= compactions <= 30 // 4
    assert all(validate_history(request) == [] for request in llm.requests)


def test_tiny_headroom_compacts_often_but_still_not_on_every_step(tmp_path):
    # The stable prefix alone fills most of a 1500-token window, so the threshold is reached again quickly.
    # The growth guard still prevents compaction on every turn; with such a window cache breaks are unavoidable.
    result = make_agent(tmp_path, ScriptedLLM(*long_script(30)), limit=1500).run("task")
    assert result.status == "finished" and len(result.metrics.compactions) < 30 * 0.5


def test_agent_never_compacts_below_the_threshold(tmp_path):
    result = make_agent(tmp_path, ScriptedLLM(*long_script(5)), limit=1_000_000).run("task")
    assert result.metrics.compactions == []


def test_stable_prefix_survives_compaction(tmp_path):
    llm = ScriptedLLM(*long_script(30))
    result = make_agent(tmp_path, llm, limit=2500).run("task")
    assert result.metrics.compactions
    first = llm.requests[0][:2]
    assert all(request[:2] == first for request in llm.requests)
    assert result.metrics.tracker.stable_intact


def test_cache_breaks_happen_only_at_compactions(tmp_path):
    result = make_agent(tmp_path, ScriptedLLM(*long_script(30)), limit=2500).run("task")
    prefix = result.metrics.summary()["prefix"]
    assert prefix["cache_breaks"] == len(result.metrics.compactions)
