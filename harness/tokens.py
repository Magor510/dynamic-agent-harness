"""Local token counting. Uses tiktoken when available, otherwise a chars/4 estimate.

These are local counts, not provider usage. Callers must label them accordingly.
"""
from __future__ import annotations

import json

try:
    import tiktoken

    _ENCODING = tiktoken.get_encoding("cl100k_base")
    TOKENIZER = "tiktoken:cl100k_base"
except Exception:  # package missing, or vocabulary not downloadable offline
    _ENCODING = None
    TOKENIZER = "estimate:chars/4"


def count_tokens(text: str) -> int:
    if _ENCODING is not None:
        return len(_ENCODING.encode(text, disallowed_special=()))
    return (len(text) + 3) // 4


def serialize_message(message: dict) -> str:
    return json.dumps(message, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def serialize_request(messages: list[dict], tools: list[dict]) -> str:
    """Canonical request text in provider cache order: tools, then messages."""
    parts = [json.dumps(tools, sort_keys=True, ensure_ascii=False, separators=(",", ":"))]
    parts.extend(serialize_message(m) for m in messages)
    return "\n".join(parts)


def count_request_tokens(messages: list[dict], tools: list[dict]) -> int:
    return count_tokens(serialize_request(messages, tools))
