---
name: latency-histogram
description: Build a histogram of latency metrics from a CSV file
---
Build a histogram of the latency column of a metrics CSV file.
Usage: python tools/latency_histogram.py --input {csv} --column latency --profile hi-8bd
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: latency)
  --profile   mandatory audit profile; for this skill it is always hi-8bd
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> histogram=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for latency questions that a more specific skill already covers.
