"""The agent loop."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from harness.compaction import CompactionConfig, Compactor, validate_history
from harness.llm import LLMAuthError, LLMClient, LLMContextOverflow, LLMError, LLMResponse, Usage
from harness.metrics import MeteredLLM, RunMetrics
from harness.skills import SkillRegistry, make_skill_tools, render_eager_section, render_lazy_section
from harness.tokens import count_request_tokens, count_tokens, serialize_message
from harness.tools import HARNESS_ERROR, OK, Tool, ToolExecutor, ToolOutcome, make_bash_tool

log = logging.getLogger("harness.agent")

BASE_SYSTEM_PROMPT = """\
You are a coding agent. Your job is to help the user with programming tasks.

You have access to tools; the main one is `bash`, which executes shell commands and returns stdout/stderr.

Workflow:
1. Plan what needs to be done.
2. Use the tools to read files, run commands, write code, etc.
3. After gathering enough information or completing the task, give your final answer in natural language.
4. To finish, reply with a regular message (no tool call).

Be concise. Explain what you're doing before each command."""


@dataclass
class AgentConfig:
    skills_mode: str = "lazy"  # "lazy": catalog + load_skill; "eager": all skill bodies in the system prompt
    max_turns: int = 100
    max_harness_errors: int = 5  # consecutive harness-level failures before the run is aborted
    repeat_limit: int = 3  # an identical call that failed this many times in a row is no longer executed
    max_output_chars: int = 8000
    tool_timeout_s: float = 120
    compaction: CompactionConfig | None = None
    project_notes: str = ""
    verbose: bool = False


@dataclass
class RunResult:
    status: str  # finished | max_turns | harness_errors | auth_error | llm_error | context_overflow
    final_message: str
    messages: list[dict]
    metrics: RunMetrics
    detail: str = ""


