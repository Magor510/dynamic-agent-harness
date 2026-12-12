# TEST_REPORT — результаты тестов

Файл сгенерирован командой `python -m bench.make_reports` из реального вывода pytest (`results/pytest_output.txt`) и результатов бенчмарка (`results/*.json`). Руками записано только соответствие «требование → тесты», и генератор падает, если названный тест отсутствует или не прошёл.

## Итог полного прогона

```
python -m pytest -v -p no:cacheprovider
320 passed, 1 skipped in 218.41s (0:03:38)
```

Платформа: `win32 -- Python 3.13.2, pytest-9.2.0, pluggy-1.7.0`. Вывод записан: 2026-12-12 18:13.

Всего тестов: **321** (passed 320, failed 0, skipped 1, error 0).

Пропущенные тесты:

- `test_the_value_of_a_configured_api_key_is_not_stored_in_any_repository_file`: условный тест: выполняется только при заданном `LLM_API_KEY` (проверяет, что значение ключа не записано ни в один файл), в чистом клоне и в CI ключа нет, поэтому тест пропускается

## Проверка из чистого клона

Этот прогон выполнен в **чистом `git clone` проекта с новым виртуальным окружением** по инструкции README (`python -m venv`, `pip install -r requirements.txt`, затем `python -m pytest`, `python run_bench.py`, `python -m bench.make_reports`), протокол: `results/clean_env_verification.log`. Версии пакетов в нём: pytest 9.2.0, requests 2.34.2, tiktoken 0.14.0. Переменные `LLM_*` и файл `.env` в клоне отсутствовали, поэтому ни один тест не мог обратиться к реальному API.

## По файлам

| Файл | Всего | Passed | Failed | Skipped | Было на предыдущем этапе (241) |
|---|---|---|---|---|---|
| `test_agent.py` | 16 | 16 | 0 | 0 | 16 |
| `test_audit_additions.py` | 26 | 26 | 0 | 0 | 26 |
| `test_baseline_bugs.py` | 10 | 10 | 0 | 0 | 10 |
| `test_benchmark.py` | 58 | 58 | 0 | 0 | 58 |
| `test_compaction.py` | 25 | 25 | 0 | 0 | 25 |
| `test_deepseek_api.py` | 62 | 62 | 0 | 0 | новый файл |
| `test_env_and_real_results.py` | 18 | 17 | 0 | 1 | новый файл |
| `test_http_integration.py` | 5 | 5 | 0 | 0 | 5 |
| `test_independent_scenario.py` | 37 | 37 | 0 | 0 | 37 |
| `test_llm.py` | 16 | 16 | 0 | 0 | 16 |
| `test_platform_and_guards.py` | 3 | 3 | 0 | 0 | 3 |
| `test_skills.py` | 18 | 18 | 0 | 0 | 18 |
| `test_tools.py` | 27 | 27 | 0 | 0 | 27 |

## Почему в разных документах и сообщениях встречались разные числа тестов

| Число | Что это было |
|---|---|
| 151 | Первый полный прогон предыдущего этапа, до добавления тестов необязательных пунктов и HTTP-интеграции |
| 159 | Итог этапа с необязательными пунктами: 151 + 3 теста детектора повторов/bash + 5 HTTP-тестов |
| 240, 241 | Итог финального аудита: 240 в рабочем окружении, затем добавлен один тест (соответствие `skills_independent/` генератору), 241 в чистом окружении |
| 321 | Итог текущей проверки после подключения DeepSeek: новые `test_deepseek_api.py` и `test_env_and_real_results.py` |

Изменение относительно 241 (сумма +80): test_deepseek_api.py: +62; test_env_and_real_results.py: +18.

Окончательное число для этой версии проекта: **321**. Предыдущие числа относятся к более ранним состояниям проекта и не противоречат этому.

## Покрытие требований

