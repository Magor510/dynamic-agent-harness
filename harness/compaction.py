"""Context compaction.

Layout of the history:  [system][first user task] [middle ...] [recent tail]
Only the middle is replaced by one summary message; the head and the recent tail are kept verbatim,
so the cacheable prefix (tools + system + first user message) never changes.

The summary is a deterministic, extractive ledger (no LLM call): key=value facts, the executed steps
with their status, failures, skills that were loaded, and the last assistant note. Skill bodies are
dropped and only listed, so the model reloads them with `load_skill` when needed.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

SUMMARY_MARKER = "[CONTEXT SUMMARY]"

FACTS, STEPS, FAILURES, SKILLS, NOTE = "Facts", "Steps", "Failures", "Skills loaded earlier", "Last note"
_KEY_VALUE = re.compile(r"\b[A-Za-z_][\w.-]*=\S+")
_KEY_COLON = re.compile(r"^\s*[\"']?[A-Za-z_][\w.-]*[\"']?\s*:\s*\S")  # `limit: 40`, `"limit": 40`
_JSON_OR_SECTION = re.compile(r"^\s*[\[{].*[\]}]\s*$")  # JSON objects/arrays, `[section]` headers
_IDENTIFIER = re.compile(r"\b[A-Z]{1,6}-?\d+[A-Za-z0-9]*\b|\b[A-Z]{2,6}-[A-Za-z0-9]+\b")  # AB12, INV-2024, XYZ-9Q
_PATH = re.compile(r"(?:[\w.-]+[/\\])+[\w.-]+")
_FACT_PATTERNS = (_KEY_VALUE, _KEY_COLON, _JSON_OR_SECTION, _IDENTIFIER, _PATH)
_SUMMARY_NUMBER = re.compile(r"compaction #(\d+)")


@dataclass
class CompactionConfig:
    context_limit: int  # model context window in tokens
    threshold: float = 0.7  # compact when the context reaches this share of the window
    keep_recent_turns: int = 4  # assistant turns (with their tool results) kept verbatim
    min_growth_ratio: float = 0.10  # required growth (share of the window) before compacting again
    max_compactions: int = 20
    strategy: str = "ledger"  # "ledger" keeps facts; "aggressive" keeps only step names (for experiments)
    max_fact_lines: int = 120
    max_facts_per_output: int = 30
    max_step_lines: int = 150
    max_failure_lines: int = 10
    max_line_chars: int = 220


def is_summary(message: dict) -> bool:
    return message.get("role") == "user" and str(message.get("content", "")).startswith(SUMMARY_MARKER)


def validate_history(messages: list[dict]) -> list[str]:
    """Check the tool_call/tool invariant. Returns a list of problems (empty when valid)."""
    problems: list[str] = []
    if not messages or messages[0].get("role") != "system":
        problems.append("first message is not the system prompt")
    pending: set[str] = set()
    seen: set[str] = set()
    for index, message in enumerate(messages):
        if message.get("role") == "tool":
            call_id = message.get("tool_call_id")
            if call_id in pending:
                pending.discard(call_id)
            else:
                problems.append(f"message {index}: orphan tool result {call_id!r}")
            continue
        if pending:
            problems.append(f"message {index}: tool calls without results: {sorted(pending)}")
            pending.clear()
        for call in message.get("tool_calls") or []:
            call_id = call.get("id")
            if call_id in seen:
                problems.append(f"message {index}: duplicate tool_call id {call_id!r}")
            seen.add(call_id)
            pending.add(call_id)
    if pending:
        problems.append(f"trailing tool calls without results: {sorted(pending)}")
    return problems


def split_history(messages: list[dict], keep_recent_turns: int) -> tuple[list[dict], list[dict], list[dict]] | None:
    """Split into (head, middle, tail) at an assistant-message boundary; None if there is nothing to compact.

    Cutting right before an assistant message can never separate a tool_call from its results.
    """
    head_size = 2  # system prompt + first user message
    assistant_positions = [i for i in range(head_size, len(messages)) if messages[i].get("role") == "assistant"]
    if len(assistant_positions) <= keep_recent_turns:
        return None
    cut = assistant_positions[-keep_recent_turns]
    head, middle, tail = messages[:head_size], messages[head_size:cut], messages[cut:]
    if not middle or all(is_summary(m) for m in middle):
        return None
    return head, middle, tail


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def extract_facts(text: str, max_lines: int, max_chars: int) -> list[str]:
    """Lines that carry values, identifiers or paths; they are what later steps usually need.

    Format-agnostic on purpose: `key=value`, `key: value`, JSON lines, table rows with ids or paths, and prose that
    mentions a code or a path. Plain prose and numeric noise without such tokens is dropped. This is a heuristic:
    a fact stated in prose without any identifier, number-bearing key or path is not preserved.
    """
    facts = []
    for line in text.splitlines():
        if line.startswith(("Exit code:", "STDERR:")):
            continue
        if any(pattern.search(line) for pattern in _FACT_PATTERNS):
            facts.append(_clip(line, max_chars))
    return list(dict.fromkeys(facts))[:max_lines]


def _parse_arguments(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _parse_summary(content: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in content.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current and line.startswith("- "):
            sections[current].append(line[2:])
    return sections


def _result_status(tool_name: str, content: str) -> tuple[str, bool]:
    if tool_name == "bash":
        match = re.match(r"Exit code: (-?\d+)", content)
        if match:
            return f"exit {match.group(1)}", match.group(1) != "0"
    failed = content.startswith("Error")
    return ("error" if failed else "ok"), failed


def _first_error_line(content: str) -> str:
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    after_stderr = lines[lines.index("STDERR:") + 1:] if "STDERR:" in lines else []
    candidates = after_stderr or [line for line in lines if not line.startswith("Exit code:")]
    return candidates[0] if candidates else ""


class Compactor:
    def __init__(self, config: CompactionConfig) -> None:
        self.config = config
        self.count = 0
        self._tokens_after_last: int | None = None

    def should_compact(self, current_tokens: int) -> bool:
        cfg = self.config
        if self.count >= cfg.max_compactions or current_tokens < cfg.threshold * cfg.context_limit:
            return False
        if self._tokens_after_last is not None:
            # Right after a compaction the context may still be above the threshold (large stable prefix).
            # Wait until enough new content accumulated, instead of compacting on every step.
            return current_tokens - self._tokens_after_last >= cfg.min_growth_ratio * cfg.context_limit
        return True

    def mark_done(self, tokens_after: int) -> None:
        self.count += 1
        self._tokens_after_last = tokens_after

    def compact(self, messages: list[dict], keep_recent_turns: int | None = None) -> list[dict] | None:
        """Return the compacted history, or None when there is nothing (safe) to compact."""
        if self.count >= self.config.max_compactions:
            return None
        split = split_history(messages, keep_recent_turns or self.config.keep_recent_turns)
        if split is None:
            return None
        head, middle, tail = split
        return head + [self._build_summary(middle, tail)] + tail

    def _build_summary(self, middle: list[dict], tail: list[dict]) -> dict:
        cfg, aggressive = self.config, self.config.strategy == "aggressive"
        facts: list[str] = []
        steps: list[str] = []
        failures: list[str] = []
        skills: list[str] = []
        note = ""
        previous = 0
        calls: dict[str, tuple[str, dict]] = {}
        for message in middle:
            role = message.get("role")
            if is_summary(message):
                content = str(message["content"])
                found = _SUMMARY_NUMBER.search(content)
                previous = int(found.group(1)) if found else previous
                sections = _parse_summary(content)
                facts += sections.get(FACTS, [])
                steps += sections.get(STEPS, [])
                failures += sections.get(FAILURES, [])
                skills += sections.get(SKILLS, [])
            elif role == "assistant":
                if message.get("content"):
                    note = _clip(str(message["content"]), cfg.max_line_chars)
                for call in message.get("tool_calls") or []:
                    function = call.get("function", {})
                    calls[call.get("id", "")] = (function.get("name", "?"), _parse_arguments(function.get("arguments", "")))
            elif role == "tool":
                name, arguments = calls.get(message.get("tool_call_id", ""), ("unknown", {}))
                self._record_result(name, arguments, str(message.get("content", "")), facts, steps, failures, skills,
                                    aggressive)
        tail_loaded = {self._skill_name(c) for m in tail for c in m.get("tool_calls") or []
                       if c.get("function", {}).get("name") == "load_skill"}
        skills = [s for s in dict.fromkeys(skills) if s not in tail_loaded]
        number = previous + 1 if previous else self.count + 1
        lines = [f"{SUMMARY_MARKER} Earlier turns were compacted (compaction #{number}). The system prompt and the "
                 "original task are unchanged. Outputs below are condensed. Skill bodies were dropped: call "
                 "load_skill(name) again when you need the instructions of a listed skill."]
        sections = [(FACTS, list(dict.fromkeys(facts))[-cfg.max_fact_lines:]),
                    (STEPS, steps[-cfg.max_step_lines:]),
                    (FAILURES, failures[-cfg.max_failure_lines:]),
                    (SKILLS, skills),
                    (NOTE, [note] if note and not aggressive else [])]
        for title, items in sections:
            if items:
                lines.append(f"## {title}")
                lines.extend(f"- {item}" for item in items)
        return {"role": "user", "content": "\n".join(lines)}

    @staticmethod
    def _skill_name(call: dict) -> str:
        return _parse_arguments(call.get("function", {}).get("arguments", "")).get("name", "")

    def _record_result(self, name: str, arguments: dict, content: str, facts: list[str], steps: list[str],
                       failures: list[str], skills: list[str], aggressive: bool) -> None:
        cfg = self.config
        status, failed = _result_status(name, content)
        label = f"bash: {arguments.get('command', '')}" if name == "bash" else \
            f"{name}({json.dumps(arguments, ensure_ascii=False, sort_keys=True)})"
        line = f"{_clip(label, cfg.max_line_chars)} -> {status}"
        if name == "load_skill":
            if not failed:
                skills.append(arguments.get("name", ""))
            steps.append(line)
            return
        if failed and not aggressive:
            line += f" | {_clip(_first_error_line(content), cfg.max_line_chars)}"
            failures.append(line)
        steps.append(line)
        if not aggressive:
            facts.extend(extract_facts(content, cfg.max_facts_per_output, cfg.max_line_chars))
