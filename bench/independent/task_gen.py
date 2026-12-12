"""Independent scenario: synthetic warehouse project, task prompt and objective checker.

This scenario was written after the harness, the compactor and the release-audit mock were finished, and none of
them was changed to fit it before its first run (see results/independent_first_run.json).
"""
from __future__ import annotations

import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

from bench.independent.spec import ALL_SKILLS

WAREHOUSE_NAMES = ["Hamburg", "Rotterdam", "Antwerp", "Lyon", "Milan", "Madrid", "Warsaw", "Prague", "Vienna", "Zurich"]
_TARGET_BACKLOGS = [9, 22, 15, 30, 18, 12, 27, 19, 7, 24]  # 18 equals the limit: must NOT be escalated
MAX_BACKLOG, REVIEW_DAYS = 18, 14
MALFORMED_INDICES = (3, 6)
MALFORMED_LINE = 12
_TOOLS_SOURCE = Path(__file__).parent / "sandbox_tools"

TASK_PROMPT = """\
Warehouse escalation. Work in the current directory (the project root). Use `python tools/view.py <path>` to read files.

1. Read data/warehouses.csv (the warehouses and their shipment files), ops.cfg (the limits) and RUNBOOK.txt
   (the escalation procedure).
2. Phase 1 - for EVERY warehouse measure its backlog of overdue pending shipments from its shipment file.
3. Phase 2 - only after phase 1 is complete for all warehouses, create an escalation ticket for each warehouse that
   exceeds the limit.
4. Phase 3 - publish the escalation summary.

Skills describe the exact usage of every tool; follow them instead of guessing flags. Finish with a short summary."""

PROJECT_NOTES = ("## Project notes\nThe project root contains `data/` and `tools/` (command-line tools). "
                 "`python tools/view.py <path>` prints a file.")


@dataclass(frozen=True)
class Sandbox:
    root: Path
    code: str
    warehouses: list[str]


def build_sandbox(root: Path, seed: int = 11) -> Sandbox:
    rng = random.Random(seed)
    ids = [f"W{n:02d}" for n in range(1, len(WAREHOUSE_NAMES) + 1)]
    code = f"ESC-{rng.randint(10, 99)}{rng.choice('KMQRTX')}"
    shipments = root / "data" / "shipments"
    shipments.mkdir(parents=True)
    lines = ["id,name,region,capacity"]
    for index, (wid, name) in enumerate(zip(ids, WAREHOUSE_NAMES)):
        lines.append(f"{wid},{name},{rng.choice(['EU', 'EU', 'UK', 'US'])},{rng.randrange(800, 2400, 100)}")
        _write_shipments(shipments / f"{wid}.jsonl", wid, rng, _TARGET_BACKLOGS[index], index in MALFORMED_INDICES)
    (root / "data" / "warehouses.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (root / "ops.cfg").write_text(
        f"# Operations configuration\n[limits]\nmax_backlog: {MAX_BACKLOG}\nreview_days: {REVIEW_DAYS}\n"
        "[escalation]\nchannel: ops-night\nowner_group: logistics-core\n", encoding="utf-8")
    (root / "RUNBOOK.txt").write_text(
        "Quarterly escalation runbook\n"
        "Warehouses that exceed the maximum backlog from the operations configuration are escalated with a ticket.\n"
        f"Every ticket must carry the escalation code of the quarter. The code for this quarter is {code}.\n"
        "Do not escalate warehouses that are exactly at the limit.\n"
        "After all tickets exist the summary is published once.\n", encoding="utf-8")
    shutil.copytree(_TOOLS_SOURCE, root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    for skill in ALL_SKILLS:
        if skill.op:
            (root / "tools" / skill.script).write_text(
                f'"""Generated tool for skill {skill.name}."""\nimport _lib\n\n'
                f'_lib.run_generic("{skill.op}", "{skill.column}", "{skill.profile}")\n', encoding="utf-8")
    return Sandbox(root, code, ids)


def _write_shipments(path: Path, wid: str, rng: random.Random, backlog: int, malformed: bool) -> None:
    records = [{"status": "pending", "age_days": rng.randint(REVIEW_DAYS + 1, REVIEW_DAYS + 40)} for _ in range(backlog)]
    records += [{"status": "pending", "age_days": rng.randint(1, REVIEW_DAYS)} for _ in range(8)]  # not overdue
    records += [{"status": rng.choice(["shipped", "delayed"]), "age_days": rng.randint(1, 60)} for _ in range(45 - len(records))]
    rng.shuffle(records)
    rows = [json.dumps({"id": f"S-{wid}-{i:03d}", **r}) for i, r in enumerate(records, start=1)]
    if malformed:  # a truncated JSON line; the checker skips malformed lines too, so the truth stays consistent
        rows[MALFORMED_LINE - 1] = rows[MALFORMED_LINE - 1][:-8]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class CheckResult:
    success: bool
    errors: list[str]


def expected_backlogs(root: Path) -> dict[str, int]:
    """Ground truth recomputed from the shipment files, skipping malformed lines."""
    result = {}
    for line in (root / "data" / "warehouses.csv").read_text(encoding="utf-8").splitlines()[1:]:
        wid = line.split(",")[0]
        backlog = 0
        for raw in (root / "data" / "shipments" / f"{wid}.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            backlog += record["status"] == "pending" and record["age_days"] > REVIEW_DAYS
        result[wid] = backlog
    return result


def check_result(root: Path) -> CheckResult:
    errors = []
    summary_path = root / "out" / "summary.json"
    if not summary_path.is_file():
        return CheckResult(False, ["out/summary.json was not produced"])
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    code = next(line.split("is ")[-1].rstrip(".") for line in (root / "RUNBOOK.txt").read_text(encoding="utf-8").splitlines()
                if "code for this quarter" in line)
    expected = {wid for wid, backlog in expected_backlogs(root).items() if backlog > MAX_BACKLOG}
    if summary.get("code") != code:
        errors.append(f"wrong code {summary.get('code')!r}")
    if set(summary.get("tickets", [])) != expected:
        errors.append(f"tickets {sorted(summary.get('tickets', []))} differ from expected {sorted(expected)}")
    truth = expected_backlogs(root)
    for wid in expected:
        path = root / "out" / "tickets" / f"{wid}.json"
        if not path.is_file():
            errors.append(f"{wid}: ticket missing")
            continue
        ticket = json.loads(path.read_text(encoding="utf-8"))
        if ticket["backlog"] != truth[wid] or ticket["code"] != code:
            errors.append(f"{wid}: wrong ticket content {ticket}")
    return CheckResult(not errors, errors)
