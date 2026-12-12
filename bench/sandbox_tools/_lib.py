"""Shared helpers of the synthetic sandbox CLI tools (copied into the sandbox as tools/_lib.py)."""
import argparse
import csv
import math
import sys


def fail(message, code):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(code)


def check_profile(profile, expected):
    if profile != expected:
        fail(f"unknown profile '{profile}'", 3)


def read_column(path, column, skip_bad):
    values, skipped = [], 0
    try:
        handle = open(path, newline="", encoding="utf-8")
    except OSError:
        fail(f"cannot open {path}", 2)
    with handle:
        reader = csv.DictReader(handle)
        if column not in (reader.fieldnames or []):
            fail(f"column '{column}' not found; columns: {', '.join(reader.fieldnames or [])}", 2)
        for number, row in enumerate(reader, start=2):
            try:
                values.append(float(row[column]))
            except (TypeError, ValueError):
                if skip_bad:
                    skipped += 1
                    continue
                fail(f"bad row at line {number}: {row[column]!r} is not a number "
                     "(use --skip-bad to ignore malformed rows)", 2)
    return values, skipped


def nearest_rank(values, pct):
    ordered = sorted(values)
    return ordered[max(1, math.ceil(pct / 100 * len(ordered))) - 1]


def run_generic(op, default_column, profile):
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--column", default=default_column)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--skip-bad", action="store_true")
    args = parser.parse_args()
    check_profile(args.profile, profile)
    values, skipped = read_column(args.input, args.column, args.skip_bad)
    if not values:
        fail("no usable rows", 2)
    mean = sum(values) / len(values)
    if op == "percentile":
        result = nearest_rank(values, 95)
    elif op == "histogram":
        result = sum(1 for v in values if v > mean)
    elif op == "trend":
        n = len(values)
        mid = (n - 1) / 2
        denominator = sum((i - mid) ** 2 for i in range(n)) or 1
        result = sum((i - mid) * (v - mean) for i, v in enumerate(values)) / denominator
    else:  # outliers
        sigma = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
        result = sum(1 for v in values if sigma and abs(v - mean) > 2 * sigma)
    print(f"input={args.input} {op}={result:.1f} rows={len(values)} skipped={skipped}")
