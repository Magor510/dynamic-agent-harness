---
name: returns-histogram
description: Build a histogram of returns records in a JSONL file
---
Build a histogram of returns records in a JSON lines file.
Usage: python tools/returns_histogram.py --file {file} --field age_days --profile hi-a26
Flags:
  --file     path to a JSON lines file
  --field    field to analyse (default: age_days)
  --profile  mandatory profile; for this skill it is always hi-a26
  --lenient  skip malformed JSON lines
Output: one JSON object with the histogram result and the number of scanned lines.
Notes:
  - Reads the whole file; sample very large files first.
  - Exit code 2: input could not be parsed. Exit code 3: wrong profile.
  - Prefer a more specific skill when one exists for the returns task.
