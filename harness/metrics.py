"""Run metrics and the local prefix-stability tracker.

Prefix stability is computed on the serialized request text. It shows whether the request prefix
stays byte-identical between consecutive calls, which is a *necessary* condition for provider-side
prefix caching. It does NOT measure real KV-cache hits: that depends on the provider and model.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from harness.llm import LLMClient, LLMResponse, Usage
from harness.tokens import TOKENIZER, count_request_tokens, count_tokens, serialize_request
from harness.tools import HARNESS_ERROR, OK


class PrefixTracker:
    def __init__(self) -> None:
        self._previous: str | None = None
        self._stable: str | None = None
        self.stable_intact = True
        self.ratios: list[float] = []
        self.reusable_chars = 0
        self.total_chars = 0

    def observe(self, messages: list[dict], tools: list[dict]) -> float | None:
        """Record a request; returns the share of the previous request kept as prefix (None for the first)."""
        text = serialize_request(messages, tools)
        stable = serialize_request(messages[:2], tools)  # tools + system prompt + first user message
        if self._stable is None:
            self._stable = stable
        elif not text.startswith(self._stable):
            self.stable_intact = False
        ratio = None
        if self._previous is not None:
            common = len(os.path.commonprefix([self._previous, text]))
            ratio = common / len(self._previous)
            self.ratios.append(ratio)
            self.reusable_chars += common
        self.total_chars += len(text)
        self._previous = text
        return ratio

    def summary(self) -> dict:
        ratios = self.ratios
        return {
            "stable_prefix_intact": self.stable_intact,
            "reuse_mean": round(sum(ratios) / len(ratios), 4) if ratios else None,
            "reuse_min": round(min(ratios), 4) if ratios else None,
            "cache_breaks": sum(1 for r in ratios if r < 1.0),
            "cacheable_share": round(self.reusable_chars / self.total_chars, 4) if self.total_chars else None,
        }


@dataclass
class RequestRecord:
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int | None
    source: str
    latency_s: float = 0.0
    api_total_tokens: int | None = None


@dataclass
class RunMetrics:
    requests: list[RequestRecord] = field(default_factory=list)
    tool_calls: int = 0
    tool_errors: int = 0  # non-zero exit codes, invalid arguments, tool-reported failures
    harness_errors: int = 0  # unknown tool, malformed JSON, timeout, policy, internal crash
    compactions: list[dict] = field(default_factory=list)
    skills_loaded: list[str] = field(default_factory=list)
    tracker: PrefixTracker = field(default_factory=PrefixTracker)
    started: float = field(default_factory=time.perf_counter)

    def record_tool(self, status: str) -> None:
        self.tool_calls += 1
        if status == HARNESS_ERROR:
            self.harness_errors += 1
        elif status != OK:
            self.tool_errors += 1

    def record_compaction(self, tokens_before: int, tokens_after: int, messages_before: int,
                          messages_after: int) -> None:
        self.compactions.append({"tokens_before": tokens_before, "tokens_after": tokens_after,
                                 "messages_before": messages_before, "messages_after": messages_after,
                                 "before_request": len(self.requests) + 1})

    def summary(self) -> dict:
        cached = [r.cached_tokens for r in self.requests if r.cached_tokens is not None]
        input_tokens = sum(r.prompt_tokens for r in self.requests)
        output_tokens = sum(r.completion_tokens for r in self.requests)
        return {
            "requests": len(self.requests),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cached_tokens": sum(cached) if cached else None,
            "api_total_tokens": (sum(r.api_total_tokens for r in self.requests)
                                 if self.requests and all(r.api_total_tokens is not None for r in self.requests) else None),
            "peak_prompt_tokens": max((r.prompt_tokens for r in self.requests), default=0),
            "mean_prompt_tokens": round(input_tokens / len(self.requests)) if self.requests else 0,
            "llm_latency_s": round(sum(r.latency_s for r in self.requests), 3),
            "token_sources": sorted({r.source for r in self.requests}),
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "harness_errors": self.harness_errors,
            "compactions": len(self.compactions),
            "compaction_tokens_removed": sum(c["tokens_before"] - c["tokens_after"] for c in self.compactions),
            "compaction_before_requests": [c["before_request"] for c in self.compactions],
            "skills_loaded": len(self.skills_loaded),
            "skills_distinct": len(set(self.skills_loaded)),
            "prefix": self.tracker.summary(),
            "wall_time_s": round(time.perf_counter() - self.started, 3),
        }


class MeteredLLM:
    """Wraps any LLMClient: records usage and prefix stability for every request."""

    def __init__(self, inner: LLMClient, metrics: RunMetrics) -> None:
        self.inner = inner
        self.metrics = metrics

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.metrics.tracker.observe(messages, tools)
        started = time.perf_counter()
        response = self.inner.chat(messages, tools)
        latency = time.perf_counter() - started
        usage = response.usage
        if usage is None:  # provider did not report usage: fall back to a local, labelled estimate
            completion = count_tokens(response.content + "".join(
                c["function"]["name"] + c["function"]["arguments"] for c in response.tool_calls))
            usage = Usage(count_request_tokens(messages, tools), completion, None, f"local:{TOKENIZER}")
            response = LLMResponse(response.content, response.tool_calls, usage)
        self.metrics.requests.append(
            RequestRecord(usage.prompt_tokens, usage.completion_tokens, usage.cached_tokens, usage.source, latency,
                          usage.total_tokens))
        return response
