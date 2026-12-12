"""Tests added by the final audit: generic fact formats, bounded output, known limits, Retry-After, prefix inputs."""
from __future__ import annotations

import json
import sys
import time

import pytest

import run_bench
from harness.agent import Agent, AgentConfig, build_system_prompt
from harness.compaction import extract_facts
from harness.llm import OpenAIClient
from harness.skills import Skill, SkillRegistry
from harness.tools import OK, TOOL_ERROR, ToolExecutor, make_bash_tool
from tests.conftest import ScriptedLLM, reply, tool_call
from tests.test_llm import GOOD, FakeResponse, FakeSession

PY = f'"{sys.executable}"'


# --- generic fact extraction (shapes unrelated to the benchmark scenarios) ------------------------------------

@pytest.mark.parametrize("line", [
    "retries=3",                                     # key=value
    "timeout_s: 30",                                 # key: value
    '"threshold": 0.8',                              # JSON-style key
    '{"item": "A7", "count": 12}',                   # JSON object line
    "[database]",                                    # section header
    "A12 Berlin 4400 data/items/A12.csv",            # table row with id and path
    "The invoice code is INV-2024 for this month.",  # prose with an identifier
    "see config/app/settings.yaml for details",      # prose with a path
])
def test_fact_lines_in_common_formats_are_kept(line):
    assert extract_facts(f"Exit code: 0\n{line}\nplain filler text without anything special", 10, 200) == [line]


@pytest.mark.parametrize("line", [
    "Everything went fine and nothing needs attention.",
    "# a comment about the weather",
    "  bucket up to 49 ms: 0",                       # numeric noise whose key is not an identifier
    "",
])
def test_noise_lines_are_dropped(line):
    assert extract_facts(f"Exit code: 0\n{line}", 10, 200) == []


def test_fact_extraction_respects_the_line_and_length_limits():
    text = "\n".join(f"key{i}=value{i}" for i in range(50)) + "\n" + "x=" + "y" * 500
    facts = extract_facts(text, 5, 40)
    assert len(facts) == 5 and all(len(f) <= 40 for f in facts)
    assert all(len(f) <= 40 for f in extract_facts("x=" + "y" * 500, 5, 40))


# --- bash output and isolation limits ---------------------------------------------------------------------------

def run_bash(tmp_path, command, timeout=60):
    return ToolExecutor([make_bash_tool(tmp_path, timeout)]).execute("bash", {"command": command})


def test_huge_output_is_captured_with_bounded_memory_and_finishes_quickly(tmp_path):
    started = time.perf_counter()
    outcome = run_bash(tmp_path, f'{PY} -c "import sys; sys.stdout.write(\'x\' * 50_000_000); sys.stderr.write(\'e\' * 5_000_000)"')
    assert outcome.status == OK and len(outcome.text) < 9000
    assert "chars truncated" in outcome.text
    assert time.perf_counter() - started < 20


def test_head_and_tail_of_long_output_survive_the_capture(tmp_path):
    command = f'{PY} -c "import sys; sys.stdout.write(\'HEAD\' + \'m\' * 3_000_000 + \'TAIL\')"'
    text = run_bash(tmp_path, command).text
    assert "HEAD" in text and "TAIL" in text


def test_relative_paths_resolve_inside_the_working_directory(tmp_path):
    run_bash(tmp_path, f'{PY} -c "open(\'created.txt\', \'w\').write(\'x\')"')
    assert (tmp_path / "created.txt").exists()


