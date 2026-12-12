"""Shared fixtures and helpers for the test suite."""
from __future__ import annotations

import copy
import json
import socket
from pathlib import Path

import pytest

from harness.llm import LLMResponse
from harness.skills import Skill, SkillRegistry

ROOT = Path(__file__).resolve().parent.parent


class ScriptedLLM:
    """Returns queued responses (or raises queued exceptions) and records every request."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[list[dict]] = []

    def chat(self, messages, tools):
        self.requests.append(copy.deepcopy(messages))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def tool_call(call_id: str, tool_name: str, raw_arguments=None, **arguments) -> dict:
    payload = raw_arguments if raw_arguments is not None else json.dumps(arguments)
    return {"id": call_id, "type": "function", "function": {"name": tool_name, "arguments": payload}}


def reply(content: str = "", *calls: dict) -> LLMResponse:
    return LLMResponse(content, list(calls))


def exchange(index: int, command: str, output: str, content: str = "") -> list[dict]:
    """One assistant turn with a single bash call plus its tool result."""
    call_id = f"call_{index}"
    return [{"role": "assistant", "content": content or None, "tool_calls": [tool_call(call_id, "bash", command=command)]},
            {"role": "tool", "tool_call_id": call_id, "content": output}]


def history(turns: int, system: str = "SYSTEM PROMPT", task: str = "TASK") -> list[dict]:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    for i in range(turns):
        messages += exchange(i, f"python step{i}.py", f"Exit code: 0\nresult_{i}=value{i}\nnoise line {i}")
    return messages


@pytest.fixture(autouse=True)
def _tests_never_use_real_credentials_or_the_network(monkeypatch, tmp_path):
    """Safety net for every test: no `.env` from the project is read and no connection leaves the machine."""
    import run_bench

    monkeypatch.setattr(run_bench, "ROOT", tmp_path)
    real_connect = socket.socket.connect

    def guarded_connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise RuntimeError(f"tests must not use the network (tried to connect to {host!r})")
        return real_connect(self, address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.fixture
def small_registry() -> SkillRegistry:
    return SkillRegistry([
        Skill("alpha-tool", "Does alpha things with files", "Usage: python alpha.py --x {x}"),
        Skill("beta-tool", "Does beta things with data", "Usage: python beta.py --y {y}"),
    ])


@pytest.fixture(scope="session")
def real_registry() -> SkillRegistry:
    return SkillRegistry.from_dir(ROOT / "skills")
