"""Decision procedure of the independent warehouse-escalation scenario."""
from __future__ import annotations

import re

from bench.mock_llm import ContextView, Decision, Policy

_FILES = ("data/warehouses.csv", "ops.cfg", "RUNBOOK.txt")


class WarehousePolicy(Policy):
    def decide(self, v: ContextView, tool_names: set[str]) -> Decision:
        reads = [self.shell(f"python tools/view.py {p}") for p in _FILES
                 if p in v.task and not v.succeeded(rf"view\.py {re.escape(p)}$")]
        if reads:
            return "Reading the warehouse list, the limits and the runbook.", reads
        if v.succeeded(r"publish_summary\.py"):  # completion is judged by evidence of the last step
            return "The escalation summary has been published.", []
        warehouses = v.find_all(r"^(W\d+)\s+\S+\s+\S+\s+\d+\s+(\S+\.jsonl)\s*$")
        limit = v.find(r"^max_backlog:\s*(\d+)")
        days = v.find(r"^review_days:\s*(\d+)")
        code = v.find(r"\b(ESC-\w+)\b")
        missing = [label for label, value in (("warehouse list", warehouses or None), ("backlog limit", limit),
                                              ("review days", days), ("escalation code", code)) if not value]
        if missing:
            return self.give_up(missing)

        measure = self._measure(v, tool_names, warehouses, days)
        if measure is not None:
            return measure
        backlogs = {}
        for wid, _ in warehouses:
            value = v.find(rf'"warehouse": "{wid}", "backlog": (\d+)')
            if value is None:
                return self.give_up([f"backlog of {wid}"])
            backlogs[wid] = int(value)
        over = [wid for wid, _ in warehouses if backlogs[wid] > int(limit)]

        steps: list[Decision] = []
        for wid in over:
            if len(steps) >= self.max_parallel:
                break
            pattern = rf"ticket\.py --warehouse {wid}\b"
            if not v.succeeded(pattern):
                steps.append(self.skill_command(v, tool_names, ("create", "ticket"),
                                                {"warehouse": wid, "backlog": backlogs[wid], "code": code},
                                                f"Escalating {wid}.", pattern))
        tickets = self.batch(steps)
        if tickets is not None:
            return tickets
        if not v.succeeded(r"publish_summary\.py"):
            return self.skill_command(v, tool_names, ("publish", "summary"), {"code": code, "tickets": len(over)},
                                      "Publishing the escalation summary.", r"publish_summary\.py")
        return "The escalation summary has been published.", []

    def _measure(self, v, tool_names, warehouses, days) -> Decision | None:
        steps: list[Decision] = []
        for wid, path in warehouses:
            if len(steps) >= self.max_parallel:
                break
            pattern = rf"backlog\.py --file \S*/{wid}\.jsonl"
            if v.succeeded(pattern):
                continue
            flag = "--lenient" if any("invalid JSON" in e.detail for e in v.failures(pattern)) else ""
            steps.append(self.skill_command(v, tool_names, ("shipment", "backlog"), {"file": path, "days": days},
                                            f"Measuring the backlog of {wid}.", pattern, flag))
        return self.batch(steps)