| Требование | Тесты (все PASSED) |
|---|---|
| Dynamic Skills: поиск, загрузка, повторная загрузка, неизвестный скилл | `test_search_ranks_by_keyword_overlap`<br>`test_load_returns_full_body_with_header`<br>`test_unknown_skill_is_a_model_visible_error_with_suggestion`<br>`test_unused_skills_never_enter_history`<br>`test_skills_are_reloaded_after_compaction`<br>`test_mock_reloads_a_skill_whose_body_is_not_in_the_context` |
| Compaction: порог, не на каждом шаге, защита от повторов | `test_triggers_at_configured_threshold`<br>`test_does_not_compact_again_until_enough_new_content`<br>`test_compaction_count_is_capped`<br>`test_agent_compacts_only_when_the_threshold_is_reached_and_not_every_step`<br>`test_recompacting_a_summary_only_middle_is_a_noop` |
| Compaction: сохранение system, каталога, первого сообщения, фактов, хвоста | `test_head_is_preserved_verbatim`<br>`test_recent_tail_is_preserved_verbatim_and_middle_is_removed`<br>`test_facts_steps_and_failures_survive_in_the_summary`<br>`test_skill_bodies_are_dropped_and_listed_for_reload` |
| Инвариант tool_call/tool, параллельные вызовы, tool_call_id | `test_invariant_holds_for_every_cut_with_parallel_calls[1]`<br>`test_invariant_holds_for_every_cut_with_parallel_calls[5]`<br>`test_tail_keeps_tool_call_ids_and_never_starts_with_a_tool_result`<br>`test_validate_history_detects_broken_histories`<br>`test_multiple_tool_calls_in_one_message_keep_ids_and_order` |
| Prompt Cache: стабильный префикс, tools[], каталог, system prompt | `test_stable_prefix_survives_compaction`<br>`test_cache_breaks_happen_only_at_compactions`<br>`test_tool_definitions_are_byte_identical_in_every_request`<br>`test_the_skill_catalog_and_system_prompt_do_not_depend_on_registration_order`<br>`test_the_system_prompt_contains_nothing_that_changes_with_time_or_state`<br>`test_stable_prefix_is_never_modified_in_any_mode[ORIG-tight]`<br>`test_prefix_breaks_only_at_compactions[C-medium]` |
| Ошибки: JSON, неизвестный инструмент, аргументы, выполнение, исключения | `test_unknown_tool_is_handled_by_the_harness`<br>`test_malformed_json_is_handled_by_the_harness[{not json]`<br>`test_invalid_arguments_go_back_to_the_model_with_details`<br>`test_bash_nonzero_exit_returns_stderr_to_the_model`<br>`test_internal_exception_hides_traceback_and_logs_it_without_secrets` |
| Таймауты, лимит вывода, завершение процессов | `test_bash_timeout_kills_the_process_and_is_a_harness_error`<br>`test_bash_output_is_bounded`<br>`test_huge_output_is_captured_with_bounded_memory_and_finishes_quickly`<br>`test_head_and_tail_of_long_output_survive_the_capture` |
| Сеть, retry, авторизация, переполнение, лимит ходов, повторы | `test_retries_429_and_5xx_with_exponential_backoff_then_succeeds`<br>`test_auth_errors_are_not_retried[401]`<br>`test_context_overflow_is_detected_and_not_retried`<br>`test_retry_after_is_honoured_and_capped`<br>`test_max_turns_is_enforced`<br>`test_context_overflow_triggers_forced_compaction_and_a_retry`<br>`test_identical_failing_call_is_not_executed_again_after_the_repeat_limit` |
| Безопасность: env без секретов, deny-list, ограничение cwd (известный предел) | `test_child_processes_do_not_inherit_credentials`<br>`test_dangerous_commands_are_blocked[rm -rf /]`<br>`test_relative_paths_resolve_inside_the_working_directory`<br>`test_known_limitation_the_working_directory_is_not_a_jail` |
| Конфигурация реального API: отсутствие настроек, секреты, HTTP-транспорт | `test_real_mode_reports_missing_configuration_and_writes_nothing`<br>`test_real_mode_does_not_echo_a_partially_configured_secret`<br>`test_the_api_key_is_not_exposed_by_repr_or_str`<br>`test_full_run_over_http_uses_api_usage_and_reports_cached_tokens`<br>`test_wrong_api_key_aborts_after_a_single_request` |
| Benchmark: одинаковый сценарий, объективный чекер, воспроизводимость, baseline не изменён | `test_all_modes_use_the_same_scenario_and_checker`<br>`test_checker_rejects_missing_and_tampered_results`<br>`test_results_are_reproducible`<br>`test_original_baseline_file_is_unchanged`<br>`test_window_sizes_follow_the_documented_rule` |
| Mock-LLM зависит только от контекста; потеря фактов; восстановление | `test_mock_has_no_hidden_scenario_state`<br>`test_mock_takes_values_from_the_context_not_from_the_scenario`<br>`test_mock_cannot_continue_when_a_needed_fact_is_missing`<br>`test_correct_compaction_lets_the_agent_finish`<br>`test_aggressive_compaction_loses_facts_and_fails_the_task`<br>`test_agent_continues_after_the_lost_facts_are_restored` |
| Dynamic loading: объём контекста с и без него | `test_without_dynamic_loading_skill_descriptions_inflate_the_context`<br>`test_with_dynamic_loading_unused_skills_never_enter_the_history`<br>`test_dynamic_loading_saves_tokens_on_the_same_scenario`<br>`test_skill_loading_costs_extra_tool_calls_and_that_cost_is_reported` |
| Независимый сценарий | `test_the_scenario_shares_no_policy_code_or_data_with_the_release_audit_scenario`<br>`test_the_compactor_and_mock_engine_contain_no_scenario_specific_names`<br>`test_the_first_run_is_recorded_and_documents_the_failure_that_led_to_the_fix`<br>`test_compaction_preserves_the_facts_this_scenario_needs`<br>`test_compaction_in_the_middle_of_the_run_preserves_facts_in_mode_d`<br>`test_lossy_compaction_fails_at_the_stress_size` |
| Подтверждение багов исходника | `test_original_splits_parallel_tool_calls_and_duplicates_content`<br>`test_original_crashes_on_malformed_tool_arguments`<br>`test_original_http_request_has_no_timeout`<br>`test_original_returns_unbounded_command_output`<br>`test_original_bash_tool_runs_cmd_exe_on_windows` |
| DeepSeek-совместимый клиент на mock HTTP: конфигурация, формат запроса, tool calling, usage | `test_from_env_reads_all_three_variables_and_trims_whitespace`<br>`test_request_carries_system_user_and_tool_messages_and_tool_definitions_unchanged`<br>`test_a_tool_call_response_keeps_ids_names_and_arguments_and_ignores_reasoning_content`<br>`test_tool_call_then_final_answer_continues_the_loop_with_matching_ids_and_real_usage`<br>`test_parallel_tool_calls_from_the_api_produce_ordered_results_with_their_ids`<br>`test_cached_tokens_fall_back_to_the_deepseek_native_field`<br>`test_usage_totals_are_summed_per_request_across_a_longer_run` |
| DeepSeek-совместимый клиент: ошибки HTTP, невалидные ответы, таймауты, секреты, отсутствие сети | `test_non_retryable_client_errors_fail_fast_with_the_status_and_without_the_key[402]`<br>`test_rate_limits_and_server_errors_are_retried_then_reported[429]`<br>`test_structurally_invalid_responses_are_retried_and_then_reported[payload3]`<br>`test_timeouts_and_connection_errors_are_retried_with_backoff_then_reported`<br>`test_the_api_key_never_reaches_logs_errors_results_or_repr`<br>`test_a_missing_key_stops_the_real_benchmark_before_any_request`<br>`test_the_test_suite_blocks_non_loopback_connections` |
| Записанный реальный прогон DeepSeek (A и D): согласованность файлов, API usage, compaction не срабатывал | `test_the_recorded_real_run_used_provider_usage_not_local_estimates`<br>`test_the_recorded_real_numbers`<br>`test_real_compaction_did_not_run_so_it_was_not_verified_on_the_real_model`<br>`test_the_provider_reported_cached_tokens_and_the_local_estimate_are_different_things`<br>`test_the_recorded_csv_and_markdown_match_the_json` |
| Гигиена репозитория: .env, .gitignore, секреты | `test_gitignore_excludes_env_files_but_keeps_the_example`<br>`test_env_example_contains_only_placeholders`<br>`test_no_secret_shaped_strings_anywhere_in_the_repository`<br>`test_the_recorded_real_results_contain_no_secrets_or_personal_paths`<br>`test_dotenv_never_overrides_the_real_environment` |

