"""Framework commands use the same registry and dispatch as service commands."""

from __future__ import annotations

import os
import sys
from importlib.metadata import version
from typing import Any

import typer

from cli_core_yo import output
from cli_core_yo.config import register_config
from cli_core_yo.errors import ContractViolationError
from cli_core_yo.registry import CommandRegistry
from cli_core_yo.runtime import get_context
from cli_core_yo.runtime_checks import evaluate_policy, prereq_report_payload
from cli_core_yo.spec import CliSpec, CommandPolicy, EnvSpec, RuntimeSpec

_INSPECT = CommandPolicy(mutates_state=False, supports_json=True, runtime_guard="exempt")


def register_builtins(registry: CommandRegistry, spec: CliSpec) -> None:
    _register_version(registry, spec)
    _register_info(registry, spec)
    if spec.config is not None:
        register_config(registry, spec.config)
    if spec.env is not None:
        _register_env_group(registry, spec.env)
    if spec.runtime is not None:
        _register_runtime_group(registry, spec.runtime)


def _version(spec: CliSpec) -> str:
    if spec.version_provider is not None:
        return spec.version_provider()
    return version(spec.dist_name)


def _register_version(registry: CommandRegistry, spec: CliSpec) -> None:
    def _version_callback() -> None:
        version = _version(spec)
        if get_context().json_mode:
            output.emit_json({"app": spec.app_display_name, "version": version})
            return
        output.print_rich(f"{spec.app_display_name} [cyan]{version}[/cyan]")

    registry.add_command(
        None,
        "version",
        _version_callback,
        help_text="Show version.",
        policy=_INSPECT,
        order=0,
    )


def _register_info(registry: CommandRegistry, spec: CliSpec) -> None:
    def _info_callback() -> None:
        ctx = get_context()
        xdg_paths = ctx.settings.xdg_paths
        rows: list[tuple[str, str]] = [
            ("Version", _version(spec)),
            ("Python", sys.version.split()[0]),
            ("Config Dir", str(xdg_paths.config)),
            ("Data Dir", str(xdg_paths.data)),
            ("State Dir", str(xdg_paths.state)),
            ("Cache Dir", str(xdg_paths.cache)),
            ("CLI Core", version("cli-core-yo")),
        ]
        if ctx.config_path is not None:
            rows.append(("Config File", str(ctx.config_path)))
        if ctx.backend_name is not None:
            rows.append(("Runtime Backend", ctx.backend_name))
        for hook in spec.info_hooks:
            rows.extend(hook())

        if ctx.json_mode:
            output.emit_json({key: value for key, value in rows})
            return

        output.heading(f"{spec.app_display_name} Info")
        width = max(len(key) for key, _ in rows)
        for key, value in rows:
            output.print_text(f"  {key:<{width}}  {value}")

    registry.add_command(
        None,
        "info",
        _info_callback,
        help_text="Show system info.",
        policy=_INSPECT,
        order=1,
    )


def _register_env_group(registry: CommandRegistry, env_spec: EnvSpec) -> None:
    registry.add_group("env", help_text="Environment guidance.")

    def _env_status_callback() -> None:
        rows = {
            "active": bool(os.environ.get(env_spec.active_env_var)),
            "active_env_var": env_spec.active_env_var,
            "active_env_value": os.environ.get(env_spec.active_env_var),
            "project_root_env_var": env_spec.project_root_env_var,
            "project_root": os.environ.get(env_spec.project_root_env_var),
            "python": sys.executable,
            "config_dir": str(get_context().settings.xdg_paths.config),
            "preferred_backend": env_spec.preferred_backend,
            "status_fields": {field: os.environ.get(field) for field in env_spec.status_fields},
        }
        if get_context().json_mode:
            output.emit_json(rows)
            return
        if rows["active"]:
            output.success("Environment is active.")
        else:
            output.warning("Environment is not active.")
        output.print_text(f"{env_spec.active_env_var}={rows['active_env_value'] or '(unset)'}")
        output.print_text(f"{env_spec.project_root_env_var}={rows['project_root'] or '(unset)'}")
        output.print_text(f"Python path: {rows['python']}")
        output.print_text(f"Config dir: {rows['config_dir']}")
        if env_spec.preferred_backend:
            output.print_text(f"Preferred backend: {env_spec.preferred_backend}")
        for field in env_spec.status_fields:
            output.print_text(f"{field}: {rows['status_fields'][field] or '(unset)'}")

    registry.add_command(
        "env",
        "status",
        _env_status_callback,
        help_text="Show environment status.",
        policy=CommandPolicy(mutates_state=False, supports_json=True, runtime_guard="exempt"),
    )

    def _env_activate_callback() -> None:
        output.print_text(f"source {env_spec.activate_script_name}")

    registry.add_command(
        "env",
        "activate",
        _env_activate_callback,
        help_text="Print activation guidance.",
        policy=CommandPolicy(mutates_state=False, runtime_guard="exempt"),
    )

    def _env_deactivate_callback() -> None:
        output.print_text(f"source {env_spec.deactivate_script_name}")

    registry.add_command(
        "env",
        "deactivate",
        _env_deactivate_callback,
        help_text="Print deactivation guidance.",
        policy=CommandPolicy(mutates_state=False, runtime_guard="exempt"),
    )

    if env_spec.allow_reset:
        def _env_reset_callback() -> None:
            output.print_text(f"source {env_spec.deactivate_script_name}")
            output.print_text(f"source {env_spec.activate_script_name}")

        registry.add_command(
            "env",
            "reset",
            _env_reset_callback,
            help_text="Print environment reset guidance.",
            policy=CommandPolicy(mutates_state=False, runtime_guard="exempt"),
        )


