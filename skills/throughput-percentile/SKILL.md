---
name: throughput-percentile
description: Compute a percentile of throughput metrics from a CSV file
---
Compute a percentile of the throughput column of a metrics CSV file.
Usage: python tools/throughput_percentile.py --input {csv} --column throughput --profile pe-fb4
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: throughput)
  --profile   mandatory audit profile; for this skill it is always pe-fb4
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> percentile=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for throughput questions that a more specific skill already covers.
