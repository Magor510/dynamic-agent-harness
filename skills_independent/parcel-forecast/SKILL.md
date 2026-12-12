---
name: parcel-forecast
description: Forecast the volume of parcel records in a JSONL file
---
Forecast the volume of parcel records in a JSON lines file.
Usage: python tools/parcel_forecast.py --file {file} --field age_days --profile fo-187
Flags:
  --file     path to a JSON lines file
  --field    field to analyse (default: age_days)
  --profile  mandatory profile; for this skill it is always fo-187
  --lenient  skip malformed JSON lines
Output: one JSON object with the forecast result and the number of scanned lines.
Notes:
  - Reads the whole file; sample very large files first.
  - Exit code 2: input could not be parsed. Exit code 3: wrong profile.
  - Prefer a more specific skill when one exists for the parcel task.
