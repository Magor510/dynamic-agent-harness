---
name: latency-percentile
description: Compute a latency percentile (p50/p95/p99) from a service metrics CSV
---
Computes a percentile of the latency_ms column of a metrics CSV file.
Usage: python tools/latency_percentile.py --input {csv} --pct {pct} --profile lp-7c1
Flags:
  --input     path to the CSV file (header row required)
  --pct       percentile to compute, an integer from 1 to 99
  --profile   mandatory audit profile; for this skill it is always lp-7c1
  --skip-bad  skip malformed rows instead of failing (use it only after a "bad row" error)
Output: input=<csv> p<pct>=<value> rows=<n> skipped=<k>, followed by a short bucket table.
Notes:
  - Exit code 2: a row could not be parsed. Exit code 3: wrong profile.
  - Percentiles use the nearest-rank method; values are in milliseconds.
