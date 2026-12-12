"""Synthetic project generator, task prompt, and the objective result checker."""
from __future__ import annotations

import json
import math
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

from bench.spec import ALL_SKILLS

SERVICE_NAMES = ["billing", "auth", "catalog", "cart", "search", "notify", "report", "gateway", "profile",
                 "inventory", "shipping", "payments"]
_FACTORS = [0.7, 1.2, 0.9, 1.4, 0.6, 1.05, 0.85, 1.3, 0.75, 1.15, 0.95, 1.35]  # p95 relative to the policy threshold
THRESHOLD_MS = 250
BAD_ROW_SERVICE_INDICES = (2, 7)  # these services have a malformed row in metrics.csv
BAD_ROW_LINE = 17
_TOOLS_SOURCE = Path(__file__).parent / "sandbox_tools"

_NOTES = [
    "Runbook: restart the worker pool before rotating credentials and escalate after two failed attempts.",
    "Capacity review is scheduled quarterly and covers storage growth, queue backlog, and cost projections.",
    "On-call handover notes live in the shared wiki; update them whenever the ownership of a service moves.",
    "Dashboards for this service are reviewed weekly together with the incident follow-up actions.",
    "Dependencies are documented in the architecture notes; changes to them require a review by the platform team.",
    "Alert routing was reorganised last quarter, so pages now reach the owning team before the platform rotation.",
    "Load tests run nightly against the staging environment and their reports are archived for ninety days.",
    "Data retention follows the company policy; exports for audits must be requested through the compliance desk.",
]

TASK_PROMPT = """\
Release audit. Work in the current directory (the project root). Use `python tools/show.py <path>` to read files.

1. Read repo/manifest.json (release id and the list of services), repo/policy.md (release rules) and
   repo/CONFIG.txt (deployment configuration).
2. Phase 1 - collect data for EVERY service in the manifest: its owner (from the service's service.json) and its
   p95 latency (from the metrics file named in service.json).
3. Phase 2 - only after phase 1 is complete for all services, write one audit entry per service.
4. Phase 3 - publish the release.

Skills describe the exact usage of every tool; follow them instead of guessing flags. Finish with a short summary."""

PROJECT_NOTES = ("## Project notes\nThe project root contains `repo/` (data) and `tools/` (command-line tools). "
                 "`python tools/show.py <path>` prints a file in compact form.")


@dataclass(frozen=True)
class Sandbox:
    root: Path
    release: str
    token: str
    services: list[str]
    owners: dict[str, str]


def build_sandbox(root: Path, seed: int = 7) -> Sandbox:
    """Create the synthetic repository, data, and tools under `root` (must be empty or new)."""
    rng = random.Random(seed)
    names = SERVICE_NAMES[:]
    rng.shuffle(names)
    release = f"R-{rng.randint(2000, 2999)}"
    token = f"TKN-{rng.randrange(16 ** 6):06x}"
    owners = {name: f"OWN-{rng.randint(1000, 9999)}" for name in names}
    repo = root / "repo"
    (repo / "services").mkdir(parents=True)
    (repo / "manifest.json").write_text(json.dumps(
        {"release": release, "services": [{"name": n, "path": f"services/{n}"} for n in names]}, indent=2),
        encoding="utf-8")
    (repo / "policy.md").write_text(
        "# Release policy\nServices are audited before every release.\n"
        f"RULE latency_threshold_ms={THRESHOLD_MS}\n"
        "A service whose p95 latency is strictly greater than the threshold must be flagged.\n"
        "RULE entries_dir=out/entries\nEvery service needs exactly one audit entry before the release is published.\n",
        encoding="utf-8")
    (repo / "CONFIG.txt").write_text(
        "# Deployment configuration (synthetic)\nlog_level=info\nregion_default=eu-west\nretries=3\n"
        f"deploy_token={token}\nartifact_store=s3://synthetic-bucket/releases\nnotify_channel=release-audit\n",
        encoding="utf-8")
    for index, name in enumerate(names):
        service_dir = repo / "services" / name
        service_dir.mkdir()
        (service_dir / "service.json").write_text(json.dumps(
            {"name": name, "owner": owners[name], "region": "eu-west", "metrics": "metrics.csv", "tier": index % 3 + 1,
             "notes": _NOTES}, indent=2), encoding="utf-8")
        _write_metrics(service_dir / "metrics.csv", rng, THRESHOLD_MS * _FACTORS[index],
                       bad_row=index in BAD_ROW_SERVICE_INDICES)
    tools = root / "tools"
    shutil.copytree(_TOOLS_SOURCE, tools, ignore=shutil.ignore_patterns("__pycache__"))
    for skill in ALL_SKILLS:
        if skill.op:  # generated tools only; the three real ones already exist
            (tools / skill.script).write_text(
                f'"""Generated tool for skill {skill.name}."""\nimport _lib\n\n'
                f'_lib.run_generic("{skill.op}", "{skill.column}", "{skill.profile}")\n', encoding="utf-8")
    return Sandbox(root, release, token, names, owners)


def _write_metrics(path: Path, rng: random.Random, base: float, bad_row: bool) -> None:
    values = [int(base * rng.uniform(0.45, 0.95)) for _ in range(38)] + [int(base), int(base * 1.1)]
    rng.shuffle(values)
    rows = [f"2025-01-{i + 1:02d}T10:00,{v},{rng.randint(0, 3)}" for i, v in enumerate(values)]
    if bad_row:
        rows[BAD_ROW_LINE - 2] = f"2025-01-{BAD_ROW_LINE - 1:02d}T10:00,n/a,1"  # line numbers count the header
    path.write_text("ts,latency_ms,errors\n" + "\n".join(rows) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class CheckResult:
    success: bool
    errors: list[str]


def _nearest_rank(values: list[float], pct: int) -> float:
    ordered = sorted(values)
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]


def _expected(root: Path) -> dict[str, dict]:
    """Ground truth recomputed from the sandbox files (independent of any agent output)."""
    manifest = json.loads((root / "repo" / "manifest.json").read_text(encoding="utf-8"))
    expected = {}
    for item in manifest["services"]:
        service_dir = root / "repo" / item["path"]
        service = json.loads((service_dir / "service.json").read_text(encoding="utf-8"))
        values = []
        for line in (service_dir / service["metrics"]).read_text(encoding="utf-8").splitlines()[1:]:
            try:
                values.append(float(line.split(",")[1]))
            except ValueError:
                continue
        p95 = _nearest_rank(values, 95)
        expected[item["name"]] = {"owner": service["owner"], "p95": p95, "flagged": p95 > THRESHOLD_MS}
    return expected


def check_result(root: Path) -> CheckResult:
    errors = []
    report_path = root / "out" / "report.json"
    if not report_path.is_file():
        return CheckResult(False, ["out/report.json was not produced"])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    manifest = json.loads((root / "repo" / "manifest.json").read_text(encoding="utf-8"))
    if report.get("release") != manifest["release"]:
        errors.append(f"wrong release {report.get('release')!r}")
    expected = _expected(root)
    if set(report.get("services", {})) != set(expected):
        errors.append("report services differ from the manifest")
    for name, truth in expected.items():
        got = report.get("services", {}).get(name)
        if got is None:
            continue
        if got["owner"] != truth["owner"]:
            errors.append(f"{name}: wrong owner {got['owner']!r}")
        if abs(got["p95"] - truth["p95"]) > 0.05:
            errors.append(f"{name}: wrong p95 {got['p95']} (expected {truth['p95']})")
        if got["flagged"] != truth["flagged"]:
            errors.append(f"{name}: wrong flag {got['flagged']}")
    return CheckResult(not errors, errors)
