---
name: release-publisher
description: Publish the release report once every service has an audit entry
---
Collects out/entries/*.json into out/report.json and publishes the release.
Usage: python tools/publish.py --release {release} --token {token} --profile rp-2b8
Flags:
  --release  release id from the manifest
  --token    deploy token from the deployment configuration
  --profile  mandatory audit profile; for this skill it is always rp-2b8
Output: published release=<id> entries=<n> flagged=<k>
Notes:
  - Exit code 3: wrong profile. Exit code 4: a service from the manifest has no entry. Exit code 5: invalid token.
  - Publish only after all audit entries are written.
