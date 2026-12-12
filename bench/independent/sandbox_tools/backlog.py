"""Count overdue pending shipments of one warehouse file."""
import argparse
import json
import re

import _lib

PROFILE = "sb-4f2"

parser = argparse.ArgumentParser()
parser.add_argument("--file", required=True)
parser.add_argument("--older-than", type=int, required=True)
parser.add_argument("--profile", required=True)
parser.add_argument("--lenient", action="store_true")
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
records, skipped = _lib.read_records(args.file, args.lenient)
backlog = sum(1 for r in records if r.get("status") == "pending" and r.get("age_days", 0) > args.older_than)
warehouse = re.search(r"(W\d+)\.jsonl$", args.file)
print(json.dumps({"warehouse": warehouse.group(1) if warehouse else args.file, "backlog": backlog,
                  "scanned": len(records), "skipped": skipped}))
by_age = {}
for r in records:
    if r.get("status") == "pending":
        bucket = min(r.get("age_days", 0) // 10, 4)
        by_age[bucket] = by_age.get(bucket, 0) + 1
for bucket in sorted(by_age):
    print(f"  pending shipments aged {bucket * 10}+ days: {by_age[bucket]}")
