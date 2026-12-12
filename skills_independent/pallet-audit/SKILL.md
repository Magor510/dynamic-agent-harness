---
name: pallet-audit
description: Audit pallet records in a JSONL file
---
Audit pallet records in a JSON lines file.
Usage: python tools/pallet_audit.py --file {file} --field age_days --profile au-8cd
Flags:
  --file     path to a JSON lines file
  --field    field to analyse (default: age_days)
  --profile  mandatory profile; for this skill it is always au-8cd
  --lenient  skip malformed JSON lines
Output: one JSON object with the audit result and the number of scanned lines.
Notes:
  - Reads the whole file; sample very large files first.
  - Exit code 2: input could not be parsed. Exit code 3: wrong profile.
  - Prefer a more specific skill when one exists for the pallet task.