def test_known_limitation_the_working_directory_is_not_a_jail(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside-data", encoding="utf-8")
    workdir = tmp_path / "work"
    workdir.mkdir()
    path = str(outside / "secret.txt").replace("\\", "/")
    outcome = run_bash(workdir, f'{PY} -c "print(open(\'{path}\').read())"')
    assert outcome.status == OK and "outside-data" in outcome.text  # documented: no filesystem isolation


def test_a_failing_command_in_a_missing_tool_is_a_model_visible_error(tmp_path):
    outcome = run_bash(tmp_path, "this-command-does-not-exist-xyz")
    assert outcome.status == TOOL_ERROR and "Exit code:" in outcome.text


# --- LLM client details ----------------------------------------------------------------------------------------

class HeaderResponse(FakeResponse):
    def __init__(self, status, headers):
        super().__init__(status)
        self.headers = headers


def test_retry_after_is_honoured_and_capped():
    sleeps = []
    session = FakeSession(HeaderResponse(429, {"Retry-After": "7"}), HeaderResponse(503, {"Retry-After": "9999"}),
                          FakeResponse(200, GOOD))
    client = OpenAIClient("http://x/v1", "k", "m", session=session, backoff_s=1.0, sleep=sleeps.append)
    assert client.chat([], []).content == "hello"
    assert sleeps == [7.0, 30.0]  # the header wins over the 1s backoff but is capped at 30s


def test_non_numeric_retry_after_falls_back_to_exponential_backoff():
    sleeps = []
    session = FakeSession(HeaderResponse(429, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), FakeResponse(200, GOOD))
    OpenAIClient("http://x/v1", "k", "m", session=session, backoff_s=1.0, sleep=sleeps.append).chat([], [])
    assert sleeps == [1.0]


def test_the_api_key_is_not_exposed_by_repr_or_str():
    client = OpenAIClient("http://x/v1", "sk-VERY-SECRET-KEY-12345", "m")
    assert "VERY-SECRET" not in repr(client) and "VERY-SECRET" not in str(client)


# --- prompt-cache prefix inputs --------------------------------------------------------------------------------

class ToolsRecorder:
    def __init__(self, *responses):
        self.inner = ScriptedLLM(*responses)
        self.tools = []

    def chat(self, messages, tools):
        self.tools.append(json.dumps(tools, sort_keys=True))
        return self.inner.chat(messages, tools)


def test_tool_definitions_are_byte_identical_in_every_request(tmp_path):
    llm = ToolsRecorder(reply("", tool_call("a", "load_skill", name="alpha-tool")),
                        reply("", tool_call("b", "bash", command=f"{PY} -c \"print(1)\"")), reply("done"))
    registry = SkillRegistry([Skill("alpha-tool", "alpha", "Usage: a")])
    Agent(llm, tmp_path, registry, AgentConfig()).run("task")
    assert len(llm.tools) == 3 and len(set(llm.tools)) == 1


def test_the_skill_catalog_and_system_prompt_do_not_depend_on_registration_order():
    skills = [Skill(n, f"does {n}", "body") for n in ("zeta-tool", "alpha-tool", "mid-tool")]
    forward, backward = SkillRegistry(skills), SkillRegistry(list(reversed(skills)))
    config = AgentConfig(skills_mode="lazy")
    assert forward.catalog_text() == backward.catalog_text()
    assert build_system_prompt(forward, config) == build_system_prompt(backward, config)
    assert forward.catalog_text().splitlines()[0].startswith("- alpha-tool")


def test_the_system_prompt_contains_nothing_that_changes_with_time_or_state(tmp_path):
    registry = SkillRegistry([Skill("alpha-tool", "alpha", "Usage: a")])
    first = build_system_prompt(registry, AgentConfig())
    time.sleep(0.01)
    assert first == build_system_prompt(registry, AgentConfig())


# --- the real-API entry point without configuration -------------------------------------------------------------

def test_real_mode_reports_missing_configuration_and_writes_nothing(monkeypatch, tmp_path, capsys):
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run_bench, "RESULTS_DIR", tmp_path)
    assert run_bench.main(["--real"]) == 2
    output = capsys.readouterr().out
    assert "NOT run" in output and "LLM_BASE_URL" in output and "LLM_API_KEY" in output and "LLM_MODEL" in output
    assert list(tmp_path.iterdir()) == []


def test_real_mode_does_not_echo_a_partially_configured_secret(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LLM_API_KEY", "sk-ONLY-THE-KEY-IS-SET-123456")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setattr(run_bench, "RESULTS_DIR", tmp_path)
    assert run_bench.main(["--real"]) == 2
    assert "ONLY-THE-KEY" not in capsys.readouterr().out
