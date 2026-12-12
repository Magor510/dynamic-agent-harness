"""Benchmark result tables. All numbers in the generated Markdown come from the result dictionaries."""
from __future__ import annotations

import csv
import json
from pathlib import Path

MODE_ORDER = ["ORIG", "A", "B", "C", "D", "E"]
FLAT_FIELDS = ["scenario", "llm", "window_label", "window", "mode", "success", "status", "requests", "tool_calls",
               "tool_errors", "harness_errors", "input_tokens", "output_tokens", "total_tokens", "cached_tokens",
               "peak_prompt_tokens", "mean_prompt_tokens", "compactions", "compaction_tokens_removed",
               "api_total_tokens", "skills_loaded", "stable_prefix_intact", "reuse_min", "cache_breaks", "cacheable_share",
               "llm_latency_s", "wall_time_s", "token_sources"]


def flatten(result: dict) -> dict:
    metrics, prefix = result["metrics"], result["metrics"]["prefix"]
    row = {"scenario": result["scenario"], "llm": result["llm"], "window_label": result.get("window_label", ""),
           "window": result["window"], "mode": result["mode"], "success": result["success"], "status": result["status"]}
    row.update({key: metrics[key] for key in FLAT_FIELDS if key in metrics})
    row.update({key: prefix[key] for key in ("stable_prefix_intact", "reuse_min", "cache_breaks", "cacheable_share")})
    row["token_sources"] = "+".join(metrics["token_sources"])
    return row


def _yes(flag: bool) -> str:
    return "да" if flag else "нет"


def _compactions(metrics: dict) -> str:
    """Count plus the request numbers before which compaction ran (shows whether it happened mid-run)."""
    return f"{metrics['compactions']} [{', '.join(map(str, metrics['compaction_before_requests']))}]" if metrics["compactions"] else "0"


def window_table(results: list[dict]) -> list[str]:
    """Per-mode table. Provider-reported cached tokens get their own columns; `cacheable` is a local estimate."""
    api_cache = any(r["metrics"]["cached_tokens"] is not None for r in results)
    header = ("| Режим | Успех | Статус | Запросов LLM | Вызовов инструментов | Ошибки tool/harness | Input | Output | Total | "
              "Пик контекста | Средний контекст | Compaction [перед запросом №] | Загрузок скиллов | Префикс стабилен | reuse min | "
              "Разрывов префикса | cacheable (локальная оценка) | " + ("Cached tokens (API) | Cached / input (API) | " if api_cache else "")
              + "Время, с |")
    lines = [header, "|" + "---|" * (header.count("|") - 1)]
    for r in sorted(results, key=lambda r: MODE_ORDER.index(r["mode"])):
        m, p = r["metrics"], r["metrics"]["prefix"]
        cached = ""
        if api_cache:
            share = f"{m['cached_tokens'] / m['input_tokens']:.4f}" if m["cached_tokens"] is not None and m["input_tokens"] else "-"
            cached = f"{'-' if m['cached_tokens'] is None else m['cached_tokens']} | {share} | "
        lines.append(f"| {r['mode']} | {_yes(r['success'])} | {r['status']} | {m['requests']} | {m['tool_calls']} | "
                     f"{m['tool_errors']}/{m['harness_errors']} | {m['input_tokens']} | {m['output_tokens']} | "
                     f"{m['total_tokens']} | {m['peak_prompt_tokens']} | {m['mean_prompt_tokens']} | {_compactions(m)} | "
                     f"{m['skills_loaded']} | {_yes(p['stable_prefix_intact'])} | {p['reuse_min']} | {p['cache_breaks']} | "
                     f"{p['cacheable_share']} | {cached}{m['wall_time_s']} |")
    return lines


def _pct(new: int, old: int) -> str:
    return f"{(new / old - 1) * 100:+.1f}%" if old else "-"


def tradeoff_table(results: list[dict]) -> list[str]:
    """Cost of each mechanism relative to mode A (and D relative to B). Only meaningful when the reference succeeded."""
    by_mode = {r["mode"]: r for r in results}
    lines = ["| Сравнение | Δ total tokens | Δ запросов LLM | Δ вызовов инструментов | Загрузок скиллов | "
             "Compaction (снято токенов) | Успех: опорный → сравниваемый |", "|---|---|---|---|---|---|---|"]
    for ref, new in (("A", "B"), ("A", "C"), ("A", "D"), ("B", "D")):
        a, b = by_mode.get(ref), by_mode.get(new)
        if not a or not b:
            continue
        ma, mb = a["metrics"], b["metrics"]
        comparable = a["success"] and b["success"]
        delta_tokens = _pct(mb["total_tokens"], ma["total_tokens"]) if comparable else "не сравнимо (опорный режим не завершил задачу)"
        lines.append(f"| {new} против {ref} | {delta_tokens} | {mb['requests'] - ma['requests']:+d} | "
                     f"{mb['tool_calls'] - ma['tool_calls']:+d} | {mb['skills_loaded']} | "
                     f"{mb['compactions']} ({mb['compaction_tokens_removed']}) | "
                     f"{_yes(a['success'])} → {_yes(b['success'])} |")
    return lines


def markdown_report(results: list[dict], title: str) -> str:
    lines = [f"# {title}", ""]
    first = results[0]
    source = "API usage провайдера" if not first["llm"].startswith("mock") else (
        f"локальный подсчёт ({first['tokenizer']}) на mock-LLM; latency mock-а не отражает реальную модель")
    lines += [f"Сценарий: `{first['scenario']}`. Источник токенов: {source}.", ""]
    labels = list(dict.fromkeys(r.get("window_label", "") for r in results))
    for label in labels:
        subset = [r for r in results if r.get("window_label", "") == label]
        lines += [f"## Окно «{label}»: {subset[0]['window']} токенов", ""]
        lines += window_table(subset) + [""]
        lines += ["Цена и эффект механизмов:", ""] + tradeoff_table(subset) + [""]
        failed = [r for r in subset if not r["success"]]
        if failed:
            lines += ["Причины провала:"] + [
                f"- {r['mode']}: {r['detail'] or r['final_message'][:140] or '; '.join(r['check_errors'][:2]) or r['status']}"
                for r in failed] + [""]
    note = ("Колонки reuse min, разрывы префикса и cacheable (локальная оценка): текстовая стабильность префикса запроса, "
            "а не реальный cache hit провайдера. ")
    if any(r["metrics"]["cached_tokens"] is not None for r in results):
        note += ("Колонки «Cached tokens (API)» и «Cached / input (API)» взяты из поля usage ответов провайдера. "
                 "Как именно провайдер определяет попадание в кэш, зависит от провайдера. ")
    lines += [note + "`Время` включает запуск инструментов.", ""]
    return "\n".join(lines)


def save(results: list[dict], directory: Path, stem: str, title: str) -> None:
    directory.mkdir(exist_ok=True)
    (directory / f"{stem}.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    with (directory / f"{stem}.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FLAT_FIELDS)
        writer.writeheader()
        writer.writerows(flatten(r) for r in results)
    (directory / f"{stem}.md").write_text(markdown_report(results, title), encoding="utf-8")
