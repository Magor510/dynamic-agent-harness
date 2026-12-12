---
name: queue-depth-percentile
description: Compute a percentile of queue-depth metrics from a CSV file
---
Compute a percentile of the queue_depth column of a metrics CSV file.
Usage: python tools/queue_depth_percentile.py --input {csv} --column queue_depth --profile pe-56e
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: queue_depth)
  --profile   mandatory audit profile; for this skill it is always pe-56e
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> percentile=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for queue-depth questions that a more specific skill already covers.
