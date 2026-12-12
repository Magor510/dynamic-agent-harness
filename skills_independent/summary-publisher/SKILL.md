---
name: summary-publisher
description: Publish the escalation summary once all tickets exist
---
Collects out/tickets/*.json into out/summary.json.
Usage: python tools/publish_summary.py --code {code} --tickets {tickets} --profile sp-77d
Flags:
  --code     escalation code of the current quarter
  --tickets  the number of tickets that were created
  --profile  mandatory profile; for this skill it is always sp-77d
Output: one JSON object with the published flag and the ticket count.
Notes:
  - Exit code 4: the number of ticket files differs from --tickets.
