"""Benchmark scenarios: each bundles a sandbox generator, task prompt, skills, mock policy and checker."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from bench import task_gen as release_audit
from bench.independent import policy as warehouse_policy
from bench.independent import task_gen as warehouse
from bench.mock_llm import Policy
from bench.release_policy import ReleaseAuditPolicy

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Scenario:
    name: str
    skills_dir: Path
    build_sandbox: Callable[[Path, int], object]  # returns an object with a `.root` path
    task_prompt: str
    project_notes: str
    check_result: Callable[[Path], object]  # returns an object with `.success` and `.errors`
    policy_factory: Callable[[], Policy]
    default_seed: int


SCENARIOS = {
    "release_audit": Scenario("release_audit", ROOT / "skills", release_audit.build_sandbox, release_audit.TASK_PROMPT,
                              release_audit.PROJECT_NOTES, release_audit.check_result, ReleaseAuditPolicy, 7),
    "warehouse": Scenario("warehouse", ROOT / "skills_independent", warehouse.build_sandbox, warehouse.TASK_PROMPT,
                          warehouse.PROJECT_NOTES, warehouse.check_result, warehouse_policy.WarehousePolicy, 11),
}
