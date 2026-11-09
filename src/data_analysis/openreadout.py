"""Optional, shell-free OpenReadout CLI wrapper with JSON and JSONL support.

The wrapper does not install or start an MCP service and makes no LLM calls.
OpenReadout remains optional: callers must inspect availability and parse
assurance before treating any result as a validated scientific dataset.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Sequence

ALLOWED_ACTIONS = {"info", "check", "preview", "trace", "table", "scans", "spectrum"}

class OpenReadoutUnavailable(RuntimeError):
    """Raised when the optional OpenReadout executable is not available."""

def _find_executable(executable: str | None = None) -> str:
    binary = executable or shutil.which("openreadout") or shutil.which("openreadout.exe")
    if not binary:
        raise OpenReadoutUnavailable(
            "OpenReadout is optional and was not found on PATH; see docs/openreadout.md"
        )
    return binary

def _validate(action: str, timeout_seconds: int, strict: bool) -> None:
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"unsupported OpenReadout action: {action}")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    if strict and action not in {"info", "check"}:
        raise ValueError("--strict is supported only for info/check")

def run_openreadout(
    path: str | Path,
    *,
    action: str = "info",
    extra_args: Sequence[str] = (),
    strict: bool = False,
    timeout_seconds: int = 120,
    executable: str | None = None,
) -> dict[str, Any]:
    """Run one allowed action and return JSON, exit status and diagnostics."""
    _validate(action, timeout_seconds, strict)
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)

    args = [_find_executable(executable), action, str(source)]
    args.extend(str(item) for item in extra_args)
    if strict:
        args.append("--strict")
    args.append("--json")

    completed = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
        shell=False,
    )
    try:
        payload = json.loads(completed.stdout) if completed.stdout.strip() else None
        parse_error = None
    except json.JSONDecodeError as exc:
        payload = None
        parse_error = str(exc)

    ok = (
        completed.returncode == 0
        and isinstance(payload, dict)
        and payload.get("ok", True) is not False
    )
    return {
        "command": args,
        "returncode": completed.returncode,
        "ok": ok,
        "payload": payload,
        "stdout": completed.stdout if payload is None else None,
        "stderr": completed.stderr,
        "json_parse_error": parse_error,
        "status": "parsed" if ok else "partial" if payload is not None else "failed",
    }

def run_openreadout_batch(
    paths: Sequence[str | Path],
    *,
    action: str = "info",
    extra_args: Sequence[str] = (),
    strict: bool = False,
    timeout_seconds: int = 600,
    executable: str | None = None,
) -> dict[str, Any]:
    """Run a JSONL batch and preserve process/per-file failures."""
    _validate(action, timeout_seconds, strict)
    if not paths:
        raise ValueError("at least one input path is required")

    resolved: list[str] = []
    for supplied in paths:
        source = Path(supplied).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(source)
        resolved.append(str(source))

    args = [_find_executable(executable), action, *resolved]
    args.extend(str(item) for item in extra_args)
    if strict:
        args.append("--strict")
    args.append("--jsonl")

    completed = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
        shell=False,
    )
    payloads: list[dict[str, Any]] = []
    parse_errors: list[str] = []
    for line_number, line in enumerate(completed.stdout.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError("JSONL row must be an object")
            payloads.append(item)
        except (json.JSONDecodeError, ValueError) as exc:
            parse_errors.append(f"line {line_number}: {exc}")

    per_file_ok = all(item.get("ok", True) is not False for item in payloads)
    complete_count = len(payloads) == len(resolved)
    ok = completed.returncode == 0 and complete_count and bool(payloads) and per_file_ok and not parse_errors
    return {
        "command": args,
        "returncode": completed.returncode,
        "ok": ok,
        "status": "parsed" if ok else "partial" if payloads else "failed",
        "payloads": payloads,
        "parse_errors": parse_errors,
        "stdout": completed.stdout if parse_errors or not payloads else None,
        "stderr": completed.stderr,
        "requested_files": len(resolved),
        "reported_files": len(payloads),
        "missing_reports": max(0, len(resolved) - len(payloads)),
    }
