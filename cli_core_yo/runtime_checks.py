"""Deterministic backend and prerequisite helpers for runtime enforcement."""

from __future__ import annotations

import importlib
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Iterable, Literal, Mapping, cast

from cli_core_yo.errors import ContractViolationError
from cli_core_yo.spec import (
    CommandPolicy,
    ExecutionBackendSpec,
    PrereqResult,
    ProbeContext,
    RuntimeSpec,
)

if TYPE_CHECKING:
    from cli_core_yo.runtime import ConfigSelection

Severity = Literal["error", "warn", "info"]
Status = Literal["pass", "warn", "fail", "skip"]


@dataclass(frozen=True)
class BackendResolution:
    """Resolved backend metadata for the current invocation."""

    backend_name: str
    backend_kind: str
    backend_spec: ExecutionBackendSpec
    selected_by: Literal["override", "default"]


def resolve_backend(
    runtime_spec: RuntimeSpec, *, backend_override: str | None = None
) -> BackendResolution:
    """Only the caller or a declared default may select a backend."""
    name = backend_override if backend_override is not None else runtime_spec.default_backend
    if name is None:
        raise ContractViolationError("Select a backend with --runtime-backend.")
    for backend in runtime_spec.supported_backends:
        if backend.name == name:
            return BackendResolution(
                name, backend.kind, backend, "override" if backend_override is not None else "default"
            )
    raise ContractViolationError(f"Unknown runtime backend: {name}")


@dataclass(frozen=True)
class RuntimeReport:
    """The same policy decision is used for dispatch and targeted diagnostics."""

    mode: str
    skipped: bool
    results: tuple[PrereqResult, ...]

    @property
    def blocked(self) -> bool:
        return self.mode == "enforced" and any(
            row.status == "fail" and row.severity == "error" for row in self.results
        )


def evaluate_policy(
    runtime: RuntimeSpec | None,
    backend: BackendResolution | None,
    policy: CommandPolicy,
    *,
    skip: bool = False,
    config: ConfigSelection | None = None,
    command_path: tuple[str, ...] | None = None,
) -> RuntimeReport:
    if runtime is None or runtime.guard_mode == "off" or policy.runtime_guard == "exempt":
        return RuntimeReport("off", False, ())
    if backend is None:
        raise ContractViolationError("Missing runtime backend.")
    mode = "advisory" if policy.runtime_guard == "advisory" else runtime.guard_mode
    if skip and not runtime.allow_skip_check:
        raise ContractViolationError("Skipping runtime checks is disabled.")
    if mode == "off" or skip:
        return RuntimeReport(mode, skip and mode != "off", ())
    probe_context = ProbeContext(config, backend, command_path) if command_path else None
    cwd = Path.cwd()
    results = evaluate_backend_validation(
        backend.backend_spec, cwd=cwd, probe_context=probe_context
    )
    results.extend(
        evaluate_prereqs(
            runtime.prereqs, backend_name=backend.backend_name,
            command_tags=policy.prereq_tags, cwd=cwd, probe_context=probe_context,
        )
    )
    return RuntimeReport(mode, False, tuple(results))


def prereq_applies(
    prereq: Any,
    *,
    backend_name: str | None = None,
    command_tags: Iterable[str] | None = None,
) -> bool:
    """Return ``True`` when a prereq should be evaluated for this invocation."""
    backend_filters = set(getattr(prereq, "applies_to_backends", set()) or set())
    if backend_filters and backend_name not in backend_filters:
        return False

    prereq_tags = set(getattr(prereq, "tags", set()) or set())
    command_tags_set = set(command_tags or ())
    if not prereq_tags:
        return True
    if not command_tags_set:
        return False
    return not prereq_tags.isdisjoint(command_tags_set)


