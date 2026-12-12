---
name: audit-entry-writer
description: Write the audit entry of one service and decide whether it is flagged
---
Writes out/entries/<service>.json for one service and decides whether the service is flagged.
Usage: python tools/audit_entry.py --service {service} --owner {owner} --p95 {p95} --threshold {threshold} --release {release} --profile ae-91d
Flags:
  --service    service name from the manifest
  --owner      owner id of the service (OWN-<digits>)
  --p95        measured p95 latency in milliseconds
  --threshold  latency threshold in milliseconds from the release policy
  --release    release id from the manifest
  --profile    mandatory audit profile; for this skill it is always ae-91d
Output: wrote out/entries/<service>.json flagged=<yes|no>
Notes:
  - A service is flagged only when p95 is strictly greater than the threshold.
  - Writing the same service twice overwrites the previous entry.
