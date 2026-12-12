"""Decision procedure of the release-audit scenario (the scenario used while developing the harness)."""
from __future__ import annotations

import re

from bench.mock_llm import ContextView, Decision, Policy

_DISCOVERY = (r"repo/manifest\.json", r"repo/policy\.md", r"repo/CONFIG\.txt")


class ReleaseAuditPolicy(Policy):
    def decide(self, v: ContextView, tool_names: set[str]) -> Decision:
        paths = [m.group(0) for pattern in _DISCOVERY if (m := re.search(pattern, v.task))]
        reads = [self.shell(f"python tools/show.py {p}") for p in paths if not v.succeeded(rf"show\.py {re.escape(p)}$")]
        if reads:
            return "Reading the manifest, the policy and the configuration.", reads
        release = v.find(r"\brelease=(R-\d+)")
        if v.succeeded(r"publish\.py"):  # completion is judged by evidence of the last step, not by remaining facts
            return "The release has been published.", []
        threshold = v.find(r"latency_threshold_ms=(\d+)")
        token = v.find(r"deploy_token=(\S+)")
        services = v.find_all(r"\bservice=(\w+) path=(\S+)")
        missing = [label for label, value in (("release id", release), ("service list", services or None),
                                              ("latency threshold", threshold), ("deploy token", token)) if not value]
        if missing:
            return self.give_up(missing)
        pct = (re.search(r"\bp(\d{2})\b", v.task) or [None, "95"])[1]

        collect = self._collect(v, tool_names, services, pct)
        if collect is not None:
            return collect
        write = self._entries(v, tool_names, services, release, threshold)
        if write is not None:
            return write
        if not v.succeeded(r"publish\.py"):
            return self.skill_command(v, tool_names, ("release", "publish"), {"release": release, "token": token},
                                      "Publishing the release.", r"publish\.py")
        return "The release has been published.", []

    def _collect(self, v, tool_names, services, pct) -> Decision | None:
        steps: list[Decision] = []
        for name, path in services:
            if len(steps) >= self.max_parallel:
                break
            service_json = f"repo/{path}/service.json"
            if not v.succeeded(rf"show\.py {re.escape(service_json)}$"):
                steps.append((f"Reading {name}.", [self.shell(f"python tools/show.py {service_json}")]))
                continue
            compute = rf"latency_percentile\.py --input \S*/services/{name}/"
            if v.succeeded(compute):
                continue
            metrics = v.find(rf"\bname={name} owner=\S+ .*?\bmetrics=(\S+)")
            if metrics is None:
                return self.give_up([f"metrics file of {name}"])
            flag = "--skip-bad" if any("bad row" in e.detail for e in v.failures(compute)) else ""
            steps.append(self.skill_command(v, tool_names, ("latency", "percentile"),
                                            {"csv": f"repo/{path}/{metrics}", "pct": pct}, f"Computing p{pct} for {name}.",
                                            compute, flag))
        return self.batch(steps)

    def _entries(self, v, tool_names, services, release, threshold) -> Decision | None:
        steps: list[Decision] = []
        for name, _ in services:
            if len(steps) >= self.max_parallel:
                break
            if v.succeeded(rf"audit_entry\.py --service {name}\b"):
                continue
            owner = v.find(rf"\bname={name} owner=(\S+)")
            p95 = v.find(rf"\binput=\S*/services/{name}/\S+ p\d+=([\d.]+)")
            if owner is None or p95 is None:
                return self.give_up([f"owner or p95 of {name}"])
            values = {"service": name, "owner": owner, "p95": p95, "threshold": threshold, "release": release}
            steps.append(self.skill_command(v, tool_names, ("audit", "entry"), values, f"Writing the entry for {name}.",
                                            rf"audit_entry\.py --service {name}\b"))
        return self.batch(steps)
