"""Run the benchmark with one command:  python run_bench.py

Default: the local benchmark on the context-driven mock LLM (no network) for both scenarios and three context sizes.
Real model: set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL and pass --real (runs modes A and D, results saved separately).

Context sizes (tokens) follow one rule, applied to the measured peak prompt size P_A of mode A (the new harness with
no mechanisms) in the wide window of each scenario:
    wide   = 131072                           - nobody needs to compact
    medium = ceil(P_A / 1024) * 1024          - mode A just fits
    tight  = floor(0.75 * medium / 256) * 256 - mode A cannot fit, the lazy-skills mode still can
(plus the stress size below for the independent scenario)
tests/test_benchmark.py re-measures P_A and fails if these constants no longer follow the rule.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from bench.report import markdown_report, save
from bench.runner import MODES, run_mode
from harness.env import load_dotenv
from harness.llm import LLMConfigError, OpenAIClient

ROOT = Path(__file__).parent
RESULTS_DIR = ROOT / "results"
WINDOWS = {
    "release_audit": {"tight": 10752, "medium": 14336, "wide": 131072},
    "warehouse": {"tight": 6912, "medium": 9216, "wide": 131072},
}
# Stress size (independent scenario only): floor(0.85 * P_B / 256) * 256, where P_B is the peak prompt size of mode B
# (lazy skills, no compaction) in the wide window. It forces compaction in the MIDDLE of the run for the lazy modes;
# the rule-based tight size alone does not, because the lazy prompt is small (compaction fires only on the last request).
STRESS_WINDOWS = {"warehouse": {"stress": 4096}}
OUTPUT = {"release_audit": ("benchmark", "Benchmark: сценарий release_audit (mock-LLM)"),
          "warehouse": ("independent", "Независимая проверка: сценарий warehouse (mock-LLM)")}


def run_scenario(name: str, seed: int | None, windows: dict[str, int] | None = None) -> list[dict]:
    results = []
    for label, window in (windows or WINDOWS[name]).items():
        for mode in MODES:
            print(f"[{name}] window {label} ({window}) mode {mode} ...", flush=True)
            result = run_mode(mode, window, seed, scenario=name)
            result["window_label"] = label
            results.append(result)
    return results


def run_real(scenario: str, window: int, seed: int | None) -> int:
    loaded = load_dotenv(ROOT / ".env")  # optional; real environment variables take precedence
    if loaded:
        print(f"Loaded from .env: {', '.join(loaded)}")
    try:
        client = OpenAIClient.from_env()
    except LLMConfigError as exc:
        print(f"Real benchmark NOT run: {exc}.\nSet LLM_BASE_URL, LLM_API_KEY and LLM_MODEL (see README, section "
              "'Реальный API'), then repeat the command.")
        return 2
    results = []
    for mode in ("A", "D"):
        result = run_mode(mode, window, seed, client, llm_label=f"api:{client.model}", scenario=scenario)
        result["window_label"] = "real"
        results.append(result)
    title = f"Реальный LLM ({client.model}): режимы A и D, сценарий {scenario}"
    save(results, RESULTS_DIR, f"real_{datetime.now():%Y%m%d_%H%M%S}", title)
    print(markdown_report(results, title))
    return 0


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=["release_audit", "warehouse", "all"], default="all")
    parser.add_argument("--seed", type=int, default=None, help="override the scenario seed")
    parser.add_argument("--real", action="store_true", help="run modes A and D against LLM_BASE_URL/LLM_API_KEY/LLM_MODEL")
    parser.add_argument("--real-window", type=int, default=32768, help="context window of the real model, tokens")
    args = parser.parse_args(argv)

    if args.real:
        return run_real("release_audit" if args.scenario == "all" else args.scenario, args.real_window, args.seed)
    for name in (WINDOWS if args.scenario == "all" else [args.scenario]):
        results = run_scenario(name, args.seed)
        stem, title = OUTPUT[name]
        save(results, RESULTS_DIR, stem, title)
        print(markdown_report(results, title))
        if name in STRESS_WINDOWS:
            stress = run_scenario(name, args.seed, STRESS_WINDOWS[name])
            save(stress, RESULTS_DIR, f"{stem}_stress", f"{title}: стресс-размер контекста")
            print(markdown_report(stress, f"{title}: стресс-размер контекста"))
    print("saved to results/")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
