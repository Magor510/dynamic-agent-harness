"""Write the audit entry of one service."""
import argparse
import json
from pathlib import Path

import _lib

PROFILE = "ae-91d"

parser = argparse.ArgumentParser()
parser.add_argument("--service", required=True)
parser.add_argument("--owner", required=True)
parser.add_argument("--p95", type=float, required=True)
parser.add_argument("--threshold", type=float, required=True)
parser.add_argument("--release", required=True)
parser.add_argument("--profile", required=True)
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
flagged = args.p95 > args.threshold
entry = {"service": args.service, "owner": args.owner, "p95": args.p95, "threshold": args.threshold,
         "release": args.release, "flagged": flagged}
target = Path("out") / "entries" / f"{args.service}.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(entry, indent=2), encoding="utf-8")
print(f"wrote out/entries/{args.service}.json flagged={'yes' if flagged else 'no'}")
