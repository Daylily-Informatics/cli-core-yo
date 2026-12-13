"""Tests for cli_core_yo.runtime and runtime_checks."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from cli_core_yo import runtime_checks
from cli_core_yo.errors import ContextNotInitializedError, ContractViolationError
from cli_core_yo.runtime import RuntimeContext, ServiceSettings, get_context, invocation_context
from cli_core_yo.xdg import XdgPaths


def _spec() -> SimpleNamespace:
    return SimpleNamespace(name="test-spec")


def _paths(tmp_path: Path) -> XdgPaths:
    return XdgPaths(
        config=tmp_path / "config",
        data=tmp_path / "data",
        state=tmp_path / "state",
        cache=tmp_path / "cache",
    )


def _backend(name: str, kind: str) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        kind=kind,
        entry_guidance=f"use {name}",
        validation={},
    )


def _runtime_spec(
    backends: list[SimpleNamespace],
    *,
    default_backend: str | None = None,
    guard_mode: str = "enforced",
    allow_skip_check: bool = False,
    prereqs: list[SimpleNamespace] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        supported_backends=backends,
        default_backend=default_backend,
        guard_mode=guard_mode,
        allow_skip_check=allow_skip_check,
        prereqs=list(prereqs or []),
    )


def _prereq(
    key: str,
    kind: str,
    value: object,
    *,
    severity: str = "error",
    applies_to_backends: set[str] | None = None,
    tags: set[str] | None = None,
    success_message: str | None = None,
    failure_message: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        key=key,
        kind=kind,
        value=value,
        severity=severity,
        applies_to_backends=set(applies_to_backends or set()),
        tags=set(tags or set()),
        success_message=success_message,
        failure_message=failure_message,
    )


def _context(tmp_path: Path) -> RuntimeContext:
    return RuntimeContext(
        spec=_spec(), settings=ServiceSettings(_paths(tmp_path), None), command_path=("demo",),
        invocation={"mode": "demo"}, backend=None, runtime_guard_mode="off",
        runtime_check_skipped=False, json_mode=False, jsonl_mode=False, debug=False,
        no_color=False, dry_run=False,
    )


class TestRuntimeContext:
    def test_initialize_full_context(self, tmp_path: Path):
        ctx = _context(tmp_path)
        with invocation_context(ctx):
            assert get_context() is ctx
            assert get_context().invocation == {"mode": "demo"}

    def test_nested_invocation_restores_outer_context(self, tmp_path: Path):
        outer, inner = _context(tmp_path), _context(tmp_path)
        with invocation_context(outer):
            with invocation_context(inner):
                assert get_context() is inner
            assert get_context() is outer

    def test_get_context_before_init_raises(self):
        with pytest.raises(ContextNotInitializedError):
            get_context()

    def test_invocation_ends(self, tmp_path: Path):
        with invocation_context(_context(tmp_path)):
            pass
        with pytest.raises(ContextNotInitializedError):
            get_context()


class TestBackendResolution:
    def test_override_takes_precedence(self):
        runtime = _runtime_spec(
            [_backend("one", "system"), _backend("two", "venv")], default_backend="one"
        )
        resolution = runtime_checks.resolve_backend(runtime, backend_override="two")
        assert resolution.backend_name == "two"
        assert resolution.selected_by == "override"

    def test_default_backend_is_used(self):
        runtime = _runtime_spec([_backend("one", "system")], default_backend="one")
        assert runtime_checks.resolve_backend(runtime).backend_name == "one"

    def test_unknown_override(self):
        with pytest.raises(ContractViolationError):
            runtime_checks.resolve_backend(_runtime_spec([]), backend_override="missing")

    def test_explicit_selection_required(self):
        with pytest.raises(ContractViolationError):
            runtime_checks.resolve_backend(_runtime_spec([_backend("one", "system")]))


class TestPrereqs:
    def test_prereq_applies_respects_backend_and_tags(self) -> None:
        prereq = _prereq(
            "backend-tagged", "binary", "demo", applies_to_backends={"conda"}, tags={"runtime"}
        )

        assert (
            runtime_checks.prereq_applies(prereq, backend_name="conda", command_tags={"runtime"})
            is True
        )
        assert (
            runtime_checks.prereq_applies(prereq, backend_name="system", command_tags={"runtime"})
            is False
        )
        assert (
            runtime_checks.prereq_applies(prereq, backend_name="conda", command_tags={"other"})
            is False
        )
        assert (
            runtime_checks.prereq_applies(prereq, backend_name="conda", command_tags=None) is False
        )

    def test_evaluate_backend_validation_handles_none_and_missing_validation(self) -> None:
        assert runtime_checks.evaluate_backend_validation(None) == []
        assert (
            runtime_checks.evaluate_backend_validation(
                SimpleNamespace(name="system", validation=None)
            )
            == []
        )

    def test_evaluate_backend_validation_builds_checks(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        backend_root = tmp_path / "backend"
        backend_root.mkdir()
        marker = backend_root / "marker.txt"
        marker.write_text("x", encoding="utf-8")

        monkeypatch.setenv("BACKEND_ENV", "1")
        monkeypatch.setattr(
            runtime_checks.shutil, "which", lambda command, path=None: f"/usr/bin/{command}"
        )
        monkeypatch.setattr(
            runtime_checks.subprocess,
            "run",
            lambda command, **kwargs: subprocess.CompletedProcess(
                command, 0, stdout="ok\n", stderr=""
            ),
        )

        backend = SimpleNamespace(
            name="system",
            validation=SimpleNamespace(
                env_vars=("BACKEND_ENV",),
                binaries=("python",),
                files=(str(marker), f"{backend_root}{os.sep}"),
                command_probe=("python", "--version"),
            ),
        )

        results = runtime_checks.evaluate_backend_validation(backend, cwd=tmp_path)

        assert [result.status for result in results] == ["pass", "pass", "pass", "pass", "pass"]
        assert results[2].key == f"system:file:{marker}"
        assert results[3].key.startswith("system:directory:")

    def test_prereq_filtering_and_results(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setattr(
            runtime_checks.shutil,
            "which",
            lambda command, path=None: "/usr/bin/demo" if command == "demo" else None,
        )

        def fake_run(command, **kwargs):
            if command == ["probe-ok"]:
                return subprocess.CompletedProcess(command, 0, stdout="ok\n", stderr="")
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="probe failed\n")

        monkeypatch.setattr(runtime_checks.subprocess, "run", fake_run)

        prereqs = [
            _prereq("binary-ok", "binary", "demo", tags={"runtime"}),
            _prereq("env-ok", "env_var", "DEMO_TOKEN", severity="warn"),
            _prereq("file-missing", "file", tmp_path / "missing.txt"),
            _prereq("skip-backend", "directory", tmp_path, applies_to_backends={"conda"}),
            _prereq("probe-ok", "command_probe", ("probe-ok",)),
            _prereq("import-ok", "python_import", "json"),
        ]

        monkeypatch.setenv("DEMO_TOKEN", "present")
        results = runtime_checks.evaluate_prereqs(
            prereqs,
            backend_name="system",
            command_tags={"runtime"},
            cwd=tmp_path,
        )

        by_key = {result.key: result for result in results}
        assert by_key["binary-ok"].status == "pass"
        assert by_key["env-ok"].status == "pass"
        assert by_key["file-missing"].status == "fail"
        assert by_key["skip-backend"].status == "skip"
        assert by_key["probe-ok"].status == "pass"
        assert by_key["import-ok"].status == "pass"

        summary = runtime_checks.summarize_prereq_results(results)
        assert summary["pass"] == 4
        assert summary["skip"] == 1
        assert summary["fail"] == 1
        assert summary["blocking_failures"] == 1

    def test_warn_severity_does_not_fail_hard(self, tmp_path: Path) -> None:
        prereq = _prereq("missing-optional", "file", tmp_path / "missing.txt", severity="warn")
        result = runtime_checks.evaluate_prereq(prereq, cwd=tmp_path)
        assert result.status == "warn"
        assert result.severity == "warn"

    def test_python_import_failure_returns_failed_result(self) -> None:
        result = runtime_checks.evaluate_prereq(
            _prereq("missing-import", "python_import", "definitely_missing_module")
        )
        assert result.status == "fail"
        assert "Python import failed" in result.summary

    def test_command_probe_failure_reports_status(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setattr(
            runtime_checks.subprocess,
            "run",
            lambda command, **kwargs: subprocess.CompletedProcess(
                command, 1, stdout="out\n", stderr="err\n"
            ),
        )

        result = runtime_checks.evaluate_prereq(
            _prereq("probe-fail", "command_probe", ("demo", "--check")),
            cwd=tmp_path,
        )

        assert result.status == "fail"
        assert result.detail == "Exit status 1"

    def test_command_probe_exception_is_reported(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        def raise_error(command, **kwargs):
            raise OSError("probe exploded")

        monkeypatch.setattr(runtime_checks.subprocess, "run", raise_error)

        result = runtime_checks.evaluate_prereq(
            _prereq("probe-error", "command_probe", ("demo",)),
            cwd=tmp_path,
        )

        assert result.status == "fail"
        assert result.detail == "probe exploded"

    def test_unsupported_prereq_kind_fails(self) -> None:
        prereq = SimpleNamespace(key="weird", kind="unknown", value="x", severity="error")
        result = runtime_checks.evaluate_prereq(prereq)
        assert result.status == "fail"
        assert "Unsupported prereq kind" in result.summary

    def test_prereq_report_payload_is_json_ready(self, tmp_path: Path) -> None:
        result = runtime_checks.PrereqResult(
            key="binary-ok",
            status="pass",
            severity="error",
            summary="Executable available",
            detail="/usr/bin/demo",
        )
        payload = runtime_checks.prereq_report_payload([result])
        assert payload["summary"]["pass"] == 1
        assert payload["results"][0]["key"] == "binary-ok"

    def test_prereq_report_helpers_cover_internal_conversion(self) -> None:
        result = runtime_checks.PrereqResult(
            key="optional",
            status="warn",
            severity="info",
            summary="Optional check missing",
            detail="not configured",
        )

        assert runtime_checks.prereq_result_as_dict(result)["key"] == "optional"
        assert runtime_checks._result_field({"key": "dict-key"}, "key") == "dict-key"
        assert runtime_checks._coerce_command("python -V") == ["python", "-V"]
        assert runtime_checks._coerce_command(42) == ["42"]
        assert runtime_checks._coerce_severity("not-valid") == "error"
