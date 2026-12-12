"""Compute a percentile of the latency_ms column."""
import argparse

import _lib

PROFILE = "lp-7c1"

parser = argparse.ArgumentParser()
parser.add_argument("--input", required=True)
parser.add_argument("--pct", type=int, required=True)
parser.add_argument("--profile", required=True)
parser.add_argument("--skip-bad", action="store_true")
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
if not 1 <= args.pct <= 99:
    _lib.fail("--pct must be between 1 and 99", 2)
values, skipped = _lib.read_column(args.input, "latency_ms", args.skip_bad)
if not values:
    _lib.fail("no usable rows", 2)
value = _lib.nearest_rank(values, args.pct)
print(f"input={args.input} p{args.pct}={value:.1f} rows={len(values)} skipped={skipped}")
top = max(values)
edges = [round(top * f) for f in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)]
low = -1
for edge in edges:
    print(f"  bucket up to {edge} ms: {sum(1 for v in values if low < v <= edge)}")
    low = edge
