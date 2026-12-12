"""Tools, argument validation, and the executor that decides who sees which failure.

Failure routing:
  * ToolError / non-zero exit / invalid arguments -> shown to the model (it can fix them).
  * Unknown tool, malformed JSON, timeouts, policy violations, internal tool crashes
    -> detected by the harness; the model only gets a short, non-diagnostic notice so the
    history stays valid, and repeated occurrences abort the run (see Agent).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger("harness.tools")

OK = "ok"
TOOL_ERROR = "tool_error"
HARNESS_ERROR = "harness_error"


class ToolError(Exception):
    """A failure the model can act on. The message is shown to the model."""


class PolicyViolation(Exception):
    """The call was blocked by the harness security policy."""


class ToolTimeout(Exception):
    """The command exceeded its time limit and was killed."""


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., ToolResult | str]

    def schema(self) -> dict:
        return {"type": "function",
                "function": {"name": self.name, "description": self.description,
                             "parameters": self.parameters}}


@dataclass(frozen=True)
class ToolOutcome:
    text: str
    status: str  # OK | TOOL_ERROR | HARNESS_ERROR


_JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
               "array": list, "object": dict}


def validate_arguments(schema: dict, arguments: dict) -> list[str]:
    """Minimal JSON-schema check (required, unknown properties, primitive types)."""
    problems = []
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in arguments:
            problems.append(f"missing required argument '{name}'")
    for name, value in arguments.items():
        if name not in properties:
            problems.append(f"unexpected argument '{name}' (allowed: {', '.join(properties) or 'none'})")
            continue
        expected = _JSON_TYPES.get(properties[name].get("type", ""))
        if expected and (not isinstance(value, expected) or (isinstance(value, bool) and expected is not bool)):
            problems.append(f"argument '{name}' must be of type {properties[name]['type']}")
    return problems


def truncate_output(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n[... {omitted} chars truncated ...]\n{text[-tail:]}"


_SECRET_PATTERNS = [
    (re.compile(r"(?i)\b([\w-]*(?:key|token|secret|password)[\w-]*)(\s*[=:]\s*)\S+"), r"\1\2[REDACTED]"),
    (re.compile(r"(?i)bearer\s+\S+"), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "[REDACTED]"),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class ToolExecutor:
    def __init__(self, tools: list[Tool], *, max_output_chars: int = 8000) -> None:
        self._tools = {tool.name: tool for tool in tools}
        self.max_output_chars = max_output_chars

    def schemas(self) -> list[dict]:
        return [tool.schema() for tool in self._tools.values()]

    def execute(self, name: str, raw_arguments: str | dict | None) -> ToolOutcome:
        tool = self._tools.get(name)
        if tool is None:
            return ToolOutcome(f"Error: unknown tool '{name}'. Available tools: {', '.join(self._tools)}.",
                               HARNESS_ERROR)
        arguments = self._parse_arguments(raw_arguments)
        if arguments is None:
            return ToolOutcome("Error: tool arguments are not a valid JSON object. "
                               "Re-send the call with valid JSON.", HARNESS_ERROR)
        problems = validate_arguments(tool.parameters, arguments)
        if problems:
            return ToolOutcome(f"Error: invalid arguments for '{name}': " + "; ".join(problems), TOOL_ERROR)
        try:
            result = tool.fn(**arguments)
        except ToolError as exc:
            return ToolOutcome(f"Error: {exc}", TOOL_ERROR)
        except PolicyViolation as exc:
            return ToolOutcome(f"Error: blocked by security policy ({exc}).", HARNESS_ERROR)
        except ToolTimeout as exc:
            return ToolOutcome(f"Error: {exc}", HARNESS_ERROR)
        except Exception:  # a bug in the tool itself; the model cannot fix it
            reference = uuid.uuid4().hex[:8]
            log.error("tool %s crashed (ref %s)", name, reference)
            log.debug("traceback (ref %s):\n%s", reference, redact(traceback.format_exc()))
            return ToolOutcome(f"Error: internal failure in tool '{name}' (ref {reference}). "
                               "This is not caused by your input.", HARNESS_ERROR)
        if isinstance(result, str):
            result = ToolResult(result)
        text = truncate_output(result.text, self.max_output_chars)
        return ToolOutcome(text, TOOL_ERROR if result.is_error else OK)

    @staticmethod
    def _parse_arguments(raw: str | dict | None) -> dict | None:
        if raw is None or raw == "":
            return {}
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None


# --- bash -------------------------------------------------------------------------------

# Defense in depth only: a deny-list is trivially bypassable and is NOT a sandbox.
_DENY_PATTERNS = [
    (re.compile(r"\brm\s+(-\w+\s+)*(/|~|\$HOME)(\s|$)"), "recursive delete of root or home"),
    (re.compile(r"\bmkfs\b"), "filesystem formatting"),
    (re.compile(r"\bdd\s+if=.*\bof=/dev/"), "raw device write"),
    (re.compile(r":\(\)\s*\{"), "fork bomb"),
    (re.compile(r"(?i)\bformat\s+[a-z]:"), "drive formatting"),
    (re.compile(r"(?i)\bdel\s+/[sq]\b.*\b[a-z]:\\"), "recursive drive delete"),
    (re.compile(r"\bshutdown\b"), "system shutdown"),
    (re.compile(r"\b(curl|wget)\b[^|]*\|\s*(sh|bash)\b"), "pipe from network to shell"),
]
MAX_CAPTURE_BYTES = 64 * 1024  # per stream; the rest is dropped while the process is still drained
_SECRET_ENV = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH)")


def check_command(command: str) -> None:
    for pattern, reason in _DENY_PATTERNS:
        if pattern.search(command):
            raise PolicyViolation(reason)


def sanitized_env() -> dict[str, str]:
    """Environment for child processes without anything that looks like a credential."""
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    env["PYTHONUTF8"] = "1"
    return env


def _kill_tree(process: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass


def find_windows_bash() -> str | None:
    """Git Bash on Windows. System32\bash.exe is the WSL launcher and is deliberately not used."""
    roots = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")]
    candidates = [shutil.which("bash")] + [str(Path(root) / "Git" / "bin" / "bash.exe") for root in roots if root]
    return next((c for c in candidates if c and "system32" not in c.lower() and Path(c).is_file()), None)


class _BoundedCapture:
    """Keeps the first `head_limit` and the last `tail_limit` bytes of a stream, counting what was dropped."""

    def __init__(self, head_limit: int, tail_limit: int) -> None:
        self._head_limit, self._tail_limit = head_limit, tail_limit
        self._head, self._tail = bytearray(), bytearray()
        self.dropped = 0

    def feed(self, chunk: bytes) -> None:
        room = self._head_limit - len(self._head)
        if room > 0:
            self._head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self._tail += chunk
            excess = len(self._tail) - self._tail_limit
            if excess > 0:
                del self._tail[:excess]
                self.dropped += excess

    def text(self) -> str:
        marker = f"\n[... {self.dropped} bytes dropped ...]\n" if self.dropped else ""
        text = (self._head + marker.encode() + self._tail).decode("utf-8", errors="replace")
        return text.replace("\r\n", "\n")


def _pump(stream, capture: _BoundedCapture) -> None:
    while chunk := stream.read1(65536):
        capture.feed(chunk)


def run_command(command: str, cwd: Path, timeout_s: float) -> ToolResult:
    check_command(command)
    options: dict = {"cwd": cwd, "env": sanitized_env(), "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    bash = find_windows_bash() if os.name == "nt" else None
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    # Without Git Bash on Windows the command falls back to cmd.exe (POSIX syntax will not work there).
    process = subprocess.Popen([bash, "-c", command] if bash else command, shell=not bash, **options)
    captures = [_BoundedCapture(MAX_CAPTURE_BYTES, MAX_CAPTURE_BYTES) for _ in range(2)]  # memory stays bounded
    readers = [threading.Thread(target=_pump, args=(stream, capture), daemon=True)
               for stream, capture in zip((process.stdout, process.stderr), captures)]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise ToolTimeout(f"command timed out after {timeout_s:g}s and was killed") from None
    finally:
        for reader in readers:  # a leftover grandchild may keep a pipe open: do not wait for it forever
            reader.join(timeout=5)
    stdout, stderr = (capture.text() for capture in captures)
    text = f"Exit code: {process.returncode}\n{stdout}"
    if stderr:
        text += f"\nSTDERR:\n{stderr}"
    return ToolResult(text, is_error=process.returncode != 0)


def make_bash_tool(workdir: Path, timeout_s: float = 120) -> Tool:
    def bash(command: str) -> ToolResult:
        return run_command(command, workdir, timeout_s)

    return Tool("bash", "Execute a shell command (bash when available) in the working directory and return the output.",
                {"type": "object",
                 "properties": {"command": {"type": "string", "description": "The shell command to execute."}},
                 "required": ["command"]}, bash)
