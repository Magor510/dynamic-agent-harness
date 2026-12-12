"""`.env` loading, repository hygiene (secrets, ignore rules) and the recorded real DeepSeek run.

The recorded real results are fixed artifacts (`results/real_20261212_175010.*`). These tests check that they are
internally consistent and that the numbers quoted in the documentation come from them. They never call an API.
"""
from __future__ import annotations

import csv
import getpass
import json
import os
import re
from pathlib import Path

import pytest

from harness.env import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
REAL_STEM = ROOT / "results" / "real_20261212_175010"
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache"}


def repo_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and not (set(path.relative_to(ROOT).parts) & SKIP_DIRS) and path.name != ".env":
            yield path


# --- .env loader -----------------------------------------------------------------------------------------------------

@pytest.fixture
def clean_llm_env(monkeypatch):
    """Unset the LLM_* variables and guarantee they are unset again after the test, even if the loader set them."""
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_EXTRA"):
        monkeypatch.setenv(name, "placeholder")  # records the original (unset) state so teardown removes leaked values
        monkeypatch.delenv(name)


def test_dotenv_sets_missing_llm_variables_and_returns_only_names(tmp_path, clean_llm_env):
    env = tmp_path / ".env"
    env.write_text("# comment\nLLM_BASE_URL=https://example.test/v1\nexport LLM_MODEL=\"some-model\"\nLLM_API_KEY='dummy-value'\n"
                   "OTHER_SECRET=must-not-load\n\nnot a line\n", encoding="utf-8")
    loaded = load_dotenv(env)
    assert sorted(loaded) == ["LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"]
    assert os.environ["LLM_MODEL"] == "some-model" and os.environ["LLM_API_KEY"] == "dummy-value"
    assert "OTHER_SECRET" not in os.environ and "dummy-value" not in " ".join(loaded)


def test_dotenv_never_overrides_the_real_environment(tmp_path, clean_llm_env, monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "from-environment")
    env = tmp_path / ".env"
    env.write_text("LLM_MODEL=from-file\nLLM_BASE_URL=https://example.test\n", encoding="utf-8")
    assert load_dotenv(env) == ["LLM_BASE_URL"] and os.environ["LLM_MODEL"] == "from-environment"


def test_dotenv_ignores_commented_empty_and_missing_files(tmp_path, clean_llm_env):
    assert load_dotenv(tmp_path / "absent.env") == []
    env = tmp_path / ".env"
    env.write_text("# LLM_MODEL=commented\nLLM_BASE_URL=\n", encoding="utf-8")
    assert load_dotenv(env) == [] and "LLM_MODEL" not in os.environ and "LLM_BASE_URL" not in os.environ


