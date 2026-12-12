"""Single source of truth for the synthetic benchmark skills (3 task-relevant + 25 generated distractors)."""
from __future__ import annotations

import hashlib
import itertools
from dataclasses import dataclass


@dataclass(frozen=True)
class SkillSpec:
    name: str
    description: str
    body: str
    script: str  # file name under tools/ in the sandbox
    op: str = ""  # operation of generated (distractor) tools; empty for the three real ones
    column: str = ""
    profile: str = ""


LATENCY_PROFILE, AUDIT_PROFILE, PUBLISH_PROFILE = "lp-7c1", "ae-91d", "rp-2b8"

REAL_SKILLS = [
    SkillSpec(
        "latency-percentile",
        "Compute a latency percentile (p50/p95/p99) from a service metrics CSV",
        f"""Computes a percentile of the latency_ms column of a metrics CSV file.
Usage: python tools/latency_percentile.py --input {{csv}} --pct {{pct}} --profile {LATENCY_PROFILE}
Flags:
  --input     path to the CSV file (header row required)
  --pct       percentile to compute, an integer from 1 to 99
  --profile   mandatory audit profile; for this skill it is always {LATENCY_PROFILE}
  --skip-bad  skip malformed rows instead of failing (use it only after a "bad row" error)
Output: input=<csv> p<pct>=<value> rows=<n> skipped=<k>, followed by a short bucket table.
Notes:
  - Exit code 2: a row could not be parsed. Exit code 3: wrong profile.
  - Percentiles use the nearest-rank method; values are in milliseconds.""",
        "latency_percentile.py", profile=LATENCY_PROFILE),
    SkillSpec(
        "audit-entry-writer",
        "Write the audit entry of one service and decide whether it is flagged",
        f"""Writes out/entries/<service>.json for one service and decides whether the service is flagged.
Usage: python tools/audit_entry.py --service {{service}} --owner {{owner}} --p95 {{p95}} --threshold {{threshold}} --release {{release}} --profile {AUDIT_PROFILE}
Flags:
  --service    service name from the manifest
  --owner      owner id of the service (OWN-<digits>)
  --p95        measured p95 latency in milliseconds
  --threshold  latency threshold in milliseconds from the release policy
  --release    release id from the manifest
  --profile    mandatory audit profile; for this skill it is always {AUDIT_PROFILE}
Output: wrote out/entries/<service>.json flagged=<yes|no>
Notes:
  - A service is flagged only when p95 is strictly greater than the threshold.
  - Writing the same service twice overwrites the previous entry.""",
        "audit_entry.py", profile=AUDIT_PROFILE),
    SkillSpec(
        "release-publisher",
        "Publish the release report once every service has an audit entry",
        f"""Collects out/entries/*.json into out/report.json and publishes the release.
Usage: python tools/publish.py --release {{release}} --token {{token}} --profile {PUBLISH_PROFILE}
Flags:
  --release  release id from the manifest
  --token    deploy token from the deployment configuration
  --profile  mandatory audit profile; for this skill it is always {PUBLISH_PROFILE}
Output: published release=<id> entries=<n> flagged=<k>
Notes:
  - Exit code 3: wrong profile. Exit code 4: a service from the manifest has no entry. Exit code 5: invalid token.
  - Publish only after all audit entries are written.""",
        "publish.py", profile=PUBLISH_PROFILE),
]

_DOMAINS = ["latency", "error-rate", "throughput", "memory", "cpu", "disk", "queue-depth"]
_OPS = [("percentile", "Compute a percentile of"), ("histogram", "Build a histogram of"),
        ("trend", "Fit a linear trend to"), ("outliers", "List outliers in")]

_GENERIC_BODY = """{verb} the {column} column of a metrics CSV file.
Usage: python tools/{script}.py --input {{csv}} --column {column} --profile {profile}
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: {column})
  --profile   mandatory audit profile; for this skill it is always {profile}
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> {op}=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for {domain} questions that a more specific skill already covers."""


def _generic_skills(count: int) -> list[SkillSpec]:
    real_names = {s.name for s in REAL_SKILLS}
    skills = []
    for domain, (op, verb) in itertools.product(_DOMAINS, _OPS):
        name = f"{domain}-{op}"
        if name in real_names:
            continue
        column = domain.replace("-", "_")
        script = name.replace("-", "_")
        profile = f"{op[:2]}-{hashlib.md5(name.encode()).hexdigest()[:3]}"
        body = _GENERIC_BODY.format(verb=verb, column=column, script=script, profile=profile, op=op, domain=domain)
        skills.append(SkillSpec(name, f"{verb} {domain} metrics from a CSV file", body, f"{script}.py",
                                op, column, profile))
        if len(skills) == count:
            break
    return skills


ALL_SKILLS: list[SkillSpec] = REAL_SKILLS + _generic_skills(25)
