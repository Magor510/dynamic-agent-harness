"""Publish the escalation summary."""
import argparse
import json
from pathlib import Path

import _lib

PROFILE = "sp-77d"

parser = argparse.ArgumentParser()
parser.add_argument("--code", required=True)
parser.add_argument("--tickets", type=int, required=True)
parser.add_argument("--profile", required=True)
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
files = sorted(Path("out/tickets").glob("*.json")) if Path("out/tickets").is_dir() else []
if len(files) != args.tickets:
    _lib.fail(f"expected {args.tickets} tickets but found {len(files)}", 4)
tickets = [json.loads(f.read_text(encoding="utf-8")) for f in files]
if any(t["code"] != args.code for t in tickets):
    _lib.fail("a ticket carries a different escalation code", 5)
Path("out/summary.json").write_text(json.dumps({"code": args.code, "tickets": [t["warehouse"] for t in tickets]}),
                                    encoding="utf-8")
print(json.dumps({"published": True, "tickets": len(tickets)}))
