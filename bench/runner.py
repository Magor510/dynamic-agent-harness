"""Benchmark runner: the same scenario and checker for every mode."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import tempfile
from pathlib import Path

from bench.mock_llm import MockLLM
from bench.scenarios import SCENARIOS, Scenario
from harness.agent import Agent, AgentConfig
from harness.compaction import CompactionConfig
from harness.llm import LLMClient, LLMContextOverflow
from harness.metrics import MeteredLLM, RunMetrics
from harness.skills import SkillRegistry, render_eager_section
from harness.tokens import TOKENIZER
from harness.tools import HARNESS_ERROR, OK, TOOL_ERROR

ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = ROOT / "baseline" / "agent_original.py"
MAX_TURNS = 60  # the same cap for every mode, so a stuck run ends quickly

MODES = {
    "ORIG": "Original Baseline: baseline/agent_original.py unchanged; all skills in the system prompt",
    "A": "new harness; Dynamic Skills off (all skills in the system prompt); Compaction off",
    "B": "new harness; Dynamic Skills on; Compaction off",
    "C": "new harness; Dynamic Skills off (all skills in the system prompt); Compaction on",
    "D": "new harness; Dynamic Skills on; Compaction on (full)",
    "E": "experiment: like D, but with deliberately lossy (aggressive) compaction that drops facts",
}


def _classify_original_output(text: str) -> str:
    if text.startswith("Exit code: ") and not text.startswith("Exit code: 0"):
        return TOOL_ERROR
    return HARNESS_ERROR if text.startswith("Error") else OK


def run_baseline(scenario: Scenario, sandbox_root: Path, registry: SkillRegistry, llm: LLMClient,
                 metrics: RunMetrics) -> tuple[str, str]:
    """Run baseline/agent_original.py unchanged; only the LLM call, the prompt text and the turn cap are injected."""
    spec = importlib.util.spec_from_file_location("agent_original", BASELINE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.MAX_TURNS = MAX_TURNS
    module.SYSTEM_PROMPT = "\n\n".join([module.SYSTEM_PROMPT, scenario.project_notes, render_eager_section(registry)])
    metered = MeteredLLM(llm, metrics)

    def call_llm(messages):
        response = metered.chat(messages, module.LLM_TOOLS)
        return response.content, response.tool_calls

    original_call_tool = module.call_tool

    def call_tool(name, arguments):
        result = original_call_tool(name, arguments)
        metrics.record_tool(_classify_original_output(result))
        return result

    module.call_llm, module.call_tool = call_llm, call_tool
    output = io.StringIO()
    previous_cwd = os.getcwd()
    os.chdir(sandbox_root)  # the original run_bash has no cwd parameter
    try:
        with contextlib.redirect_stdout(output):
            module.agent_loop(scenario.task_prompt)
    except LLMContextOverflow:
        return "crashed:context_overflow", "the original loop has no overflow handling and raised"
    except Exception as exc:  # noqa: BLE001 - report any crash of the baseline as a result
        return f"crashed:{type(exc).__name__}", str(exc)[:200]
    finally:
        os.chdir(previous_cwd)
    return ("finished" if "Agent finished" in output.getvalue() else "max_turns"), ""


def agent_config(mode: str, window: int, scenario: str = "release_audit") -> AgentConfig:
    compaction = None
    if mode in ("C", "D", "E"):
        compaction = CompactionConfig(context_limit=window, strategy="aggressive" if mode == "E" else "ledger")
    return AgentConfig(skills_mode="lazy" if mode in ("B", "D", "E") else "eager", max_turns=MAX_TURNS,
                       compaction=compaction, project_notes=SCENARIOS[scenario].project_notes)


def run_mode(mode: str, window: int, seed: int | None = None, llm: LLMClient | None = None, llm_label: str = "mock",
             scenario: str = "release_audit") -> dict:
    """Run one mode in a fresh temporary sandbox and return a JSON-serializable result."""
    spec = SCENARIOS[scenario]
    seed = spec.default_seed if seed is None else seed
    registry = SkillRegistry.from_dir(spec.skills_dir)
    metrics = RunMetrics()
    with tempfile.TemporaryDirectory(prefix="bench_sandbox_") as tmp:
        sandbox = spec.build_sandbox(Path(tmp) / "sandbox", seed)
        client = llm or MockLLM(window, spec.policy_factory())
        if mode == "ORIG":
            status, detail = run_baseline(spec, sandbox.root, registry, client, metrics)
            final_message = ""
        else:
            agent = Agent(client, sandbox.root, registry, agent_config(mode, window, scenario), metrics)
            result = agent.run(spec.task_prompt)
            status, detail, final_message = result.status, result.detail, result.final_message
        check = spec.check_result(sandbox.root)
    return {"scenario": scenario, "mode": mode, "description": MODES[mode], "window": window, "seed": seed,
            "llm": llm_label, "tokenizer": TOKENIZER, "status": status, "detail": detail,
            "final_message": final_message, "success": check.success, "check_errors": check.errors,
            "metrics": metrics.summary()}
