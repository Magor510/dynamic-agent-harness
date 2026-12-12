"""End-to-end through the real OpenAIClient against a local fake OpenAI-compatible server.

The server is backed by the mock LLM, so this is NOT a real-model result. It verifies the HTTP path: request
format, provider-reported usage (including cached tokens), retries/auth handling, and compaction triggered
from API usage.
"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import run_bench
from bench.mock_llm import MockLLM
from bench.runner import agent_config, run_mode
from bench.scenarios import SCENARIOS
from bench.task_gen import TASK_PROMPT, build_sandbox, check_result
from harness.agent import Agent
from harness.compaction import CompactionConfig
from harness.llm import LLMContextOverflow, OpenAIClient
from harness.metrics import RunMetrics
from harness.skills import SkillRegistry
from harness.tokens import count_request_tokens, serialize_request

TIGHT = 10752


class FakeOpenAIServer(ThreadingHTTPServer):
    def __init__(self, context_limit: int, api_key: str = "test-key") -> None:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                owner.requests_seen += 1
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("Authorization") != f"Bearer {api_key}":
                    return self.reply(401, {"error": {"message": "invalid api key"}})
                messages, tools = body["messages"], body.get("tools", [])
                try:
                    response = owner.mock.chat(messages, tools)
                except LLMContextOverflow:
                    return self.reply(400, {"error": {"message": "This model's maximum context length is exceeded"}})
                text = serialize_request(messages, tools)
                prompt = count_request_tokens(messages, tools)
                common = len(os.path.commonprefix([owner.previous_text, text]))
                cached = int(prompt * common / len(text)) // 128 * 128  # simulated prefix cache, 128-token blocks
                owner.previous_text = text
                message = {"role": "assistant", "content": response.content, "tool_calls": response.tool_calls or None}
                self.reply(200, {"choices": [{"message": message}], "usage": {
                    "prompt_tokens": prompt, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": cached}}})

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.mock = MockLLM(context_limit)
        self.previous_text = ""
        self.requests_seen = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


@pytest.fixture
def server():
    created = []

    def start(limit):
        instance = FakeOpenAIServer(limit)
        threading.Thread(target=instance.serve_forever, daemon=True).start()
        created.append(instance)
        return instance

    yield start
    for instance in created:
        instance.shutdown()
        instance.server_close()


def test_full_run_over_http_uses_api_usage_and_reports_cached_tokens(server):
    fake = server(TIGHT)
    client = OpenAIClient(fake.base_url, "test-key", "fake-model", backoff_s=0)
    result = run_mode("D", TIGHT, 7, client, llm_label="api:fake-model")
    metrics = result["metrics"]
    assert result["success"] and metrics["token_sources"] == ["api"]
    assert metrics["cached_tokens"] and metrics["cached_tokens"] > 0
    assert metrics["compactions"] >= 1  # triggered from provider-reported prompt_tokens


def test_wrong_api_key_aborts_after_a_single_request(server, tmp_path):
    fake = server(TIGHT)
    client = OpenAIClient(fake.base_url, "wrong-key", "m", backoff_s=0)
    sandbox = build_sandbox(tmp_path / "sb", 7)
    registry = SkillRegistry.from_dir(SCENARIOS["release_audit"].skills_dir)
    result = Agent(client, sandbox.root, registry, agent_config("B", TIGHT), RunMetrics()).run(TASK_PROMPT)
    assert result.status == "auth_error" and fake.requests_seen == 1
    assert "wrong-key" not in result.detail


def test_http_400_overflow_triggers_forced_compaction_and_the_run_still_succeeds(server, tmp_path):
    fake = server(TIGHT)
    client = OpenAIClient(fake.base_url, "test-key", "m", backoff_s=0)
    sandbox = build_sandbox(tmp_path / "sb", 7)
    config = agent_config("C", TIGHT)
    config.compaction = CompactionConfig(context_limit=10**9)  # proactive trigger never fires: only the 400 does
    result = Agent(client, sandbox.root, SkillRegistry.from_dir(SCENARIOS["release_audit"].skills_dir), config, RunMetrics()).run(TASK_PROMPT)
    assert result.metrics.compactions and result.status == "finished" and check_result(sandbox.root).success


def test_real_mode_cli_runs_modes_a_and_d_and_writes_results(server, tmp_path, monkeypatch):
    fake = server(TIGHT)
    monkeypatch.setenv("LLM_BASE_URL", fake.base_url)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.setattr(run_bench, "RESULTS_DIR", tmp_path)
    assert run_bench.main(["--real", "--real-window", str(TIGHT)]) == 0
    results = json.loads(next(tmp_path.glob("real_*.json")).read_text(encoding="utf-8"))
    assert [r["mode"] for r in results] == ["A", "D"] and all(r["llm"] == "api:fake-model" for r in results)
    assert results[1]["success"] and results[1]["metrics"]["token_sources"] == ["api"]


def test_real_mode_without_configuration_exits_cleanly(monkeypatch, capsys):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    assert run_bench.main(["--real"]) == 2
    assert "missing environment variables" in capsys.readouterr().out
