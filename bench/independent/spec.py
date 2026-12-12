"""Skills of the independent scenario (warehouse backlog escalation): 3 task skills + 25 generated distractors."""
from __future__ import annotations

import hashlib
import itertools

from bench.spec import SkillSpec

BACKLOG_PROFILE, TICKET_PROFILE, SUMMARY_PROFILE = "sb-4f2", "et-a09", "sp-77d"

REAL_SKILLS = [
    SkillSpec(
        "shipment-backlog",
        "Count overdue pending shipments in one warehouse JSONL file",
        f"""Counts the pending shipments of one warehouse that are older than a number of days.
Usage: python tools/backlog.py --file {{file}} --older-than {{days}} --profile {BACKLOG_PROFILE}
Flags:
  --file        path to the warehouse shipments file (JSON lines)
  --older-than  age threshold in days; only shipments with a larger age_days are counted
  --profile     mandatory profile; for this skill it is always {BACKLOG_PROFILE}
  --lenient     skip malformed JSON lines instead of failing (use it only after an "invalid JSON" error)
Output: one JSON object per call, with the warehouse id, the backlog, the scanned and the skipped line counts.
Notes:
  - Exit code 2: a line could not be parsed. Exit code 3: wrong profile.""",
        "backlog.py", profile=BACKLOG_PROFILE),
    SkillSpec(
        "escalation-ticket",
        "Create an escalation ticket for a warehouse whose backlog is over the limit",
        f"""Writes out/tickets/<warehouse>.json for one warehouse.
Usage: python tools/ticket.py --warehouse {{warehouse}} --backlog {{backlog}} --code {{code}} --profile {TICKET_PROFILE}
Flags:
  --warehouse  warehouse id such as W03
  --backlog    measured backlog of the warehouse
  --code       escalation code of the current quarter (ESC-...)
  --profile    mandatory profile; for this skill it is always {TICKET_PROFILE}
Output: one JSON object with the ticket id, the warehouse and the code.
Notes:
  - Create tickets only for warehouses whose backlog is greater than the configured maximum backlog.""",
        "ticket.py", profile=TICKET_PROFILE),
    SkillSpec(
        "summary-publisher",
        "Publish the escalation summary once all tickets exist",
        f"""Collects out/tickets/*.json into out/summary.json.
Usage: python tools/publish_summary.py --code {{code}} --tickets {{tickets}} --profile {SUMMARY_PROFILE}
Flags:
  --code     escalation code of the current quarter
  --tickets  the number of tickets that were created
  --profile  mandatory profile; for this skill it is always {SUMMARY_PROFILE}
Output: one JSON object with the published flag and the ticket count.
Notes:
  - Exit code 4: the number of ticket files differs from --tickets.""",
        "publish_summary.py", profile=SUMMARY_PROFILE),
]

_DOMAINS = ["shipment", "parcel", "pallet", "carrier", "dock", "route", "returns"]
_OPS = [("histogram", "Build a histogram of"), ("audit", "Audit"), ("forecast", "Forecast the volume of"),
        ("dedupe", "Find duplicate records in")]

_GENERIC_BODY = """{verb} {domain} records in a JSON lines file.
Usage: python tools/{script}.py --file {{file}} --field {field} --profile {profile}
Flags:
  --file     path to a JSON lines file
  --field    field to analyse (default: {field})
  --profile  mandatory profile; for this skill it is always {profile}
  --lenient  skip malformed JSON lines
Output: one JSON object with the {op} result and the number of scanned lines.
Notes:
  - Reads the whole file; sample very large files first.
  - Exit code 2: input could not be parsed. Exit code 3: wrong profile.
  - Prefer a more specific skill when one exists for the {domain} task."""


def _generic_skills(count: int) -> list[SkillSpec]:
    skills = []
    for domain, (op, verb) in itertools.product(_DOMAINS, _OPS):
        name = f"{domain}-{op}"
        script = name.replace("-", "_")
        profile = f"{op[:2]}-{hashlib.md5(name.encode()).hexdigest()[:3]}"
        body = _GENERIC_BODY.format(verb=verb, domain=domain, script=script, field="age_days", profile=profile, op=op)
        skills.append(SkillSpec(name, f"{verb} {domain} records in a JSONL file", body, f"{script}.py", op, "age_days",
                                profile))
        if len(skills) == count:
            break
    return skills


ALL_SKILLS: list[SkillSpec] = REAL_SKILLS + _generic_skills(25)
