---
name: throughput-trend
description: Fit a linear trend to throughput metrics from a CSV file
---
Fit a linear trend to the throughput column of a metrics CSV file.
Usage: python tools/throughput_trend.py --input {csv} --column throughput --profile tr-544
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: throughput)
  --profile   mandatory audit profile; for this skill it is always tr-544
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> trend=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for throughput questions that a more specific skill already covers.
