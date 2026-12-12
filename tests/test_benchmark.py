"""Benchmark and mock-LLM tests for the release-audit scenario: context dependence, loss of facts, recovery,
dynamic loading, three context sizes, prefix stability."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path

import pytest

from bench.mock_llm import MockLLM
from bench.report import tradeoff_table
from bench.runner import MODES, agent_config, run_mode
from bench.scenarios import SCENARIOS
from bench.task_gen import TASK_PROMPT, build_sandbox, check_result
from harness.agent import Agent, AgentConfig, build_system_prompt
from harness.compaction import CompactionConfig, Compactor, validate_history
from harness.metrics import RunMetrics
from harness.skills import SkillRegistry
from harness.tokens import count_tokens
from run_bench import WINDOWS

SCENARIO = "release_audit"
SIZES = WINDOWS[SCENARIO]
TIGHT, MEDIUM, WIDE = SIZES["tight"], SIZES["medium"], SIZES["wide"]
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def registry() -> SkillRegistry:
    return SkillRegistry.from_dir(SCENARIOS[SCENARIO].skills_dir)


@pytest.fixture(scope="module")
def matrix() -> dict[tuple[str, str], dict]:
    return {(mode, label): run_mode(mode, window) for label, window in SIZES.items() for mode in MODES}


@pytest.fixture(scope="module")
def full_run(registry, tmp_path_factory):
    """A complete lazy run without compaction: the raw history the mock-LLM tests slice and mutate."""
    sandbox = build_sandbox(tmp_path_factory.mktemp("full") / "sb", 7)
    result = Agent(MockLLM(10**9), sandbox.root, registry, agent_config("B", 10**9), RunMetrics()).run(TASK_PROMPT)
    assert check_result(sandbox.root).success
    return result.messages


def start_of_entries_phase(messages: list[dict]) -> int:
    """Index of the first assistant message that works on audit entries (load skill or write)."""
    for index, message in enumerate(messages):
        for call in message.get("tool_calls") or []:
            arguments = call["function"]["arguments"]
            if "audit-entry-writer" in arguments or "audit_entry.py" in arguments:
                return index
    raise AssertionError("no entries phase in history")


def skill_body_index(messages: list[dict], skill: str) -> int:
    return next(i for i, m in enumerate(messages) if m.get("role") == "tool" and f"### Skill: {skill}" in str(m["content"]))


def decide(messages: list[dict], registry, tools=None):
    tools = tools or Agent(MockLLM(1), Path("."), registry, AgentConfig(skills_mode="lazy")).tools
    return MockLLM(10**9).chat(messages, tools)


# --- baseline integrity ----------------------------------------------------------------------------

BASELINE_SHA256 = "47571b7570f03224647aeff70f668e6a7fc6379539b05d4edcd9ea5e5aceeddb"


def test_original_baseline_file_is_unchanged():
    data = (ROOT / "baseline" / "agent_original.py").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == BASELINE_SHA256


# --- the mock reads only the current context -------------------------------------------------------

def test_mock_has_no_hidden_scenario_state():
    mock = MockLLM(100)
    assert set(vars(mock)) == {"context_limit", "policy", "_call_counter"}
    assert set(vars(mock.policy)) == {"max_parallel"}


def test_mock_starts_by_reading_the_three_project_files(registry):
    system = build_system_prompt(registry, AgentConfig(skills_mode="lazy", project_notes=SCENARIOS[SCENARIO].project_notes))
    response = decide([{"role": "system", "content": system}, {"role": "user", "content": TASK_PROMPT}], registry)
    commands = [json.loads(c["function"]["arguments"])["command"] for c in response.tool_calls]
    assert commands == ["python tools/show.py repo/manifest.json", "python tools/show.py repo/policy.md",
                        "python tools/show.py repo/CONFIG.txt"]


def test_mock_takes_values_from_the_context_not_from_the_scenario(full_run, registry):
    skill_idx = skill_body_index(full_run, "audit-entry-writer")  # the next decision is a write command
    context = copy.deepcopy(full_run[:skill_idx + 1])
    for message in context:
        if message["role"] == "tool":
            message["content"] = message["content"].replace("release=", "release=R-9999 old=").replace("owner=OWN-", "owner=OWN-0")
    response = decide(context, registry)
    commands = [json.loads(c["function"]["arguments"])["command"] for c in response.tool_calls]
    assert commands and all("--release R-9999" in c for c in commands) and all(re.search(r"--owner OWN-0\d+", c) for c in commands)


def test_mock_cannot_continue_when_a_needed_fact_is_missing(full_run, registry):
    context = copy.deepcopy(full_run[:skill_body_index(full_run, "audit-entry-writer") + 1])
    for message in context:
        if message["role"] == "tool":  # the p95 results are lost, the executed steps are still known
            message["content"] = re.sub(r"input=\S+ p95=\S+ rows=\d+ skipped=\d+", "", message["content"])
    response = decide(context, registry)
    assert response.tool_calls == [] and response.content.startswith("I cannot continue")


def test_mock_reloads_a_skill_whose_body_is_not_in_the_context(full_run, registry):
    skill_idx = skill_body_index(full_run, "audit-entry-writer")
    context = copy.deepcopy(full_run[:skill_idx + 1])
    context[skill_idx]["content"] = "[body was dropped]"
    response = decide(context, registry)
    assert [(c["function"]["name"], json.loads(c["function"]["arguments"])) for c in response.tool_calls] == \
           [("load_skill", {"name": "audit-entry-writer"})]


def test_mock_reports_completion_from_evidence_even_when_facts_are_gone(full_run, registry):
    context = copy.deepcopy(full_run)
    for message in context:
        if message["role"] == "tool":
            message["content"] = re.sub(r"\S+=\S+", "", message["content"])
    published = [m for m in context if m["role"] == "tool" and "published" in m["content"]]
    assert published  # the publish step succeeded, its evidence is the command, not the removed values
    response = decide(context, registry)
    assert response.tool_calls == [] and not response.content.startswith("I cannot continue")


def test_mock_fails_with_a_context_overflow_error_beyond_its_window(full_run):
    from harness.llm import LLMContextOverflow
    with pytest.raises(LLMContextOverflow):
        MockLLM(500).chat(full_run, [])


# --- compaction quality: correct vs deliberately lossy ----------------------------------------------

def test_correct_compaction_lets_the_agent_finish(matrix):
    for label in ("tight", "medium"):
        result = matrix[("C", label)]
        assert result["success"] and result["metrics"]["compactions"] >= 1 and result["status"] == "finished"
    assert matrix[("D", "tight")]["success"] and matrix[("D", "tight")]["metrics"]["compactions"] >= 1


def test_aggressive_compaction_loses_facts_and_fails_the_task(matrix):
    result = matrix[("E", "tight")]
    assert result["metrics"]["compactions"] >= 1 and not result["success"]
    assert "cannot continue" in result["final_message"] and "no longer available" in result["final_message"]


def test_agent_continues_after_the_lost_facts_are_restored(registry, full_run, tmp_path):
    sandbox = build_sandbox(tmp_path / "sb", 7)
    failed = Agent(MockLLM(TIGHT), sandbox.root, registry, agent_config("E", TIGHT), RunMetrics()).run(TASK_PROMPT)
    assert not check_result(sandbox.root).success and failed.final_message.startswith("I cannot continue")
    # Restore the lost knowledge: a proper ledger of everything up to the start of the entries phase.
    ledger_source = full_run[:start_of_entries_phase(full_run)]
    restored_summary = Compactor(CompactionConfig(TIGHT)).compact(ledger_source + _one_more_turn(), keep_recent_turns=1)[2]
    restored = failed.messages[:2] + [restored_summary]
    assert validate_history(restored) == []
    resumed = Agent(MockLLM(TIGHT), sandbox.root, registry, agent_config("D", TIGHT), RunMetrics()).run(messages=restored)
    assert resumed.status == "finished" and check_result(sandbox.root).success


def _one_more_turn() -> list[dict]:
    return [{"role": "assistant", "content": "next", "tool_calls": [{"id": "x", "type": "function",
             "function": {"name": "bash", "arguments": json.dumps({"command": "echo"})}}]},
            {"role": "tool", "tool_call_id": "x", "content": "Exit code: 0\n"}]


# --- dynamic loading effect -------------------------------------------------------------------------

def test_without_dynamic_loading_skill_descriptions_inflate_the_context(registry):
    eager = count_tokens(build_system_prompt(registry, AgentConfig(skills_mode="eager")))
    lazy = count_tokens(build_system_prompt(registry, AgentConfig(skills_mode="lazy")))
    assert eager > 5 * lazy


def test_eager_prompt_grows_with_every_skill_but_the_lazy_catalog_barely_does(registry):
    small = SkillRegistry(registry.skills()[:10])
    eager_growth = count_tokens(registry.full_text()) - count_tokens(small.full_text())
    lazy_growth = count_tokens(registry.catalog_text()) - count_tokens(small.catalog_text())
    assert len(registry) >= 25 and eager_growth > 8 * lazy_growth


def test_with_dynamic_loading_unused_skills_never_enter_the_history(full_run, registry):
    loaded = {m for msg in full_run if msg["role"] == "tool" for m in re.findall(r"^### Skill: (\S+)", str(msg["content"]), re.M)}
    assert loaded == {"latency-percentile", "audit-entry-writer", "release-publisher"}
    assert "latency-histogram" not in json.dumps(full_run[2:])


def test_dynamic_loading_saves_tokens_on_the_same_scenario(matrix):
    assert matrix[("B", "wide")]["metrics"]["total_tokens"] < 0.7 * matrix[("A", "wide")]["metrics"]["total_tokens"]


def test_skills_are_reloaded_after_compaction(matrix):
    full, without_compaction = matrix[("D", "tight")]["metrics"], matrix[("B", "tight")]["metrics"]
    assert full["compactions"] >= 1 and full["skills_loaded"] >= without_compaction["skills_loaded"]


def test_skill_loading_costs_extra_tool_calls_and_that_cost_is_reported(matrix):
    a, b = matrix[("A", "wide")]["metrics"], matrix[("B", "wide")]["metrics"]
    assert b["tool_calls"] - a["tool_calls"] == b["skills_loaded"] > 0


# --- same scenario, objective checking, reproducibility ---------------------------------------------

def tree_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        digest.update(str(path.relative_to(root)).encode() + path.read_bytes())
    return digest.hexdigest()


def test_sandbox_is_identical_for_the_same_seed_and_differs_for_another(tmp_path):
    a, b, c = (build_sandbox(tmp_path / n, seed) for n, seed in (("a", 7), ("b", 7), ("c", 8)))
    assert tree_hash(a.root) == tree_hash(b.root) != tree_hash(c.root)


def test_all_modes_use_the_same_scenario_and_checker(matrix):
    assert {r["seed"] for r in matrix.values()} == {7} and {r["llm"] for r in matrix.values()} == {"mock"}
    assert {r["scenario"] for r in matrix.values()} == {SCENARIO}


def test_checker_rejects_missing_and_tampered_results(registry, tmp_path):
    sandbox = build_sandbox(tmp_path / "sb", 7)
    assert not check_result(sandbox.root).success
    Agent(MockLLM(10**9), sandbox.root, registry, agent_config("B", 10**9), RunMetrics()).run(TASK_PROMPT)
    assert check_result(sandbox.root).success
    report_path = sandbox.root / "out" / "report.json"
    report = json.loads(report_path.read_text())
    report["services"][sandbox.services[0]]["owner"] = "OWN-0000"
    other = report["services"][sandbox.services[1]]
    other["flagged"] = not other["flagged"]
    report_path.write_text(json.dumps(report))
    errors = check_result(sandbox.root).errors
    assert any("wrong owner" in e for e in errors) and any("wrong flag" in e for e in errors)


def test_results_are_reproducible():
    def stable(result):
        result = copy.deepcopy(result)
        for volatile in ("wall_time_s", "llm_latency_s"):
            result["metrics"].pop(volatile)
        return result
    assert stable(run_mode("D", TIGHT)) == stable(run_mode("D", TIGHT))


def test_scenario_contains_realistic_errors_that_agents_must_recover_from(matrix):
    assert matrix[("B", "wide")]["metrics"]["tool_errors"] >= 2 and matrix[("B", "wide")]["success"]


# --- three context sizes ------------------------------------------------------------------------------

def test_window_sizes_follow_the_documented_rule(matrix):
    peak = matrix[("A", "wide")]["metrics"]["peak_prompt_tokens"]
    medium = math.ceil(peak / 1024) * 1024
    assert (MEDIUM, TIGHT, WIDE) == (medium, math.floor(0.75 * medium / 256) * 256, 131072)
    assert matrix[("B", "wide")]["metrics"]["peak_prompt_tokens"] < TIGHT < peak <= MEDIUM


def test_tight_window_outcomes(matrix):
    outcome = {mode: matrix[(mode, "tight")] for mode in MODES}
    assert outcome["ORIG"]["status"] == "crashed:context_overflow" and not outcome["ORIG"]["success"]
    assert outcome["A"]["status"] == "context_overflow" and not outcome["A"]["success"]
    assert all(outcome[m]["success"] for m in ("B", "C", "D")) and not outcome["E"]["success"]


def test_medium_window_outcomes(matrix):
    assert all(matrix[(m, "medium")]["success"] for m in ("A", "B", "C", "D"))
    assert matrix[("C", "medium")]["metrics"]["compactions"] >= 1  # the eager prefix leaves little headroom
    assert matrix[("ORIG", "medium")]["metrics"]["peak_prompt_tokens"] >= matrix[("A", "medium")]["metrics"]["peak_prompt_tokens"]


def test_wide_window_all_modes_succeed_and_compaction_stays_idle(matrix):
    assert all(matrix[(m, "wide")]["success"] for m in MODES)
    assert all(matrix[(m, "wide")]["metrics"]["compactions"] == 0 for m in MODES)
    assert matrix[("C", "wide")]["metrics"]["total_tokens"] == matrix[("A", "wide")]["metrics"]["total_tokens"]
    assert matrix[("D", "wide")]["metrics"]["total_tokens"] == matrix[("B", "wide")]["metrics"]["total_tokens"]


def test_compaction_reduces_cumulative_input_tokens_when_the_context_is_long(matrix):
    assert matrix[("D", "tight")]["metrics"]["input_tokens"] < matrix[("B", "tight")]["metrics"]["input_tokens"]
    assert matrix[("D", "tight")]["metrics"]["compaction_tokens_removed"] > 0


def test_tradeoff_table_is_computed_from_the_results(matrix):
    wide = [matrix[(m, "wide")] for m in MODES]
    row = next(line for line in tradeoff_table(wide) if line.startswith("| B против A"))
    expected = matrix[("B", "wide")]["metrics"]["total_tokens"] / matrix[("A", "wide")]["metrics"]["total_tokens"] - 1
    assert f"{expected * 100:+.1f}%" in row
    tight_row = next(line for line in tradeoff_table([matrix[(m, "tight")] for m in MODES]) if line.startswith("| C против A"))
    assert "не сравнимо" in tight_row  # A did not finish in the tight window


def test_metrics_include_context_size_and_latency(matrix):
    for result in matrix.values():
        metrics = result["metrics"]
        assert metrics["peak_prompt_tokens"] >= metrics["mean_prompt_tokens"] > 0
        assert metrics["llm_latency_s"] >= 0 and metrics["wall_time_s"] > 0


# --- prefix stability (local, textual) ----------------------------------------------------------------

@pytest.mark.parametrize("label", list(SIZES))
@pytest.mark.parametrize("mode", list(MODES))
def test_stable_prefix_is_never_modified_in_any_mode(matrix, mode, label):
    assert matrix[(mode, label)]["metrics"]["prefix"]["stable_prefix_intact"]


@pytest.mark.parametrize("label", list(SIZES))
@pytest.mark.parametrize("mode", ["C", "D", "E"])
def test_prefix_breaks_only_at_compactions(matrix, mode, label):
    metrics = matrix[(mode, label)]["metrics"]
    assert metrics["prefix"]["cache_breaks"] == metrics["compactions"]


def test_without_compaction_the_request_prefix_is_fully_reused_between_steps(matrix):
    for mode in ("ORIG", "A", "B"):
        prefix = matrix[(mode, "wide")]["metrics"]["prefix"]
        assert prefix["reuse_min"] == 1.0 and prefix["cache_breaks"] == 0


def test_local_metrics_are_labelled_as_local_estimates(matrix):
    for result in matrix.values():
        assert result["llm"] == "mock"
        assert all(source.startswith("local:") for source in result["metrics"]["token_sources"])
        assert result["metrics"]["cached_tokens"] is None
