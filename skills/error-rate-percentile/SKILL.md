---
name: error-rate-percentile
description: Compute a percentile of error-rate metrics from a CSV file
---
Compute a percentile of the error_rate column of a metrics CSV file.
Usage: python tools/error_rate_percentile.py --input {csv} --column error_rate --profile pe-d85
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: error_rate)
  --profile   mandatory audit profile; for this skill it is always pe-d85
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> percentile=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for error-rate questions that a more specific skill already covers.
