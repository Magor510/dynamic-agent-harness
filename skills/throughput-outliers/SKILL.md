---
name: throughput-outliers
description: List outliers in throughput metrics from a CSV file
---
List outliers in the throughput column of a metrics CSV file.
Usage: python tools/throughput_outliers.py --input {csv} --column throughput --profile ou-921
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: throughput)
  --profile   mandatory audit profile; for this skill it is always ou-921
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> outliers=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for throughput questions that a more specific skill already covers.
