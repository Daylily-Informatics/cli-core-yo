"""Config built-ins project only declared fields and separate planning from writes."""

from __future__ import annotations

import importlib.resources
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import click
import typer

from cli_core_yo import output
from cli_core_yo.errors import ContractViolationError
from cli_core_yo.registry import CommandRegistry, Plan
from cli_core_yo.runtime import ConfigSelection, get_context
from cli_core_yo.spec import CommandPolicy, ConfigSpec

_READ = CommandPolicy(mutates_state=False, supports_json=True, runtime_guard="exempt")


@dataclass(frozen=True)
class _Write:
    path: Path
    template: bytes
    overwrite: bool
    backup: bool
    confirm: bool


def _selected() -> ConfigSelection:
    selection = get_context().settings.config
    if selection is None:
        raise ContractViolationError("No configuration source selected.")
    return selection


def _resolve_template(config_spec: ConfigSpec) -> bytes:
    if config_spec.template_bytes is not None:
        return config_spec.template_bytes
    if config_spec.template_resource is not None:
        pkg, resource_name = config_spec.template_resource
        ref = importlib.resources.files(pkg).joinpath(resource_name)
        return ref.read_bytes()
    raise ValueError("ConfigSpec has no template source")


def _apply_write(change: _Write) -> None:
    if change.confirm and not typer.confirm("Reset config to template? This overwrites the current file."):
        output.action("Aborted.")
        return
    path = change.path
    if change.backup:
        stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = path.with_name(f"{path.name}.{stamp}.bak")
        shutil.copy2(path, backup)
        output.print_text(f"Backup: {backup}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb" if change.overwrite else "xb") as stream:
        stream.write(change.template)
    output.print_text(f"Wrote {path}")


def register_config(registry: CommandRegistry, config: ConfigSpec) -> None:
    registry.add_group("config", help_text="Configuration management.")

    def show_path() -> None:
        selected = _selected()
        if get_context().json_mode:
            output.emit_json({
                "config_path": selected.path, "source": selected.source,
                "original": selected.original, "env_var": selected.env_var,
            })
        else:
            output.print_text(selected.path)

    registry.add_command("config", "path", show_path, help_text="Show the selected file.", policy=_READ)

    if config.template_bytes is not None or config.template_resource is not None:
        def plan_init(force: bool = typer.Option(False, "--force", help="Overwrite the file.")) -> Plan[_Write]:
            path = _selected().path
            exists = path.exists()
            if exists and not force:
                raise click.ClickException(f"Config file already exists: {path}")
            return Plan(
                _Write(path, _resolve_template(config), force, False, False),
                {"Write template": path, "Overwrite": exists},
            )

        def plan_reset(yes: bool = typer.Option(False, "--yes", help="Skip confirmation.")) -> Plan[_Write]:
            path = _selected().path
            exists = path.exists()
            return Plan(
                _Write(path, _resolve_template(config), exists, exists, exists and not yes),
                {"Reset to template": path, "Back up existing file": exists},
            )

        registry.add_command(
            "config", "init", plan_init, apply=_apply_write, help_text="Write the template.",
            policy=CommandPolicy(mutates_state=True, runtime_guard="exempt"),
        )
        registry.add_command(
            "config", "reset", plan_reset, apply=_apply_write, help_text="Restore the template.",
            policy=CommandPolicy(mutates_state=True, interactive=True, runtime_guard="exempt"),
        )

    display = config.display
    if display is not None:
        def show() -> None:
            path = _selected().path
            try:
                fields = display(path)
            except FileNotFoundError as exc:
                raise click.ClickException(f"Missing configuration input: {exc.filename}") from exc
            if not isinstance(fields, dict):
                raise ContractViolationError("Config display must return a dictionary of safe fields.")
            if get_context().json_mode:
                output.emit_json(fields)
            else:
                for key, value in fields.items():
                    output.print_text(f"{key}: {value}")

        registry.add_command(
            "config", "show", show, help_text="Show approved configuration fields.", policy=_READ
        )

    validator = config.validator
    if validator is not None:
        def validate() -> int:
            path = _selected().path
            try:
                contents = path.read_text(encoding="utf-8")
            except FileNotFoundError as exc:
                raise click.ClickException(f"Config file not found: {path}") from exc
            errors = validator(contents)
            if get_context().json_mode:
                output.emit_json({"config_path": path, "ok": not errors, "errors": errors})
            elif errors:
                output.error("Config validation failed.")
                for message in errors:
                    output.error(message)
            else:
                output.success("Config is valid.")
            return 1 if errors else 0

        registry.add_command(
            "config", "validate", validate, help_text="Validate the config file.", policy=_READ
        )

    def edit() -> int:
        if not sys.stdin.isatty():
            raise click.ClickException("Cannot edit config: not an interactive terminal.")
        path = _selected().path
        if not path.is_file():
            raise click.ClickException(f"Config file not found: {path}")
        editor = shlex.split(os.environ.get("EDITOR", ""))
        if not editor:
            raise click.ClickException("Set EDITOR to edit the configuration.")
        return subprocess.run([*editor, str(path)], check=False).returncode

    registry.add_command(
        "config", "edit", edit, help_text="Open the selected file with EDITOR.",
        policy=CommandPolicy(mutates_state=True, interactive=True, runtime_guard="exempt"),
    )
