---
name: queue-depth-histogram
description: Build a histogram of queue-depth metrics from a CSV file
---
Build a histogram of the queue_depth column of a metrics CSV file.
Usage: python tools/queue_depth_histogram.py --input {csv} --column queue_depth --profile hi-796
Flags:
  --input     path to a CSV file with a header row
  --column    column to analyse (default: queue_depth)
  --profile   mandatory audit profile; for this skill it is always hi-796
  --skip-bad  skip malformed rows instead of failing
Output: input=<csv> histogram=<value> rows=<n> skipped=<k>
Notes:
  - The tool reads the whole file; sample very large files first.
  - Values are rounded to one decimal place.
  - Exit code 2: the input could not be parsed. Exit code 3: wrong profile.
  - Do not use this skill for queue-depth questions that a more specific skill already covers.