## Результаты бенчмарка (из `results/*.json`)

Подробные таблицы: `results/benchmark.md`, `results/independent.md`, `results/independent_stress.md`. Токены: локальный подсчёт на mock-LLM.

### Сценарий release_audit

| Режим | tight (10752) | medium (14336) | wide (131072) |
|---|---|---|---|
| ORIG | провал, 85405 tok | провал, 227476 tok | успех, 256451 tok |
| A | провал, 84391 tok | успех, 251254 tok | успех, 251254 tok |
| B | успех, 157657 tok | успех, 157657 tok | успех, 157657 tok |
| C | успех, 207198 tok | успех, 211665 tok | успех, 251254 tok |
| D | успех, 120947 tok | успех, 157657 tok | успех, 157657 tok |
| E | провал, 72881 tok | успех, 157657 tok | успех, 157657 tok |

### Независимый сценарий warehouse

| Режим | tight (6912) | medium (9216) | wide (131072) |
|---|---|---|---|
| ORIG | провал, 25244 tok | успех, 91686 tok | успех, 91686 tok |
| A | провал, 25065 tok | успех, 89924 tok | успех, 89924 tok |
| B | успех, 50006 tok | успех, 50006 tok | успех, 50006 tok |
| C | провал, 38854 tok | успех, 86769 tok | успех, 89924 tok |
| D | успех, 48223 tok | успех, 50006 tok | успех, 50006 tok |
| E | успех, 47434 tok | успех, 50006 tok | успех, 50006 tok |