def test_the_real_benchmark_reads_the_project_dotenv_without_printing_values(tmp_path, clean_llm_env, monkeypatch, capsys):
    import run_bench
    (tmp_path / ".env").write_text("LLM_BASE_URL=http://127.0.0.1:9/v1\nLLM_API_KEY=dummy-secret-value\nLLM_MODEL=m\n", encoding="utf-8")
    monkeypatch.setattr(run_bench, "ROOT", tmp_path)  # the autouse fixture already points it at an empty directory
    monkeypatch.setattr(run_bench, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(run_bench, "run_mode", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop before any request")))
    with pytest.raises(RuntimeError, match="stop before any request"):
        run_bench.main(["--real"])
    output = capsys.readouterr().out
    assert "Loaded from .env: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL" in output and "dummy-secret-value" not in output


# --- repository hygiene -----------------------------------------------------------------------------------------------

def test_gitignore_excludes_env_files_but_keeps_the_example():
    lines = {line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert {".env", ".env.*", "!.env.example", "__pycache__/", ".venv/", ".pytest_cache/"} <= lines


def test_env_example_contains_only_placeholders():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assignments = dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))
    assert set(assignments) == {"LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"}
    assert "replace" in assignments["LLM_API_KEY"] and not re.search(r"sk-[A-Za-z0-9]{10,}", text)


KEY_PATTERNS = [re.compile(r"\bsk-[A-Za-z0-9]{20,}"), re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
                re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{20,}"), re.compile(r"(?i)\b(api[_-]?key|token|secret)\b\s*[=:]\s*['\"]?[A-Za-z0-9]{24,}")]


def test_no_secret_shaped_strings_anywhere_in_the_repository():
    hits = []
    for path in repo_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{path.relative_to(ROOT)}: {pattern.pattern}" for pattern in KEY_PATTERNS if pattern.search(text)]
    assert hits == []


def test_the_value_of_a_configured_api_key_is_not_stored_in_any_repository_file():
    key = os.environ.get("LLM_API_KEY", "").strip()
    if len(key) < 8:
        pytest.skip("LLM_API_KEY is not set in this environment")
    assert [str(p.relative_to(ROOT)) for p in repo_files() if key in p.read_text(encoding="utf-8", errors="ignore")] == []


# --- the recorded real run ----------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real() -> dict[str, dict]:
    return {r["mode"]: r for r in json.loads(REAL_STEM.with_suffix(".json").read_text(encoding="utf-8"))}


def test_the_recorded_real_run_used_provider_usage_not_local_estimates(real):
    assert sorted(real) == ["A", "D"]
    for result in real.values():
        assert result["llm"] == "api:deepseek-flash" and result["scenario"] == "release_audit" and result["window"] == 32768
        assert result["metrics"]["token_sources"] == ["api"]
        assert result["success"] and result["status"] == "finished" and result["check_errors"] == []
        metrics = result["metrics"]
        assert metrics["total_tokens"] == metrics["input_tokens"] + metrics["output_tokens"]
        assert metrics["harness_errors"] == 0


def test_the_recorded_real_numbers(real):
    a, d = real["A"]["metrics"], real["D"]["metrics"]
    assert (a["requests"], a["input_tokens"], a["output_tokens"], a["total_tokens"]) == (14, 123262, 2815, 126077)
    assert (d["requests"], d["input_tokens"], d["output_tokens"], d["total_tokens"]) == (16, 82001, 2269, 84270)
    assert (a["skills_loaded"], d["skills_loaded"], d["skills_distinct"]) == (0, 3, 3)
    assert round((1 - d["total_tokens"] / a["total_tokens"]) * 100, 1) == 33.2


def test_real_compaction_did_not_run_so_it_was_not_verified_on_the_real_model(real):
    assert real["A"]["metrics"]["compactions"] == 0 and real["D"]["metrics"]["compactions"] == 0
    assert max(r["metrics"]["peak_prompt_tokens"] for r in real.values()) < 0.7 * real["D"]["window"]  # below the 70% trigger


def test_the_provider_reported_cached_tokens_and_the_local_estimate_are_different_things(real):
    for result in real.values():
        metrics = result["metrics"]
        assert metrics["cached_tokens"] is not None and 0 < metrics["cached_tokens"] <= metrics["input_tokens"]
        assert metrics["cached_tokens"] % 1024 == 0  # provider-side block granularity, unlike the local character ratio
    assert real["A"]["metrics"]["cached_tokens"] == 112640 and real["D"]["metrics"]["cached_tokens"] == 73728


def test_the_recorded_csv_and_markdown_match_the_json(real):
    rows = {r["mode"]: r for r in csv.DictReader(REAL_STEM.with_suffix(".csv").open(encoding="utf-8"))}
    for mode, result in real.items():
        for field in ("requests", "input_tokens", "output_tokens", "total_tokens", "cached_tokens", "skills_loaded", "compactions"):
            assert int(rows[mode][field]) == result["metrics"][field], (mode, field)
    markdown = REAL_STEM.with_suffix(".md").read_text(encoding="utf-8")
    assert "API usage провайдера" in markdown and "-33.2%" in markdown


def test_the_recorded_real_results_contain_no_secrets_or_personal_paths():
    username = getpass.getuser()
    for suffix in (".json", ".csv", ".md"):
        text = REAL_STEM.with_suffix(suffix).read_text(encoding="utf-8")
        assert not any(pattern.search(text) for pattern in KEY_PATTERNS)
        assert not re.search(r"(?i)[A-Z]:[\\/]+Users[\\/]", text) and username.lower() not in text.lower()


# --- documentation consistency ------------------------------------------------------------------------------------------

LIVE_DOCS = ["README.md", "FINAL_REPORT.md", "AGENTS.md", "PLAN.md", "TEST_REPORT.md"]


def doc(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_no_document_or_log_mentions_archives():
    pattern = re.compile(r"(?i)\bzip\b|архив|упаков")
    assert [name for name in LIVE_DOCS + ["SESSION_LOG.md"] if pattern.search(doc(name))] == []


def test_no_live_document_claims_that_the_real_api_was_not_run():
    stale = [r"реальный LLM-эндпоинт (в этой работе )?не использовался", r"реальный benchmark.{0,40}не выполнен",
             r"\*\*не выполнен\*\*: нет", r"нет `LLM_\*` в окружении", r"реальный прогон не выполнялся"]
    assert [(name, p) for name in LIVE_DOCS for p in stale if re.search(p, doc(name), re.I)] == []


def test_the_real_run_is_reported_honestly_in_readme_and_final_report():
    for name in ("README.md", "FINAL_REPORT.md"):
        text = doc(name)
        assert "33.2%" in text and "84270" in text and "126077" in text, name
        assert "не срабатывал" in text and "не проверен" in text, name
    final = doc("FINAL_REPORT.md")
    assert "Cached tokens (API)" in final and "локальная оценка" in final
    assert "production-ready" not in final.lower() and "готов к промышленному" not in final.lower()


def test_the_real_tables_in_the_final_report_are_generated_from_the_saved_json(real):
    block = doc("FINAL_REPORT.md").split("<!-- BEGIN:real -->")[1].split("<!-- END:real -->")[0]
    for mode in ("A", "D"):
        metrics = real[mode]["metrics"]
        assert f"| {mode} | да | finished | {metrics['requests']} | {metrics['tool_calls']} |" in block
        assert str(metrics["total_tokens"]) in block and str(metrics["cached_tokens"]) in block
    assert "-33.2%" in block
