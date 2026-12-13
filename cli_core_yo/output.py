"""UX output primitives for stdout/stderr and JSON contracts."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock
from typing import Any, Iterable

from rich.console import Console

from cli_core_yo.errors import ContextNotInitializedError, ContractViolationError
from cli_core_yo.runtime import RuntimeContext, get_context


class _Result:
    """Copied task contexts share one result, nested invocations get their own."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.emitted = False


_result: ContextVar[_Result | None] = ContextVar("cli_core_yo_result", default=None)


@contextmanager
def result_scope() -> Iterator[None]:
    """Bound JSON framing to this invocation, including nested CLI calls."""
    token = _result.set(_Result())
    try:
        yield
    finally:
        _result.reset(token)


def document_emitted() -> bool:
    result = _result.get()
    return result is not None and result.emitted


def _current_context() -> RuntimeContext | None:
    try:
        return get_context()
    except ContextNotInitializedError:
        return None


def _is_json_mode() -> bool:
    ctx = _current_context()
    return ctx is not None and (ctx.json_mode or ctx.jsonl_mode)


def _no_color_enabled() -> bool:
    ctx = _current_context()
    if ctx is not None and getattr(ctx, "no_color", False):
        return True
    return "NO_COLOR" in os.environ


def _console_for(stream: Any) -> Console:
    return Console(
        file=stream,
        highlight=False,
        no_color=_no_color_enabled(),
        stderr=stream is sys.stderr,
    )


def _write_stdout(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def _write_stderr(text: str) -> None:
    sys.stderr.write(text)
    sys.stderr.flush()


def _render_console(stream: Any, renderable: Any) -> None:
    _console_for(stream).print(renderable)


def _json_dump(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _json_ready(data: Any) -> Any:
    if isinstance(data, Mapping):
        return {str(key): _json_ready(value) for key, value in data.items()}
    if isinstance(data, (list, tuple)):
        return [_json_ready(value) for value in data]
    if isinstance(data, set):
        return sorted(_json_ready(value) for value in data)
    if isinstance(data, Path):
        return str(data)
    if data is None or isinstance(data, (str, int, float, bool)):
        return data
    raise TypeError(f"Provide explicit JSON fields for {type(data).__name__}.")


def heading(title: str) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, f"\n[bold cyan]{title}[/bold cyan]\n")


def success(msg: str) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, f"[green]✓[/green] {msg}")


def warning(msg: str) -> None:
    _write_stderr(f"Warning: {msg}\n")


def error(msg: str) -> None:
    _write_stderr(f"Error: {msg}\n")


def action(msg: str) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, f"[cyan]→[/cyan] {msg}")


def detail(msg: str) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, f"   {msg}")


def bullet(msg: str) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, f"   • {msg}")


def print_text(msg: Any) -> None:
    if _is_json_mode():
        return
    text = str(msg)
    _write_stdout(text if text.endswith("\n") else f"{text}\n")


def print_rich(renderable: Any) -> None:
    if _is_json_mode():
        return
    _render_console(sys.stdout, renderable)


def debug(msg: str) -> None:
    ctx = _current_context()
    if ctx is None and "CLI_CORE_YO_DEBUG" not in os.environ:
        return
    if ctx is not None and not getattr(ctx, "debug", False):
        return
    _render_console(sys.stderr, f"[dim]debug[/dim] {msg}")


def emit_json(data: Any) -> None:
    """Write one result document. Streams use emit_jsonl instead."""
    ctx = _current_context()
    if ctx is not None and not ctx.json_mode:
        raise ContractViolationError("emit_json requires --json.")
    document = _json_dump(_json_ready(data)) + "\n"
    result = _result.get()
    if result is None:
        _write_stdout(document)
        return
    with result.lock:
        if result.emitted:
            raise ContractViolationError(
                "Only one result is allowed with --json. Use --jsonl for events."
            )
        _write_stdout(document)
        result.emitted = True


def emit_jsonl(event: Mapping[str, Any]) -> None:
    """Flush one compact object so a long-running command needs no buffering."""
    if not get_context().jsonl_mode:
        raise ContractViolationError("emit_jsonl requires --jsonl.")
    if not isinstance(event, Mapping):
        raise ContractViolationError("Each JSON Lines record must be an object.")
    line = json.dumps(
        _json_ready(event), sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    _write_stdout(line + "\n")


def emit_error_json(code: str, message: str, details: Any | None = None) -> None:
    payload = {
        "error": {
            "code": code,
            "details": _json_ready(details),
            "message": message,
        }
    }
    _write_stderr(json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n")


def emit_prereq_report(
    results: Iterable[Any],
    *,
    heading_text: str = "Prerequisite report",
) -> None:
    results_list = list(results)
    from cli_core_yo.runtime_checks import (
        prereq_report_payload,
        prereq_result_as_dict,
        summarize_prereq_results,
    )

    if _is_json_mode():
        if get_context().jsonl_mode:
            for row in results_list:
                emit_jsonl(prereq_result_as_dict(row))
            return
        emit_json(prereq_report_payload(results_list))
        return

    summary = summarize_prereq_results(results_list)
    heading(heading_text)
    detail(
        "Summary: "
        f"{summary['pass']} pass, {summary['warn']} warn, "
        f"{summary['fail']} fail, {summary['skip']} skip"
    )
    for result in results_list:
        row = prereq_result_as_dict(result)
        status = str(row["status"] or "skip")
        line = f"{row['key']}: {row['summary']}"
        if row["detail"]:
            line = f"{line} ({row['detail']})"
        if status == "pass":
            success(line)
        elif status == "skip":
            detail(line)
        else:
            warning(line)


class CliOutput:
    """Wrapper exposing the module-level output helpers."""

    heading = staticmethod(heading)
    success = staticmethod(success)
    warning = staticmethod(warning)
    error = staticmethod(error)
    action = staticmethod(action)
    detail = staticmethod(detail)
    bullet = staticmethod(bullet)
    print_text = staticmethod(print_text)
    print_rich = staticmethod(print_rich)
    emit_json = staticmethod(emit_json)
    emit_jsonl = staticmethod(emit_jsonl)
    emit_error_json = staticmethod(emit_error_json)
    emit_prereq_report = staticmethod(emit_prereq_report)
    debug = staticmethod(debug)
    info = staticmethod(detail)


ccyo_out = CliOutput()