### Независимый сценарий, стресс-размер

| Режим | stress (4096) |
|---|---|
| ORIG | провал, 0 tok |
| A | провал, 0 tok |
| B | провал, 26838 tok |
| C | провал, 0 tok |
| D | успех, 44691 tok |
| E | провал, 14676 tok |

Первый запуск независимого сценария (до исправлений, сырой результат): `results/independent_first_run.json`.

## Чего тесты НЕ покрывают

- Реальный API в автоматических тестах: ни один тест не обращается к сети и не требует ключа (конфтест запрещает не-loopback соединения). Реальный прогон DeepSeek (режимы A и D) выполнен вручную до этой проверки и сохранён в `results/real_*`; тесты проверяют только согласованность этих сохранённых файлов с документацией, а не повторяют запрос.
- Реальный Context Compaction на реальной модели: в записанном прогоне DeepSeek compaction не срабатывал (контекст не достиг порога), поэтому его работа с реальной моделью НЕ проверена. Механику compaction проверяют mock-тесты.
- Качество реальной модели при работе с summary после compaction, режим thinking/reasoner DeepSeek (поле `reasoning_content` клиентом не возвращается обратно), другие провайдеры.
- Реальное попадание в Prompt Cache/KV-cache: из записанного прогона известны только суммарные `cached_tokens` из `usage` ответов; локальные метрики (`cacheable`, `reuse min`) измеряют лишь текстовую стабильность префикса и не являются cache hit.
- Другие ОС и версии Python: всё выполнено на Windows 11 / Python 3.13.
- Изоляция bash: проверяются cwd, окружение, таймаут и лимит вывода. Файловой и сетевой изоляции нет, тест `test_known_limitation_the_working_directory_is_not_a_jail` фиксирует это как известное ограничение.
- Факты, не содержащие идентификаторов, путей, чисел-в-ключах или пар ключ-значение (чистая проза), compaction не сохраняет.
- Асинхронность и параллелизм: архитектура синхронная, исполнение однопоточное, соответствующих тестов нет.
