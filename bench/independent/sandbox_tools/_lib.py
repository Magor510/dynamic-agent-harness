"""Shared helpers of the independent scenario's CLI tools (copied into the sandbox as tools/_lib.py)."""
import argparse
import json
import sys


def fail(message, code):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(code)


def check_profile(profile, expected):
    if profile != expected:
        fail(f"unknown profile '{profile}'", 3)


def read_records(path, lenient):
    records, skipped = [], 0
    try:
        handle = open(path, encoding="utf-8")
    except OSError:
        fail(f"cannot open {path}", 2)
    with handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                if lenient:
                    skipped += 1
                    continue
                fail(f"invalid JSON at line {number} (use --lenient to skip malformed lines)", 2)
    return records, skipped


def run_generic(op, default_field, profile):
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--field", default=default_field)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--lenient", action="store_true")
    args = parser.parse_args()
    check_profile(args.profile, profile)
    records, skipped = read_records(args.file, args.lenient)
    values = [r.get(args.field) for r in records]
    if op == "histogram":
        result = {v: values.count(v) for v in sorted(set(map(str, values)))}
    elif op == "dedupe":
        result = len(values) - len(set(map(str, values)))
    elif op == "forecast":
        numbers = [v for v in values if isinstance(v, (int, float))]
        result = round(sum(numbers) / len(numbers), 1) if numbers else 0
    else:
        result = sum(1 for v in values if v is None)
    print(json.dumps({"op": op, "result": result, "scanned": len(records), "skipped": skipped}))
