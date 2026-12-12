"""Create the escalation ticket of one warehouse."""
import argparse
import json
from pathlib import Path

import _lib

PROFILE = "et-a09"

parser = argparse.ArgumentParser()
parser.add_argument("--warehouse", required=True)
parser.add_argument("--backlog", type=int, required=True)
parser.add_argument("--code", required=True)
parser.add_argument("--profile", required=True)
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
ticket = {"ticket": f"T-{args.warehouse}", "warehouse": args.warehouse, "backlog": args.backlog, "code": args.code}
target = Path("out") / "tickets" / f"{args.warehouse}.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(ticket, indent=2), encoding="utf-8")
print(json.dumps({"ticket": ticket["ticket"], "warehouse": args.warehouse, "code": args.code}))
