"""Context-driven mock LLM engine shared by all benchmark scenarios.

Every decision is derived ONLY from the `messages` passed to `chat()`: facts are read from tool outputs or from the
`## Facts` section of a compaction summary; progress is read from executed commands; skill usage is read from skill
bodies present in the context. The engine keeps no list of correct actions and no memory of earlier facts. Its only
instance state is a counter for unique tool-call ids and the configured context window. A scenario supplies a
`Policy`: a stateless procedure that maps a `ContextView` to the next actions.

If a fact a policy needs is not in the context it cannot continue and says so (a failed run). If a skill body is not
in the context it loads the skill (the designed recovery path).

Simplifications versus a real model: commands inside summary step lines are used as progress evidence but never as a
source of fact values; each policy is a fixed multi-phase procedure.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from harness.llm import LLMContextOverflow, LLMResponse
from harness.tokens import count_request_tokens

SUMMARY_PREFIX = "[CONTEXT SUMMARY]"
_BLOCK = re.compile(r"^### Skill: (\S+)\n(.*?)(?=^### Skill: |\Z)", re.S | re.M)
_CATALOG_LINE = re.compile(r"^- ([a-z0-9-]+): (.+)$", re.M)
_STEP = re.compile(r"bash: (.*?) -> exit (-?\d+)(?: \| (.*))?$")

Action = tuple[str, dict]
Decision = tuple[str, list[Action]]


@dataclass
class Event:
    command: str
    exit_code: int | None
    detail: str


class ContextView:
    """Everything a policy is allowed to know, extracted from the current messages."""

    def __init__(self, messages: list[dict]) -> None:
        system, self.task = str(messages[0]["content"]), str(messages[1]["content"])
        self.events: list[Event] = []
        self.skill_index: dict[str, str] = {}
        self.bodies: dict[str, str] = {}
        self._index_system_prompt(system)
        facts: list[str] = []
        calls: dict[str, tuple[str, dict]] = {}
        for message in messages[2:]:
            role, content = message.get("role"), str(message.get("content") or "")
            if role == "assistant":
                for call in message.get("tool_calls") or []:
                    function = call["function"]
                    calls[call["id"]] = (function["name"], self._load_json(function["arguments"]))
            elif role == "tool":
                name, arguments = calls.get(message.get("tool_call_id"), ("?", {}))
                if name == "bash":
                    match = re.match(r"Exit code: (-?\d+)", content)
                    exit_code = int(match.group(1)) if match else None
                    self.events.append(Event(arguments.get("command", ""), exit_code, content))
                    facts.append(content)
                elif name == "load_skill":
                    self._index_blocks(content)
            elif role == "user" and content.startswith(SUMMARY_PREFIX):
                self._read_summary(content, facts)
        self.fact_text = "\n".join(facts)

    @staticmethod
    def _load_json(raw: str) -> dict:
        try:
            parsed = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _index_system_prompt(self, system: str) -> None:
        for name, description in _CATALOG_LINE.findall(system):
            self.skill_index[name] = description
        self._index_blocks(system)

    def _index_blocks(self, text: str) -> None:
        for name, body in _BLOCK.findall(text):
            self.bodies[name] = body
            description = re.search(r"^Description: (.+)$", body, re.M)
            if description:
                self.skill_index[name] = description.group(1)

    def _read_summary(self, content: str, facts: list[str]) -> None:
        section = ""
        for line in content.splitlines():
            if line.startswith("## "):
                section = line[3:].strip()
            elif line.startswith("- ") and section == "Facts":
                facts.append(line[2:])
            elif line.startswith("- ") and section == "Steps":
                match = _STEP.match(line[2:])
                if match:
                    self.events.append(Event(match.group(1), int(match.group(2)), match.group(3) or ""))

    # --- progress evidence -------------------------------------------------------------------
    def succeeded(self, command_pattern: str) -> bool:
        return any(e.exit_code == 0 and re.search(command_pattern, e.command) for e in self.events)

    def failures(self, command_pattern: str) -> list[Event]:
        return [e for e in self.events if e.exit_code != 0 and re.search(command_pattern, e.command)]

    # --- facts -------------------------------------------------------------------------------
    def find(self, pattern: str) -> str | None:
        match = re.search(pattern, self.fact_text, re.M)
        return match.group(1) if match else None

    def find_all(self, pattern: str) -> list:
        return list(dict.fromkeys(re.findall(pattern, self.fact_text, re.M)))

    def usage(self, skill: str) -> str | None:
        body = self.bodies.get(skill)
        match = re.search(r"^Usage: (.+)$", body or "", re.M)
        return match.group(1) if match else None


class Policy:
    """A scenario's stateless decision procedure. Subclasses implement `decide`."""

    def __init__(self, max_parallel: int = 2) -> None:
        self.max_parallel = max_parallel

    def decide(self, view: ContextView, tool_names: set[str]) -> Decision:
        raise NotImplementedError

    @staticmethod
    def give_up(missing: list[str]) -> Decision:
        return "I cannot continue: this information is no longer available in my context: " + ", ".join(missing) + ".", []

    @staticmethod
    def shell(command: str) -> Action:
        return "bash", {"command": command}

    def skill_command(self, view: ContextView, tool_names: set[str], keywords: tuple[str, ...], values: dict,
                      note: str, done_pattern: str, retry_flag: str = "") -> Decision:
        """A load_skill call when the skill body is missing from the context, else the command from its usage line."""
        if len(view.failures(done_pattern)) >= 3:
            return self.give_up(["a working way to run this step (it keeps failing)"])
        skill = next((n for n in sorted(view.skill_index)
                      if all(k in f"{n} {view.skill_index[n]}".lower() for k in keywords)), None)
        if skill is None:
            return self.give_up([f"a skill for {' '.join(keywords)}"])
        usage = view.usage(skill)
        if usage is None:
            if "load_skill" not in tool_names:
                return self.give_up([f"instructions of skill {skill}"])
            return f"Loading skill {skill}.", [("load_skill", {"name": skill})]
        try:
            command = re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]), usage)
        except KeyError:
            return self.give_up(["a value required by the skill usage"])
        if retry_flag and retry_flag in view.bodies.get(skill, ""):
            command += f" {retry_flag}"
        return note, [self.shell(command)]

    def batch(self, steps: list[Decision]) -> Decision | None:
        """Merge per-item decisions into one assistant turn (parallel calls). A give-up wins; skill loads collapse."""
        if not steps:
            return None
        for step in steps:
            if not step[1]:
                return step
        actions = [action for _, step_actions in steps for action in step_actions]
        if all(a[0] == "load_skill" for a in actions):
            actions = actions[:1]
        return " ".join(note for note, _ in steps), actions


class MockLLM:
    def __init__(self, context_limit: int, policy: Policy | None = None) -> None:
        if policy is None:
            from bench.release_policy import ReleaseAuditPolicy
            policy = ReleaseAuditPolicy()
        self.context_limit = context_limit
        self.policy = policy
        self._call_counter = 0

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        if count_request_tokens(messages, tools) > self.context_limit:
            raise LLMContextOverflow("mock: request exceeds the simulated context window")
        view = ContextView(messages)
        content, actions = self.policy.decide(view, {t["function"]["name"] for t in tools})
        return LLMResponse(content, [self._tool_call(name, arguments) for name, arguments in actions])

    def _tool_call(self, name: str, arguments: dict) -> dict:
        self._call_counter += 1
        return {"id": f"call_{self._call_counter:04d}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)}}