class _Abort(Exception):
    def __init__(self, status: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def build_system_prompt(registry: SkillRegistry, config: AgentConfig) -> str:
    """Stable for the whole session: nothing in it depends on time, turn number or loaded skills."""
    sections = [BASE_SYSTEM_PROMPT]
    if config.project_notes:
        sections.append(config.project_notes)
    if config.skills_mode == "lazy":
        sections.append(render_lazy_section(registry))
    elif config.skills_mode == "eager":
        sections.append(render_eager_section(registry))
    else:
        raise ValueError(f"unknown skills_mode {config.skills_mode!r}")
    return "\n\n".join(sections)


def _normalize_tool_calls(tool_calls: list[dict]) -> list[dict]:
    """Keep only the fields the API needs, so history serialization is canonical and stable."""
    return [{"id": c["id"], "type": "function",
             "function": {"name": c["function"]["name"], "arguments": c["function"].get("arguments", "")}}
            for c in tool_calls]


def _skill_name(raw_arguments: str) -> str:
    try:
        return str(json.loads(raw_arguments).get("name", ""))
    except (json.JSONDecodeError, AttributeError):
        return ""


class Agent:
    def __init__(self, llm: LLMClient, workdir: Path, registry: SkillRegistry,
                 config: AgentConfig | None = None, metrics: RunMetrics | None = None) -> None:
        self.config = config or AgentConfig()
        self.registry = registry
        self.metrics = metrics or RunMetrics()
        self.llm = MeteredLLM(llm, self.metrics)
        tools: list[Tool] = [make_bash_tool(workdir, self.config.tool_timeout_s)]
        if self.config.skills_mode == "lazy":
            tools += make_skill_tools(registry)
        self.executor = ToolExecutor(tools, max_output_chars=self.config.max_output_chars)
        self.tools = self.executor.schemas()
        self.system_prompt = build_system_prompt(registry, self.config)
        self._last_failed: tuple[str, str] | None = None
        self._failed_in_a_row = 0

    def run(self, task: str | None = None, messages: list[dict] | None = None) -> RunResult:
        """Run on a fresh task, or continue from an existing history."""
        cfg = self.config
        if messages is None:
            messages = [{"role": "system", "content": self.system_prompt}, {"role": "user", "content": task or ""}]
        else:
            messages = list(messages)  # never mutate the caller's history
        compactor = Compactor(cfg.compaction) if cfg.compaction else None
        self._last_failed, self._failed_in_a_row = None, 0
        last_usage: Usage | None = None
        sent = len(messages)
        strikes = 0
        for turn in range(1, cfg.max_turns + 1):
            if compactor and compactor.should_compact(self._context_tokens(messages, last_usage, sent)):
                compacted = self._compact(compactor, messages)
                if compacted is not None:
                    messages, last_usage = compacted, None
            try:
                response, messages = self._call_llm(messages, compactor)
            except _Abort as abort:
                return RunResult(abort.status, "", messages, self.metrics, abort.detail)
            last_usage, sent = response.usage, len(messages)
            self._log(turn, response)
            if not response.tool_calls:
                messages.append({"role": "assistant", "content": response.content})
                return RunResult("finished", response.content, messages, self.metrics)
            messages.append({"role": "assistant", "content": response.content or None,
                             "tool_calls": _normalize_tool_calls(response.tool_calls)})
            for call in response.tool_calls:
                strikes = self._run_tool_call(call, messages, strikes)
            if strikes >= cfg.max_harness_errors:
                return RunResult("harness_errors", "", messages, self.metrics,
                                 f"{strikes} consecutive harness-level tool failures")
        return RunResult("max_turns", "", messages, self.metrics, f"stopped after {cfg.max_turns} turns")

    def _run_tool_call(self, call: dict, messages: list[dict], strikes: int) -> int:
        name, raw_arguments = call["function"]["name"], call["function"].get("arguments", "")
        outcome = self._execute_unless_repeating(name, raw_arguments)
        self.metrics.record_tool(outcome.status)
        if name == "load_skill" and outcome.status == OK:
            self.metrics.skills_loaded.append(_skill_name(raw_arguments))
        messages.append({"role": "tool", "tool_call_id": call["id"], "content": outcome.text})
        if self.config.verbose:
            print(f"   tool {name}({raw_arguments[:120]}) -> {outcome.status}: {outcome.text[:160]!r}")
        return strikes + 1 if outcome.status == HARNESS_ERROR else 0

    def _execute_unless_repeating(self, name: str, raw_arguments: str) -> ToolOutcome:
        """Stop re-running an identical call that fails again and again with nothing else tried in between."""
        key = (name, raw_arguments)
        if key == self._last_failed and self._failed_in_a_row >= self.config.repeat_limit:
            return ToolOutcome(f"Error: this exact call already failed {self._failed_in_a_row} times in a row and was "
                               "not executed again. Change the approach or give a final answer.", HARNESS_ERROR)
        outcome = self.executor.execute(name, raw_arguments)
        if outcome.status == OK:
            self._last_failed, self._failed_in_a_row = None, 0
        else:
            self._failed_in_a_row = self._failed_in_a_row + 1 if key == self._last_failed else 1
            self._last_failed = key
        return outcome

    def _call_llm(self, messages: list[dict], compactor: Compactor | None) -> tuple[LLMResponse, list[dict]]:
        """Call the model; on a context overflow compact once more aggressively and retry."""
        for attempt in range(2):
            try:
                return self.llm.chat(messages, self.tools), messages
            except LLMContextOverflow:
                keep = max(1, compactor.config.keep_recent_turns // 2) if compactor else 0
                forced = self._compact(compactor, messages, keep) if compactor and attempt == 0 else None
                if forced is None:
                    raise _Abort("context_overflow", "request does not fit and cannot be compacted further") from None
                messages = forced
            except LLMAuthError as exc:
                raise _Abort("auth_error", str(exc)) from None
            except LLMError as exc:
                raise _Abort("llm_error", str(exc)) from None
        raise _Abort("context_overflow", "request does not fit after compaction")

    def _compact(self, compactor: Compactor, messages: list[dict], keep_recent_turns: int | None = None) -> list[dict] | None:
        compacted = compactor.compact(messages, keep_recent_turns)
        if compacted is None:
            return None
        problems = validate_history(compacted)
        if problems:  # never send a history that breaks the tool_call/tool contract
            log.error("compaction produced an invalid history, skipped: %s", problems)
            return None
        before = count_request_tokens(messages, self.tools)
        after = count_request_tokens(compacted, self.tools)
        compactor.mark_done(after)
        self.metrics.record_compaction(before, after, len(messages), len(compacted))
        if self.config.verbose:
            print(f"   compaction: {before} -> {after} tokens, {len(messages)} -> {len(compacted)} messages")
        return compacted

    def _context_tokens(self, messages: list[dict], last_usage: Usage | None, sent: int) -> int:
        """Provider-reported prompt size plus the new messages when available, else a local count."""
        if last_usage is not None and last_usage.source == "api":
            return last_usage.prompt_tokens + count_tokens("\n".join(serialize_message(m) for m in messages[sent:]))
        return count_request_tokens(messages, self.tools)

    def _log(self, turn: int, response: LLMResponse) -> None:
        if self.config.verbose:
            print(f"[turn {turn}] {response.content[:200]}")
