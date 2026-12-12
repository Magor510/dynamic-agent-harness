---
name: disk-histogram
description: Build a histogram of disk metrics from a CSV file
---
Build a histogram of the disk column of a metrics CSV file.
Usage: python tools/disk_histogram.py --input {csv} --column disk --profile hi-cb8
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: disk)
  --profile   mandatory audit profile; for this skill it is always hi-cb8
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> histogram=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for disk questions that a more specific skill already covers.
