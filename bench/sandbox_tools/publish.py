"""Publish the release report from the audit entries."""
import argparse
import json
from pathlib import Path

import _lib

PROFILE = "rp-2b8"

parser = argparse.ArgumentParser()
parser.add_argument("--release", required=True)
parser.add_argument("--token", required=True)
parser.add_argument("--profile", required=True)
args = parser.parse_args()

_lib.check_profile(args.profile, PROFILE)
manifest = json.loads(Path("repo/manifest.json").read_text(encoding="utf-8"))
names = [s["name"] for s in manifest["services"]]
entries_dir = Path("out/entries")
missing = [n for n in names if not (entries_dir / f"{n}.json").is_file()]
if missing:
    _lib.fail(f"missing entries: {','.join(missing)}", 4)
expected_token = next((line.split("=", 1)[1].strip() for line in
                       Path("repo/CONFIG.txt").read_text(encoding="utf-8").splitlines()
                       if line.startswith("deploy_token=")), "")
if args.token != expected_token:
    _lib.fail("invalid deploy token", 5)
entries = {n: json.loads((entries_dir / f"{n}.json").read_text(encoding="utf-8")) for n in names}
if any(e["release"] != args.release for e in entries.values()) or args.release != manifest["release"]:
    _lib.fail("release id mismatch", 6)
flagged = sorted(n for n, e in entries.items() if e["flagged"])
report = {"release": args.release, "services": {n: {"owner": e["owner"], "p95": e["p95"], "flagged": e["flagged"]}
                                                 for n, e in entries.items()}, "flagged": flagged}
Path("out/report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(f"published release={args.release} entries={len(entries)} flagged={len(flagged)}")