def _register_runtime_group(registry: CommandRegistry, runtime: RuntimeSpec) -> None:
    registry.add_group("runtime", help_text="Inspect requirements without running a command.")

    def status() -> None:
        ctx = get_context()
        payload = {
            "scope": "environment",
            "backend_name": ctx.backend_name,
            "backend_kind": ctx.backend_kind,
            "config_path": ctx.config_path,
            "guard_mode": runtime.guard_mode,
        }
        if ctx.json_mode:
            output.emit_json(payload)
        else:
            output.heading("Runtime environment")
            for name, value in payload.items():
                output.print_text(f"{name}: {value}")

    def report_target(ctx: typer.Context, command: str, *, explain: bool) -> int:
        target = registry.get_command(tuple(command.split()))
        if target is None:
            raise ContractViolationError(f"Unknown target command: {command!r}")
        invocation = get_context()
        backend = invocation.backend
        if backend is None:
            raise ContractViolationError("No backend selected.")
        options = ctx.find_root().obj
        report = evaluate_policy(
            runtime, backend, target.policy, skip=bool(options.get("skip_runtime_check")),
            config=invocation.settings.config, command_path=target.path,
        )
        payload: dict[str, Any] = {
            "command": " ".join(target.path),
            "backend_name": backend.backend_name,
            "backend_kind": backend.backend_kind,
            "selected_by": backend.selected_by,
            "guard_mode": report.mode,
            "policy": target.policy.runtime_guard,
            "skipped": report.skipped,
            "prereq_tags": sorted(target.policy.prereq_tags),
            "blocked": report.blocked,
            **prereq_report_payload(report.results),
        }
        if explain:
            payload["entry_guidance"] = backend.backend_spec.entry_guidance
            payload["requirements"] = {
                item.key: item.help for item in runtime.prereqs if item.help
                and any(row.key == item.key and row.status != "skip" for row in report.results)
            }
        if invocation.json_mode:
            output.emit_json(payload)
        else:
            output.print_text(f"Command: {command}")
            output.print_text(f"Backend: {backend.backend_name} ({backend.selected_by})")
            output.print_text(f"Guard: {report.mode} ({target.policy.runtime_guard})")
            output.print_text(f"Skipped: {report.skipped}   Blocked: {report.blocked}")
            output.emit_prereq_report(report.results)
            if explain:
                output.print_text(payload["entry_guidance"])
                for name, guidance in payload["requirements"].items():
                    output.print_text(f"{name}: {guidance}")
        return 3 if report.blocked and not explain else 0

    def check(ctx: typer.Context, command: str = typer.Option(..., "--command")) -> int:
        return report_target(ctx, command, explain=False)

    def explain(ctx: typer.Context, command: str = typer.Option(..., "--command")) -> int:
        return report_target(ctx, command, explain=True)

    registry.add_command("runtime", "status", status, policy=_INSPECT, help_text="Describe the environment.")
    registry.add_command("runtime", "check", check, policy=_INSPECT, help_text="Check a named command.")
    registry.add_command("runtime", "explain", explain, policy=_INSPECT, help_text="Explain a named command.")
