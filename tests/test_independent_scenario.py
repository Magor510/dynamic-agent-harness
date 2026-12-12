"""Independent verification: a scenario (warehouse escalation) that was written after the harness, the compactor and the
release-audit mock were finished. Its first run was recorded before any fix (results/independent_first_run.json)."""
from __future__ import annotations

import copy
import inspect
import json
import math
from pathlib import Path

import pytest

import bench.independent.policy as warehouse_policy
from bench.independent import task_gen
from bench.independent.policy import WarehousePolicy
from bench.mock_llm import MockLLM
from bench.runner import MODES, agent_config, run_mode
from bench.scenarios import SCENARIOS
from harness.agent import Agent, AgentConfig, build_system_prompt
from harness.metrics import RunMetrics
from harness.skills import SkillRegistry
from run_bench import STRESS_WINDOWS, WINDOWS

SCENARIO = "warehouse"
SIZES = WINDOWS[SCENARIO]
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def matrix() -> dict[tuple[str, str], dict]:
    return {(mode, label): run_mode(mode, window, scenario=SCENARIO) for label, window in SIZES.items() for mode in MODES}


@pytest.fixture(scope="module")
def first_run() -> list[dict]:
    return json.loads((ROOT / "results" / "independent_first_run.json").read_text(encoding="utf-8"))


# --- independence ---------------------------------------------------------------------------------

def test_the_scenario_shares_no_policy_code_or_data_with_the_release_audit_scenario():
    source = inspect.getsource(warehouse_policy)
    assert "release_policy" not in source and "task_gen import" not in source
    assert WarehousePolicy is not SCENARIOS["release_audit"].policy_factory
    release, warehouse = SCENARIOS["release_audit"], SCENARIOS[SCENARIO]
    assert release.skills_dir != warehouse.skills_dir
    release_names = set(SkillRegistry.from_dir(release.skills_dir).names())
    warehouse_names = set(SkillRegistry.from_dir(warehouse.skills_dir).names())
    assert {"shipment-backlog", "escalation-ticket", "summary-publisher"} <= warehouse_names
    assert not release_names & {"shipment-backlog", "escalation-ticket", "summary-publisher"}
    assert 25 <= len(warehouse_names) <= 30


def test_the_scenario_uses_different_output_formats_than_key_value_lines(tmp_path):
    sandbox = task_gen.build_sandbox(tmp_path / "sb", 11)
    runbook = (sandbox.root / "RUNBOOK.txt").read_text(encoding="utf-8")
    ops = (sandbox.root / "ops.cfg").read_text(encoding="utf-8")
    assert sandbox.code in runbook and "=" not in runbook  # the code is stated in prose
    assert "max_backlog: " in ops and "=" not in ops  # `key: value` config, not `key=value`


def test_the_compactor_and_mock_engine_contain_no_scenario_specific_names():
    for module in ("harness/compaction.py", "harness/agent.py", "bench/mock_llm.py"):
        text = (ROOT / module).read_text(encoding="utf-8")
        for name in ("warehouse", "backlog", "escalation", "ESC-", "latency_threshold", "deploy_token", "release="):
            assert name not in text, f"{name} found in {module}"


def test_committed_independent_skills_match_the_generator(tmp_path):
    from bench.independent.spec import ALL_SKILLS
    from bench.skill_gen import write_skills
    write_skills(tmp_path, ALL_SKILLS)
    committed = SkillRegistry.from_dir(SCENARIOS[SCENARIO].skills_dir)
    regenerated = SkillRegistry.from_dir(tmp_path)
    assert not committed.errors and committed.names() == regenerated.names()
    assert all(committed.load(n) == regenerated.load(n) for n in committed.names())


def test_sandbox_is_deterministic_for_a_seed(tmp_path):
    spec = SCENARIOS[SCENARIO]
    a, b, c = (spec.build_sandbox(tmp_path / n, seed).root for n, seed in (("a", 11), ("b", 11), ("c", 12)))

    def tree(root: Path) -> dict[str, bytes]:
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}

    assert tree(a) == tree(b) != tree(c)


def test_checker_rejects_missing_and_tampered_results(tmp_path):
    spec = SCENARIOS[SCENARIO]
    sandbox = spec.build_sandbox(tmp_path / "sb", spec.default_seed)
    assert not spec.check_result(sandbox.root).success
    registry = SkillRegistry.from_dir(spec.skills_dir)
    Agent(MockLLM(10**9, spec.policy_factory()), sandbox.root, registry, agent_config("B", 10**9, SCENARIO),
          RunMetrics()).run(spec.task_prompt)
    assert spec.check_result(sandbox.root).success
    truth = task_gen.expected_backlogs(sandbox.root)
    at_limit = [wid for wid, backlog in truth.items() if backlog == task_gen.MAX_BACKLOG]
    assert at_limit and not any((sandbox.root / "out" / "tickets" / f"{wid}.json").exists() for wid in at_limit)
    path = next((sandbox.root / "out" / "tickets").glob("*.json"))
    ticket = json.loads(path.read_text())
    ticket["backlog"] += 1
    path.write_text(json.dumps(ticket))
    assert any("wrong ticket content" in e for e in spec.check_result(sandbox.root).errors)


# --- the first run was recorded before any fix ----------------------------------------------------------