def evaluate_backend_validation(
    backend_spec: Any | None,
    *,
    probe_context: ProbeContext | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> list[PrereqResult]:
    """Evaluate a backend's validation hints as prereq-like checks."""
    if backend_spec is None:
        return []

    validation = getattr(backend_spec, "validation", None)
    if validation is None:
        return []

    prereqs: list[SimpleNamespace] = []
    backend_name = getattr(backend_spec, "name", "backend")
    for item in getattr(validation, "env_vars", ()) or ():
        prereqs.append(
            SimpleNamespace(
                key=f"{backend_name}:env:{item}",
                kind="env_var",
                value=item,
                severity="error",
                success_message=f"Backend env var present: {item}",
                failure_message=f"Backend env var missing: {item}",
            )
        )
    for item in getattr(validation, "binaries", ()) or ():
        prereqs.append(
            SimpleNamespace(
                key=f"{backend_name}:binary:{item}",
                kind="binary",
                value=item,
                severity="error",
                success_message=f"Backend executable available: {item}",
                failure_message=f"Backend executable not found: {item}",
            )
        )
    for item in getattr(validation, "files", ()) or ():
        kind = "directory" if str(item).endswith(("/", os.sep)) else "file"
        prereqs.append(
            SimpleNamespace(
                key=f"{backend_name}:{kind}:{item}",
                kind=kind,
                value=str(item).rstrip("/"),
                severity="error",
                success_message=f"Backend path exists: {item}",
                failure_message=f"Backend path missing: {item}",
            )
        )
    probe = getattr(validation, "command_probe", ())
    if probe:
        prereqs.append(
            SimpleNamespace(
                key=f"{backend_name}:probe",
                kind="command_probe",
                value=probe,
                severity="error",
                success_message=f"Backend probe passed for {backend_name}",
                failure_message=f"Backend probe failed for {backend_name}",
            )
        )

    return [
        evaluate_prereq(prereq, env=env, cwd=cwd, probe_context=probe_context)
        for prereq in prereqs
    ]


def evaluate_prereq(
    prereq: Any,
    *,
    probe_context: ProbeContext | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> PrereqResult:
    """Evaluate one prereq spec and return a deterministic result."""
    kind = getattr(prereq, "kind", None)
    value = getattr(prereq, "value", None)
    severity = _coerce_severity(getattr(prereq, "severity", "error"))
    key = getattr(prereq, "key", "unknown")
    success_message = getattr(prereq, "success_message", None)
    failure_message = getattr(prereq, "failure_message", None)

    if kind == "binary":
        command = str(value)
        path_value = None if env is None else env.get("PATH")
        found = shutil.which(command, path=path_value)
        if found:
            return _make_prereq_result(
                key=key,
                status="pass",
                severity=severity,
                summary=success_message or f"Executable available: {command}",
                detail=found,
            )
        return _fail_result(
            key=key,
            severity=severity,
            summary=failure_message or f"Executable not found: {command}",
            detail="Not on PATH",
        )

    if kind == "python_import":
        module_name = str(value)
        try:
            importlib.import_module(module_name)
        except Exception as exc:
            return _fail_result(
                key=key,
                severity=severity,
                summary=failure_message or f"Python import failed: {module_name}",
                detail=str(exc),
            )
        return _make_prereq_result(
            key=key,
            status="pass",
            severity=severity,
            summary=success_message or f"Python import available: {module_name}",
            detail=None,
        )

    env_map = os.environ if env is None else env
    if kind == "env_var":
        env_name = str(value)
        if env_name in env_map and env_map.get(env_name):
            return _make_prereq_result(
                key=key,
                status="pass",
                severity=severity,
                summary=success_message or f"Environment variable present: {env_name}",
                detail=env_name,
            )
        return _fail_result(
            key=key,
            severity=severity,
            summary=failure_message or f"Environment variable missing: {env_name}",
            detail=None,
        )

    if kind == "file":
        path = Path(str(value)).expanduser()
        if path.exists() and path.is_file():
            return _make_prereq_result(
                key=key,
                status="pass",
                severity=severity,
                summary=success_message or f"File exists: {path}",
                detail=str(path),
            )
        return _fail_result(
            key=key,
            severity=severity,
            summary=failure_message or f"File missing: {path}",
            detail=str(path),
        )

    if kind == "directory":
        path = Path(str(value)).expanduser()
        if path.exists() and path.is_dir():
            return _make_prereq_result(
                key=key,
                status="pass",
                severity=severity,
                summary=success_message or f"Directory exists: {path}",
                detail=str(path),
            )
        return _fail_result(
            key=key,
            severity=severity,
            summary=failure_message or f"Directory missing: {path}",
            detail=str(path),
        )

    if kind == "command_probe":
        if callable(value):
            if probe_context is None:
                raise ContractViolationError(f"Command probe {key} requires a target context.")
            value = value(probe_context)
            if not isinstance(value, tuple) or not value or any(
                not isinstance(arg, str) or not arg.strip() for arg in value
            ):
                raise ContractViolationError(
                    f"Command probe {key} must return a non-empty tuple of non-empty strings."
                )
        command_argv = _coerce_command(value)
        try:
            completed = subprocess.run(
                command_argv,
                cwd=cwd,
                env=dict(env_map),
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as exc:
            return _fail_result(
                key=key,
                severity=severity,
                summary=failure_message or f"Command probe failed: {key}",
                detail=str(exc),
            )

        if completed.returncode == 0:
            detail = None
            return _make_prereq_result(
                key=key,
                status="pass",
                severity=severity,
                summary=success_message or f"Command probe passed: {key}",
                detail=detail,
            )

        detail = f"Exit status {completed.returncode}"
        return _fail_result(
            key=key,
            severity=severity,
            summary=failure_message or f"Command probe failed: {key}",
            detail=detail,
        )

    return _fail_result(
        key=key,
        severity=severity,
        summary=failure_message or f"Unsupported prereq kind: {kind}",
        detail=None,
    )


def evaluate_prereqs(
    prereqs: Iterable[Any],
    *,
    probe_context: ProbeContext | None = None,
    backend_name: str | None = None,
    command_tags: Iterable[str] | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
) -> list[PrereqResult]:
    """Evaluate all prereqs that apply to this invocation."""
    results: list[PrereqResult] = []
    for prereq in prereqs:
        if prereq_applies(prereq, backend_name=backend_name, command_tags=command_tags):
            results.append(evaluate_prereq(prereq, env=env, cwd=cwd, probe_context=probe_context))
            continue
        results.append(
            _make_prereq_result(
                key=getattr(prereq, "key", "unknown"),
                status="skip",
                severity=_coerce_severity(getattr(prereq, "severity", "error")),
                summary="Skipped by backend/tag filter.",
                detail=None,
            )
        )
    return results


def summarize_prereq_results(results: Iterable[Any]) -> dict[str, int]:
    """Return deterministic prereq counts for reporting."""
    counts = {"pass": 0, "warn": 0, "fail": 0, "skip": 0}
    for result in results:
        status = _result_field(result, "status")
        if status in counts:
            counts[status] += 1
    counts["total"] = sum(counts.values())
    counts["blocking_failures"] = sum(
        1
        for result in results
        if _result_field(result, "status") == "fail"
        and _result_field(result, "severity") == "error"
    )
    return counts


def prereq_report_payload(results: Iterable[Any]) -> dict[str, Any]:
    """Return a JSON-ready prereq report payload."""
    results_list = [prereq_result_as_dict(result) for result in results]
    return {
        "results": results_list,
        "summary": summarize_prereq_results(results_list),
    }


def prereq_result_as_dict(result: Any) -> dict[str, Any]:
    """Convert a prereq result-like object into a JSON-safe mapping."""
    return {
        "key": _result_field(result, "key"),
        "status": _result_field(result, "status"),
        "severity": _result_field(result, "severity"),
        "summary": _result_field(result, "summary"),
        "detail": _result_field(result, "detail"),
    }


def _coerce_command(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    if isinstance(value, str):
        return shlex.split(value)
    return [str(value)]


def _result_field(result: Any, name: str) -> Any:
    if isinstance(result, dict):
        return result.get(name)
    return getattr(result, name, None)


def _make_prereq_result(
    *,
    key: str,
    status: Status,
    severity: Severity,
    summary: str,
    detail: str | None,
) -> PrereqResult:
    return PrereqResult(
        key=key,
        status=status,
        severity=severity,
        summary=summary,
        detail=detail,
    )


def _fail_result(
    *,
    key: str,
    severity: Severity,
    summary: str,
    detail: str | None,
) -> PrereqResult:
    status: Status = "fail" if severity == "error" else "warn"
    return _make_prereq_result(
        key=key,
        status=status,
        severity=severity,
        summary=summary,
        detail=detail,
    )


def _coerce_severity(value: Any) -> Severity:
    if value in {"error", "warn", "info"}:
        return cast(Severity, value)
    return "error"
