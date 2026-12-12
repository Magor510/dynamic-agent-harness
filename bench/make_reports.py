"""Generate TEST_REPORT.md from the real pytest output and the benchmark result files.

    python -m pytest -v -p no:cacheprovider > results/pytest_output.txt 2>&1
    python -m bench.make_reports

Nothing is typed by hand except the requirement-to-test mapping below; the generator fails loudly when a mapped test
is missing from the output or did not pass.
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"

# Per-file counts of the previous stage (241 tests): used only to explain how the total changed.
PREVIOUS_STAGE = {"test_agent.py": 16, "test_audit_additions.py": 26, "test_baseline_bugs.py": 10, "test_benchmark.py": 58,
                  "test_compaction.py": 25, "test_http_integration.py": 5, "test_independent_scenario.py": 37,
                  "test_llm.py": 16, "test_platform_and_guards.py": 3, "test_skills.py": 18, "test_tools.py": 27}

REQUIREMENTS = [
    ("Dynamic Skills: поиск, загрузка, повторная загрузка, неизвестный скилл", [
        "tests/test_skills.py::test_search_ranks_by_keyword_overlap", "tests/test_skills.py::test_load_returns_full_body_with_header",
        "tests/test_skills.py::test_unknown_skill_is_a_model_visible_error_with_suggestion",
        "tests/test_skills.py::test_unused_skills_never_enter_history",
        "tests/test_benchmark.py::test_skills_are_reloaded_after_compaction",
        "tests/test_benchmark.py::test_mock_reloads_a_skill_whose_body_is_not_in_the_context"]),
    ("Compaction: порог, не на каждом шаге, защита от повторов", [
        "tests/test_compaction.py::test_triggers_at_configured_threshold",
        "tests/test_compaction.py::test_does_not_compact_again_until_enough_new_content",
        "tests/test_compaction.py::test_compaction_count_is_capped",
        "tests/test_compaction.py::test_agent_compacts_only_when_the_threshold_is_reached_and_not_every_step",
        "tests/test_compaction.py::test_recompacting_a_summary_only_middle_is_a_noop"]),
    ("Compaction: сохранение system, каталога, первого сообщения, фактов, хвоста", [
        "tests/test_compaction.py::test_head_is_preserved_verbatim",
        "tests/test_compaction.py::test_recent_tail_is_preserved_verbatim_and_middle_is_removed",
        "tests/test_compaction.py::test_facts_steps_and_failures_survive_in_the_summary",
        "tests/test_compaction.py::test_skill_bodies_are_dropped_and_listed_for_reload"]),
    ("Инвариант tool_call/tool, параллельные вызовы, tool_call_id", [
        "tests/test_compaction.py::test_invariant_holds_for_every_cut_with_parallel_calls[1]",
        "tests/test_compaction.py::test_invariant_holds_for_every_cut_with_parallel_calls[5]",
        "tests/test_compaction.py::test_tail_keeps_tool_call_ids_and_never_starts_with_a_tool_result",
        "tests/test_compaction.py::test_validate_history_detects_broken_histories",
        "tests/test_agent.py::test_multiple_tool_calls_in_one_message_keep_ids_and_order"]),
    ("Prompt Cache: стабильный префикс, tools[], каталог, system prompt", [
        "tests/test_compaction.py::test_stable_prefix_survives_compaction",
        "tests/test_compaction.py::test_cache_breaks_happen_only_at_compactions",
        "tests/test_audit_additions.py::test_tool_definitions_are_byte_identical_in_every_request",
        "tests/test_audit_additions.py::test_the_skill_catalog_and_system_prompt_do_not_depend_on_registration_order",
        "tests/test_audit_additions.py::test_the_system_prompt_contains_nothing_that_changes_with_time_or_state",
        "tests/test_benchmark.py::test_stable_prefix_is_never_modified_in_any_mode[ORIG-tight]",
        "tests/test_benchmark.py::test_prefix_breaks_only_at_compactions[C-medium]"]),
    ("Ошибки: JSON, неизвестный инструмент, аргументы, выполнение, исключения", [
        "tests/test_tools.py::test_unknown_tool_is_handled_by_the_harness",
        "tests/test_tools.py::test_malformed_json_is_handled_by_the_harness[{not json]",
        "tests/test_tools.py::test_invalid_arguments_go_back_to_the_model_with_details",
        "tests/test_tools.py::test_bash_nonzero_exit_returns_stderr_to_the_model",
        "tests/test_tools.py::test_internal_exception_hides_traceback_and_logs_it_without_secrets"]),
    ("Таймауты, лимит вывода, завершение процессов", [
        "tests/test_tools.py::test_bash_timeout_kills_the_process_and_is_a_harness_error",
        "tests/test_tools.py::test_bash_output_is_bounded",
        "tests/test_audit_additions.py::test_huge_output_is_captured_with_bounded_memory_and_finishes_quickly",
        "tests/test_audit_additions.py::test_head_and_tail_of_long_output_survive_the_capture"]),
    ("Сеть, retry, авторизация, переполнение, лимит ходов, повторы", [
        "tests/test_llm.py::test_retries_429_and_5xx_with_exponential_backoff_then_succeeds",
        "tests/test_llm.py::test_auth_errors_are_not_retried[401]",
        "tests/test_llm.py::test_context_overflow_is_detected_and_not_retried",
        "tests/test_audit_additions.py::test_retry_after_is_honoured_and_capped",
        "tests/test_agent.py::test_max_turns_is_enforced",
        "tests/test_agent.py::test_context_overflow_triggers_forced_compaction_and_a_retry",
        "tests/test_platform_and_guards.py::test_identical_failing_call_is_not_executed_again_after_the_repeat_limit"]),
    ("Безопасность: env без секретов, deny-list, ограничение cwd (известный предел)", [
        "tests/test_tools.py::test_child_processes_do_not_inherit_credentials",
        "tests/test_tools.py::test_dangerous_commands_are_blocked[rm -rf /]",
        "tests/test_audit_additions.py::test_relative_paths_resolve_inside_the_working_directory",
        "tests/test_audit_additions.py::test_known_limitation_the_working_directory_is_not_a_jail"]),
    ("Конфигурация реального API: отсутствие настроек, секреты, HTTP-транспорт", [
        "tests/test_audit_additions.py::test_real_mode_reports_missing_configuration_and_writes_nothing",
        "tests/test_audit_additions.py::test_real_mode_does_not_echo_a_partially_configured_secret",
        "tests/test_audit_additions.py::test_the_api_key_is_not_exposed_by_repr_or_str",
        "tests/test_http_integration.py::test_full_run_over_http_uses_api_usage_and_reports_cached_tokens",
        "tests/test_http_integration.py::test_wrong_api_key_aborts_after_a_single_request"]),
    ("Benchmark: одинаковый сценарий, объективный чекер, воспроизводимость, baseline не изменён", [
        "tests/test_benchmark.py::test_all_modes_use_the_same_scenario_and_checker",
        "tests/test_benchmark.py::test_checker_rejects_missing_and_tampered_results",
        "tests/test_benchmark.py::test_results_are_reproducible",
        "tests/test_benchmark.py::test_original_baseline_file_is_unchanged",
        "tests/test_benchmark.py::test_window_sizes_follow_the_documented_rule"]),
    ("Mock-LLM зависит только от контекста; потеря фактов; восстановление", [
        "tests/test_benchmark.py::test_mock_has_no_hidden_scenario_state",
        "tests/test_benchmark.py::test_mock_takes_values_from_the_context_not_from_the_scenario",
        "tests/test_benchmark.py::test_mock_cannot_continue_when_a_needed_fact_is_missing",
        "tests/test_benchmark.py::test_correct_compaction_lets_the_agent_finish",
        "tests/test_benchmark.py::test_aggressive_compaction_loses_facts_and_fails_the_task",
        "tests/test_benchmark.py::test_agent_continues_after_the_lost_facts_are_restored"]),
    ("Dynamic loading: объём контекста с и без него", [
        "tests/test_benchmark.py::test_without_dynamic_loading_skill_descriptions_inflate_the_context",
        "tests/test_benchmark.py::test_with_dynamic_loading_unused_skills_never_enter_the_history",
        "tests/test_benchmark.py::test_dynamic_loading_saves_tokens_on_the_same_scenario",
        "tests/test_benchmark.py::test_skill_loading_costs_extra_tool_calls_and_that_cost_is_reported"]),
    ("Независимый сценарий", [
        "tests/test_independent_scenario.py::test_the_scenario_shares_no_policy_code_or_data_with_the_release_audit_scenario",
        "tests/test_independent_scenario.py::test_the_compactor_and_mock_engine_contain_no_scenario_specific_names",
        "tests/test_independent_scenario.py::test_the_first_run_is_recorded_and_documents_the_failure_that_led_to_the_fix",
        "tests/test_independent_scenario.py::test_compaction_preserves_the_facts_this_scenario_needs",
        "tests/test_independent_scenario.py::test_compaction_in_the_middle_of_the_run_preserves_facts_in_mode_d",
        "tests/test_independent_scenario.py::test_lossy_compaction_fails_at_the_stress_size"]),
    ("Подтверждение багов исходника", [
        "tests/test_baseline_bugs.py::test_original_splits_parallel_tool_calls_and_duplicates_content",
        "tests/test_baseline_bugs.py::test_original_crashes_on_malformed_tool_arguments",
        "tests/test_baseline_bugs.py::test_original_http_request_has_no_timeout",
        "tests/test_baseline_bugs.py::test_original_returns_unbounded_command_output",
        "tests/test_baseline_bugs.py::test_original_bash_tool_runs_cmd_exe_on_windows"]),
    ("DeepSeek-совместимый клиент на mock HTTP: конфигурация, формат запроса, tool calling, usage", [
        "tests/test_deepseek_api.py::test_from_env_reads_all_three_variables_and_trims_whitespace",
        "tests/test_deepseek_api.py::test_request_carries_system_user_and_tool_messages_and_tool_definitions_unchanged",
        "tests/test_deepseek_api.py::test_a_tool_call_response_keeps_ids_names_and_arguments_and_ignores_reasoning_content",
        "tests/test_deepseek_api.py::test_tool_call_then_final_answer_continues_the_loop_with_matching_ids_and_real_usage",
        "tests/test_deepseek_api.py::test_parallel_tool_calls_from_the_api_produce_ordered_results_with_their_ids",
        "tests/test_deepseek_api.py::test_cached_tokens_fall_back_to_the_deepseek_native_field",
        "tests/test_deepseek_api.py::test_usage_totals_are_summed_per_request_across_a_longer_run"]),
    ("DeepSeek-совместимый клиент: ошибки HTTP, невалидные ответы, таймауты, секреты, отсутствие сети", [
        "tests/test_deepseek_api.py::test_non_retryable_client_errors_fail_fast_with_the_status_and_without_the_key[402]",
        "tests/test_deepseek_api.py::test_rate_limits_and_server_errors_are_retried_then_reported[429]",
        "tests/test_deepseek_api.py::test_structurally_invalid_responses_are_retried_and_then_reported[payload3]",
        "tests/test_deepseek_api.py::test_timeouts_and_connection_errors_are_retried_with_backoff_then_reported",
        "tests/test_deepseek_api.py::test_the_api_key_never_reaches_logs_errors_results_or_repr",
        "tests/test_deepseek_api.py::test_a_missing_key_stops_the_real_benchmark_before_any_request",
        "tests/test_deepseek_api.py::test_the_test_suite_blocks_non_loopback_connections"]),
    ("Записанный реальный прогон DeepSeek (A и D): согласованность файлов, API usage, compaction не срабатывал", [
        "tests/test_env_and_real_results.py::test_the_recorded_real_run_used_provider_usage_not_local_estimates",
        "tests/test_env_and_real_results.py::test_the_recorded_real_numbers",
        "tests/test_env_and_real_results.py::test_real_compaction_did_not_run_so_it_was_not_verified_on_the_real_model",
        "tests/test_env_and_real_results.py::test_the_provider_reported_cached_tokens_and_the_local_estimate_are_different_things",
        "tests/test_env_and_real_results.py::test_the_recorded_csv_and_markdown_match_the_json"]),
    ("Гигиена репозитория: .env, .gitignore, секреты", [
        "tests/test_env_and_real_results.py::test_gitignore_excludes_env_files_but_keeps_the_example",
        "tests/test_env_and_real_results.py::test_env_example_contains_only_placeholders",
        "tests/test_env_and_real_results.py::test_no_secret_shaped_strings_anywhere_in_the_repository",
        "tests/test_env_and_real_results.py::test_the_recorded_real_results_contain_no_secrets_or_personal_paths",
        "tests/test_env_and_real_results.py::test_dotenv_never_overrides_the_real_environment"]),
]

NOT_COVERED = [
    "Реальный API в автоматических тестах: ни один тест не обращается к сети и не требует ключа (конфтест запрещает не-loopback "
    "соединения). Реальный прогон DeepSeek (режимы A и D) выполнен вручную до этой проверки и сохранён в `results/real_*`; "
    "тесты проверяют только согласованность этих сохранённых файлов с документацией, а не повторяют запрос.",
    "Реальный Context Compaction на реальной модели: в записанном прогоне DeepSeek compaction не срабатывал (контекст не "
    "достиг порога), поэтому его работа с реальной моделью НЕ проверена. Механику compaction проверяют mock-тесты.",
    "Качество реальной модели при работе с summary после compaction, режим thinking/reasoner DeepSeek (поле `reasoning_content` "
    "клиентом не возвращается обратно), другие провайдеры.",
    "Реальное попадание в Prompt Cache/KV-cache: из записанного прогона известны только суммарные `cached_tokens` из `usage` "
    "ответов; локальные метрики (`cacheable`, `reuse min`) измеряют лишь текстовую стабильность префикса и не являются cache hit.",
    "Другие ОС и версии Python: всё выполнено на Windows 11 / Python 3.13.",
    "Изоляция bash: проверяются cwd, окружение, таймаут и лимит вывода. Файловой и сетевой изоляции нет, тест "
    "`test_known_limitation_the_working_directory_is_not_a_jail` фиксирует это как известное ограничение.",
    "Факты, не содержащие идентификаторов, путей, чисел-в-ключах или пар ключ-значение (чистая проза), compaction не сохраняет.",
    "Асинхронность и параллелизм: архитектура синхронная, исполнение однопоточное, соответствующих тестов нет.",
]


def parse_pytest(text: str) -> dict:
    results = {}
    for match in re.finditer(r"^(tests/[\w/]+\.py)::(.+?) (PASSED|FAILED|SKIPPED|ERROR|XFAIL|XPASS)\s+\[\s*\d+%\]", text, re.M):
        results[f"{match.group(1)}::{match.group(2)}"] = match.group(3)
    summary = re.findall(r"^=+ (.*?) in ([\d.]+)s(?: \(([\d:]+)\))? =+$", text, re.M)
    platform = re.search(r"^platform (.+)$", text, re.M)
    return {"tests": results, "summary": summary[-1] if summary else None, "platform": platform.group(1) if platform else ""}


def success_matrix(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    labels = list(dict.fromkeys(r["window_label"] for r in data))
    modes = list(dict.fromkeys(r["mode"] for r in data))
    by = {(r["mode"], r["window_label"]): r for r in data}
    lines = ["| Режим | " + " | ".join(f"{label} ({by[(modes[0], label)]['window']})" for label in labels) + " |",
             "|---|" + "---|" * len(labels)]
    for mode in modes:
        cells = []
        for label in labels:
            r = by[(mode, label)]
            cells.append(f"{'успех' if r['success'] else 'провал'}, {r['metrics']['total_tokens']} tok")
        lines.append(f"| {mode} | " + " | ".join(cells) + " |")
    return lines


SKIP_REASONS = {"test_the_value_of_a_configured_api_key_is_not_stored_in_any_repository_file":
                "условный тест: выполняется только при заданном `LLM_API_KEY` (проверяет, что значение ключа не записано ни в один файл), "
                "в чистом клоне и в CI ключа нет, поэтому тест пропускается"}


def skipped_note(tests: dict) -> list[str]:
    skipped = [name for name, status in tests.items() if status == "SKIPPED"]
    if not skipped:
        return []
    items = [f"- `{name.split('::', 1)[1]}`: {SKIP_REASONS.get(name.split('::', 1)[1], 'причина не описана')}" for name in skipped]
    return ["Пропущенные тесты:", ""] + items + [""]


def build() -> str:
    raw = (RESULTS / "pytest_output.txt").read_text(encoding="utf-8")
    parsed = parse_pytest(raw)
    tests, summary = parsed["tests"], parsed["summary"]
    if summary is None:
        raise SystemExit("pytest summary line not found: the run did not finish")
    counts = Counter(tests.values())
    per_file: dict[str, Counter] = defaultdict(Counter)
    for name, status in tests.items():
        per_file[name.split("::")[0].split("/")[-1]][status] += 1

    problems = [(req, name, tests.get(name, "ОТСУТСТВУЕТ")) for req, names in REQUIREMENTS for name in names
                if tests.get(name) != "PASSED"]
    if problems:
        raise SystemExit("mapped tests missing or not passed: " + "; ".join(f"{n} -> {s}" for _, n, s in problems))

    started = datetime.fromtimestamp((RESULTS / "pytest_output.txt").stat().st_mtime)
    clean_log = RESULTS / "clean_env_verification.log"
    clean_env = ", ".join(f"{m.group(1)} {m.group(2)}" for m in re.finditer(r"^(pytest|requests|tiktoken)\s+([\d.]+)$",
                                                                       clean_log.read_text(encoding="utf-8"), re.M)) if clean_log.exists() else ""
    lines = ["# TEST_REPORT — результаты тестов", "",
             "Файл сгенерирован командой `python -m bench.make_reports` из реального вывода pytest "
             "(`results/pytest_output.txt`) и результатов бенчмарка (`results/*.json`). Руками записано только соответствие "
             "«требование → тесты», и генератор падает, если названный тест отсутствует или не прошёл.", "",
             "## Итог полного прогона", "",
             "```", "python -m pytest -v -p no:cacheprovider", f"{summary[0]} in {summary[1]}s" + (f" ({summary[2]})" if summary[2] else ""), "```", "",
             f"Платформа: `{' -- '.join(parsed['platform'].split(' -- ')[:2])}`. Вывод записан: {started:%Y-%m-%d %H:%M}.", "",
             f"Всего тестов: **{len(tests)}** (passed {counts['PASSED']}, failed {counts['FAILED']}, "
             f"skipped {counts['SKIPPED']}, error {counts['ERROR']}).", "",
             *skipped_note(tests),
             "## Проверка из чистого клона", "",
             "Этот прогон выполнен в **чистом `git clone` проекта с новым виртуальным окружением** по инструкции README "
             "(`python -m venv`, `pip install -r requirements.txt`, затем `python -m pytest`, `python run_bench.py`, "
             "`python -m bench.make_reports`), протокол: `results/clean_env_verification.log`. Версии пакетов в нём: "
             + (clean_env or "см. протокол") + ". Переменные `LLM_*` и файл `.env` в клоне отсутствовали, поэтому ни один "
             "тест не мог обратиться к реальному API.", "",
             "## По файлам", "", "| Файл | Всего | Passed | Failed | Skipped | Было на предыдущем этапе (241) |", "|---|---|---|---|---|---|"]
    for file in sorted(per_file):
        c = per_file[file]
        lines.append(f"| `{file}` | {sum(c.values())} | {c['PASSED']} | {c['FAILED']} | {c['SKIPPED']} | "
                     f"{PREVIOUS_STAGE.get(file, 'новый файл')} |")
    changes = [f"{file}: {sum(per_file[file].values()) - PREVIOUS_STAGE.get(file, 0):+d}" for file in sorted(per_file)
               if sum(per_file[file].values()) != PREVIOUS_STAGE.get(file, 0)]
    lines += ["", "## Почему в разных документах и сообщениях встречались разные числа тестов", "",
              "| Число | Что это было |", "|---|---|",
              "| 151 | Первый полный прогон предыдущего этапа, до добавления тестов необязательных пунктов и HTTP-интеграции |",
              "| 159 | Итог этапа с необязательными пунктами: 151 + 3 теста детектора повторов/bash + 5 HTTP-тестов |",
              "| 240, 241 | Итог финального аудита: 240 в рабочем окружении, затем добавлен один тест (соответствие `skills_independent/` "
              "генератору), 241 в чистом окружении |",
              f"| {len(tests)} | Итог текущей проверки после подключения DeepSeek: новые `test_deepseek_api.py` и "
              "`test_env_and_real_results.py` |", "",
              f"Изменение относительно 241 (сумма {len(tests) - sum(PREVIOUS_STAGE.values()):+d}): " + "; ".join(changes) + ".", "",
              "Окончательное число для этой версии проекта: **" + str(len(tests)) + "**. Предыдущие числа относятся к более "
              "ранним состояниям проекта и не противоречат этому.", "",
              "## Покрытие требований", "", "| Требование | Тесты (все PASSED) |", "|---|---|"]
    for requirement, names in REQUIREMENTS:
        lines.append(f"| {requirement} | " + "<br>".join(f"`{n.split('::', 1)[1]}`" for n in names) + " |")
    lines += ["", "## Результаты бенчмарка (из `results/*.json`)", "",
              "Подробные таблицы: `results/benchmark.md`, `results/independent.md`, `results/independent_stress.md`. "
              "Токены: локальный подсчёт на mock-LLM.", ""]
    for title, name in (("Сценарий release_audit", "benchmark.json"), ("Независимый сценарий warehouse", "independent.json"),
                        ("Независимый сценарий, стресс-размер", "independent_stress.json")):
        lines += [f"### {title}", ""] + success_matrix(RESULTS / name) + [""]
    lines += ["Первый запуск независимого сценария (до исправлений, сырой результат): `results/independent_first_run.json`.", "",
              "## Чего тесты НЕ покрывают", ""] + [f"- {item}" for item in NOT_COVERED] + [""]
    return "\n".join(lines)


def report_body(path: Path) -> str:
    """The generated Markdown of a result file without its H1 title, with headings nested one level deeper."""
    from bench.report import markdown_report
    results = json.loads(path.read_text(encoding="utf-8"))
    body = markdown_report(results, "x").split("\n", 1)[1]
    return re.sub(r"^## ", "#### ", body, flags=re.M)


def inject(text: str, name: str, body: str) -> str:
    pattern = re.compile(rf"(<!-- BEGIN:{name} -->).*?(<!-- END:{name} -->)", re.S)
    if not pattern.search(text):
        raise SystemExit(f"marker {name} not found in FINAL_REPORT.md")
    return pattern.sub(lambda m: f"{m.group(1)}\n{body}\n{m.group(2)}", text)


_HOME = re.compile(r"(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\s" + "\"'`)]+")


def redact_personal_paths() -> None:
    """Replace the user's home directory in the raw command outputs, so the repository holds no personal path."""
    for name in ("pytest_output.txt", "run_bench_stdout.txt", "clean_env_verification.log"):
        path = RESULTS / name
        if path.exists():
            path.write_text(_HOME.sub("<HOME>", path.read_text(encoding="utf-8")), encoding="utf-8")