def test_the_first_run_is_recorded_and_documents_the_failure_that_led_to_the_fix(first_run):
    assert len(first_run) == 18 and {r["scenario"] for r in first_run} == {SCENARIO}
    by = {(r["mode"], r["window_label"]): r for r in first_run}
    # With the key=value-only fact extraction, compaction lost the warehouse list in the eager-skills mode.
    for label in ("tight", "medium"):
        assert not by[("C", label)]["success"] and "warehouse list" in by[("C", label)]["final_message"]
    assert all(by[(m, "wide")]["success"] for m in MODES)


# --- results after the generic fixes (no longer unseen) ------------------------------------------------

def test_window_sizes_follow_the_documented_rule(matrix):
    peak = matrix[("A", "wide")]["metrics"]["peak_prompt_tokens"]
    medium = math.ceil(peak / 1024) * 1024
    assert (SIZES["medium"], SIZES["tight"]) == (medium, math.floor(0.75 * medium / 256) * 256)
    assert matrix[("B", "wide")]["metrics"]["peak_prompt_tokens"] < SIZES["tight"] < peak <= SIZES["medium"]


def test_wide_window_all_modes_succeed_without_compaction(matrix):
    assert all(matrix[(m, "wide")]["success"] and matrix[(m, "wide")]["metrics"]["compactions"] == 0 for m in MODES)


def test_dynamic_loading_saves_tokens_here_too(matrix):
    assert matrix[("B", "wide")]["metrics"]["total_tokens"] < 0.7 * matrix[("A", "wide")]["metrics"]["total_tokens"]


def test_compaction_preserves_the_facts_this_scenario_needs(matrix):
    result = matrix[("C", "medium")]
    assert result["success"] and result["metrics"]["compactions"] >= 1
    assert matrix[("D", "tight")]["success"] and matrix[("D", "tight")]["metrics"]["compactions"] >= 1


def test_tight_window_without_mechanisms_fails(matrix):
    assert not matrix[("ORIG", "tight")]["success"] and not matrix[("A", "tight")]["success"]
    assert matrix[("B", "tight")]["success"]


def test_eager_skills_leave_no_room_in_the_tight_window_even_with_compaction(matrix):
    # Honest limit of compaction: the stable prefix (all skill bodies) nearly fills the window, so it cannot help.
    result = matrix[("C", "tight")]
    assert not result["success"] and result["status"] == "context_overflow"


@pytest.mark.parametrize("label", list(SIZES))
@pytest.mark.parametrize("mode", list(MODES))
def test_prefix_is_stable_in_every_mode_and_window(matrix, mode, label):
    prefix = matrix[(mode, label)]["metrics"]["prefix"]
    assert prefix["stable_prefix_intact"]
    if mode in ("C", "D", "E"):
        assert prefix["cache_breaks"] == matrix[(mode, label)]["metrics"]["compactions"]


def test_the_policy_reports_completion_from_evidence_without_facts():
    system = build_system_prompt(SkillRegistry([]), AgentConfig(skills_mode="lazy", project_notes=""))
    task = SCENARIOS[SCENARIO].task_prompt
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    for i, command in enumerate(("python tools/view.py data/warehouses.csv", "python tools/view.py ops.cfg",
                                 "python tools/view.py RUNBOOK.txt", "python tools/publish_summary.py --code X --tickets 1 --profile p")):
        messages.append({"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}", "type": "function",
                         "function": {"name": "bash", "arguments": json.dumps({"command": command})}}]})
        messages.append({"role": "tool", "tool_call_id": f"c{i}", "content": "Exit code: 0\nnothing useful"})
    response = MockLLM(10**9, WarehousePolicy()).chat(copy.deepcopy(messages), [])
    assert response.tool_calls == [] and "published" in response.content


# --- stress size: compaction in the middle of the run -------------------------------------------------------

STRESS = STRESS_WINDOWS[SCENARIO]["stress"]


@pytest.fixture(scope="module")
def stress() -> dict[str, dict]:
    return {mode: run_mode(mode, STRESS, scenario=SCENARIO) for mode in MODES}


def test_the_stress_size_follows_the_documented_rule(matrix):
    peak_b = matrix[("B", "wide")]["metrics"]["peak_prompt_tokens"]
    assert STRESS == math.floor(0.85 * peak_b / 256) * 256


def test_the_rule_based_tight_size_alone_compacts_only_on_the_last_request(matrix):
    # Why the stress size exists: here the lazy modes compact after the work is done, so success proves nothing
    # about fact preservation (even the lossy mode E succeeds).
    for mode in ("D", "E"):
        metrics = matrix[(mode, "tight")]["metrics"]
        assert metrics["compactions"] == 1 and metrics["compaction_before_requests"] == [metrics["requests"]]
    assert matrix[("E", "tight")]["success"]


def test_compaction_in_the_middle_of_the_run_preserves_facts_in_mode_d(stress):
    metrics = stress["D"]["metrics"]
    assert stress["D"]["success"] and metrics["compactions"] >= 2
    assert metrics["compaction_before_requests"][0] < metrics["requests"] - 3  # early enough to matter
    assert validate_stable(metrics)


def test_lossy_compaction_fails_at_the_stress_size(stress):
    assert not stress["E"]["success"] and stress["E"]["metrics"]["compactions"] >= 1
    assert "no longer available" in stress["E"]["final_message"]


def test_modes_without_a_working_mechanism_fail_at_the_stress_size(stress):
    assert not any(stress[m]["success"] for m in ("ORIG", "A", "B", "C"))


def validate_stable(metrics: dict) -> bool:
    prefix = metrics["prefix"]
    return prefix["stable_prefix_intact"] and prefix["cache_breaks"] == metrics["compactions"]
