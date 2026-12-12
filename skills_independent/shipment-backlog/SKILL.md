---
name: shipment-backlog
description: Count overdue pending shipments in one warehouse JSONL file
---
Counts the pending shipments of one warehouse that are older than a number of days.
Usage: python tools/backlog.py --file {file} --older-than {days} --profile sb-4f2
Flags:
  --file        path to the warehouse shipments file (JSON lines)
  --older-than  age threshold in days; only shipments with a larger age_days are counted
  --profile     mandatory profile; for this skill it is always sb-4f2
  --lenient     skip malformed JSON lines instead of failing (use it only after an "invalid JSON" error)
Output: one JSON object per call, with the warehouse id, the backlog, the scanned and the skipped line counts.
Notes:
  - Exit code 2: a line could not be parsed. Exit code 3: wrong profile.