def refresh_real_reports() -> None:
    """Rebuild the Markdown of every recorded real run from its JSON (the JSON and CSV are never touched)."""
    from bench.report import markdown_report
    for json_path in sorted(RESULTS.glob("real_*.json")):
        md_path = json_path.with_suffix(".md")
        title = md_path.read_text(encoding="utf-8").splitlines()[0].removeprefix("# ") if md_path.exists() else json_path.stem
        results = json.loads(json_path.read_text(encoding="utf-8"))
        md_path.write_text(markdown_report(results, title), encoding="utf-8")


def update_final_report() -> None:
    path = ROOT / "FINAL_REPORT.md"
    text = path.read_text(encoding="utf-8")
    real_files = sorted(RESULTS.glob("real_*.json"))
    if real_files:
        text = inject(text, "real", report_body(real_files[-1]))
    for name, file in (("release_audit", "benchmark.json"), ("warehouse", "independent.json"),
                       ("warehouse_stress", "independent_stress.json")):
        text = inject(text, name, report_body(RESULTS / file))
    first = json.loads((RESULTS / "independent_first_run.json").read_text(encoding="utf-8"))
    rows = ["| Режим | tight (6912) | medium (9216) | wide (131072) |", "|---|---|---|---|"]
    by = {(r["mode"], r["window_label"]): r for r in first}
    for mode in dict.fromkeys(r["mode"] for r in first):
        cells = []
        for label in ("tight", "medium", "wide"):
            r = by[(mode, label)]
            message = r["final_message"] or r["detail"]
            if not r["success"]:
                cells.append(f"провал ({r['status']}; {message[:60]})")
            elif message.startswith("I cannot"):
                cells.append("успех по чекеру, но финальное сообщение «I cannot continue…» (дефект политики mock)")
            else:
                cells.append("успех")
        rows.append(f"| {mode} | " + " | ".join(cells) + " |")
    text = inject(text, "first_run", "\n".join(rows))
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    redact_personal_paths()
    refresh_real_reports()
    (ROOT / "TEST_REPORT.md").write_text(build(), encoding="utf-8")
    update_final_report()
    print("TEST_REPORT.md written; FINAL_REPORT.md tables updated")
