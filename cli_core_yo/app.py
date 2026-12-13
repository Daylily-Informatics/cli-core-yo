"""Build a CLI from registered commands and dispatch the parsed leaf."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

import click
import typer

from cli_core_yo import output
from cli_core_yo.builtins import register_builtins
from cli_core_yo.errors import CliCoreYoError, ContractViolationError, RuntimeValidationError, SpecValidationError
from cli_core_yo.plugins import load_plugins
from cli_core_yo.registry import CommandRegistration, CommandRegistry, Plan
from cli_core_yo.runner import command_status, run
from cli_core_yo.runtime import RuntimeContext, invocation_context, service_settings
from cli_core_yo.runtime_checks import evaluate_policy, prereq_report_payload, resolve_backend
from cli_core_yo.spec import CliSpec, ContextOptionSpec, OutputSpec

__all__ = ["CliApp", "create_app", "root_option_flags", "run"]


class CliApp(typer.Typer):
    """The Typer application and the public registration data it was built from."""

    def __init__(self, spec: CliSpec, registry: CommandRegistry) -> None:
        super().__init__(
            name=spec.prog_name,
            cls=registry.group_type(),
            help=spec.root_help,
            add_completion=True,
            no_args_is_help=True,
            rich_markup_mode="rich",
            context_settings={"help_option_names": ["--help"]},
        )
        self.spec = spec
        self.registry = registry


def create_app(spec: CliSpec) -> CliApp:
    """Build the parser without resolving configuration or creating directories."""
    _validate_spec(spec)
    registry = CommandRegistry()
    register_builtins(registry, spec)
    registry._mark_builtins()
    load_plugins(registry, spec)
    registry.freeze()
    app = CliApp(spec, registry)

    def root(ctx: typer.Context, **options: Any) -> None:
        # Keep the parsed selectors on this invocation, including embedded calls.
        ctx.obj = options

    root.__signature__ = _root_callback_signature(spec)  # type: ignore[attr-defined]
    app.callback()(root)

    def dispatch(entry: CommandRegistration, ctx: click.Context, invoke: Callable[[], Any]) -> int:
        options = ctx.find_root().obj
        try:
            return _dispatch(spec, entry, options, invoke)
        except CliCoreYoError as exc:
            if options.get("json") or options.get("jsonl"):
                extra = getattr(exc, "details", None)
                details: dict[str, Any] = {}
                if isinstance(extra, Mapping):
                    details.update(extra)
                elif extra is not None:
                    details["detail"] = extra
                details["command"] = " ".join(entry.path)
                output.emit_error_json(exc.error_code, str(exc), details)
            else:
                output.error(str(exc))
            return exc.exit_code

    registry.bind(app, dispatch)
    return app


def _dispatch(
    spec: CliSpec, entry: CommandRegistration, options: dict[str, Any], invoke: Callable[[], Any]
) -> int:
    policy = entry.policy
    json_mode = bool(options.get("json"))
    jsonl_mode = bool(options.get("jsonl"))
    dry_run = bool(options.get("dry_run"))
    if json_mode and jsonl_mode:
        raise ContractViolationError("Choose either --json or --jsonl.")
    if json_mode and not policy.supports_json:
        raise ContractViolationError("This command does not support --json.")
    if jsonl_mode and not policy.supports_jsonl:
        raise ContractViolationError("This command does not support --jsonl.")
    if dry_run and not entry.supports_dry_run:
        raise ContractViolationError("This command does not support --dry-run.")

    settings = service_settings(spec, config=options.get("config"))
    backend = None
    if spec.runtime is not None:
        backend = resolve_backend(spec.runtime, backend_override=options.get("runtime_backend"))
    skip = bool(options.get("skip_runtime_check"))
    report = evaluate_policy(
        spec.runtime, backend, policy, skip=skip, config=settings.config, command_path=entry.path
    )
    context = RuntimeContext(
        spec=spec, settings=settings, command_path=entry.path,
        invocation=MappingProxyType(_invocation_values(spec, options)),
        backend=backend,
        runtime_guard_mode=report.mode,
        runtime_check_skipped=report.skipped,
        json_mode=json_mode, jsonl_mode=jsonl_mode,
        debug=bool(options.get("debug")), no_color=bool(options.get("no_color")),
        dry_run=dry_run,
    )
    with invocation_context(context), output.result_scope():
        if report.blocked and (json_mode or jsonl_mode):
            raise RuntimeValidationError(
                "Runtime validation failed.", details=prereq_report_payload(report.results)
            )
        for row in report.results:
            if row.status in {"warn", "fail"}:
                output.warning(f"{row.key}: {row.summary}")
        if report.blocked:
            return 3
        try:
            status = _invoke(entry, context, invoke)
        except (click.exceptions.Exit, SystemExit) as exc:
            # Only explicit successes join the normal result contract. Leave
            # failures and SystemExit messages to the existing exit handlers.
            code = exc.code if isinstance(exc, SystemExit) else exc.exit_code
            if code is not None and (not isinstance(code, int) or code != 0):
                raise
            status = 0
        if json_mode and status == 0 and not output.document_emitted():
            raise ContractViolationError("A successful --json command must emit a document.")
        return status


def _invoke(
    entry: CommandRegistration, context: RuntimeContext, invoke: Callable[[], Any]
) -> int:
    value = invoke()
    if entry.apply is not None:
        if not isinstance(value, Plan):
            raise ContractViolationError("The planner must return Plan(value, preview).")
        if context.dry_run:
            _preview(context, value)
            return 0
        value = entry.apply(value.value)
    return command_status(value)


def _preview(context: RuntimeContext, plan: Plan[Any]) -> None:
    if context.json_mode:
        output.emit_json(dict(plan.preview))
    elif context.jsonl_mode:
        output.emit_jsonl(plan.preview)
    else:
        output.heading("Dry-run plan")
        for name, value in plan.preview.items():
            output.print_text(f"{name}: {value}")


def _effective_output_spec(spec: CliSpec) -> OutputSpec:
    return spec.output or OutputSpec()


def _validate_spec(spec: CliSpec) -> None:
    output_spec = _effective_output_spec(spec)
    reserved_flags = _reserved_option_flags(spec, output_spec)
    reserved_names = {
        "json",
        "jsonl",
        "dry_run",
        "no_color",
        "debug",
        "config",
        "runtime_backend",
        "skip_runtime_check",
    }

    if spec.context is not None:
        seen_names: set[str] = set()
        seen_flags: set[str] = set()
        for option in spec.context.options:
            if option.name in reserved_names:
                raise SpecValidationError(f"context option name '{option.name}' is reserved")
            if option.name in seen_names:
                raise SpecValidationError(f"duplicate context option name '{option.name}'")
            seen_names.add(option.name)
            for flag in option.option_flags:
                if flag in reserved_flags:
                    raise SpecValidationError(f"context option flag '{flag}' is reserved")
                if flag in seen_flags:
                    raise SpecValidationError(f"duplicate context option flag '{flag}'")
                seen_flags.add(flag)

    if spec.runtime is not None:
        backends = spec.runtime.supported_backends
        if not backends:
            raise SpecValidationError("runtime.supported_backends must not be empty")
        backend_names = [backend.name for backend in backends]
        if len(backend_names) != len(set(backend_names)):
            raise SpecValidationError(
                "runtime.supported_backends contains duplicate backend names"
            )
        if (
            spec.runtime.default_backend is not None
            and spec.runtime.default_backend not in backend_names
        ):
            raise SpecValidationError(
                "runtime.default_backend must be declared in supported_backends"
            )
        prereq_keys = [prereq.key for prereq in spec.runtime.prereqs]
        if len(prereq_keys) != len(set(prereq_keys)):
            raise SpecValidationError("runtime.prereqs contains duplicate prereq keys")


def _root_callback_signature(spec: CliSpec) -> inspect.Signature:
    output_spec = _effective_output_spec(spec)
    params = [
        inspect.Parameter(
            "ctx",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            annotation=typer.Context,
        )
    ]

    if output_spec.support_json:
        params.append(
            inspect.Parameter(
                "json",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=bool,
                default=typer.Option(False, "--json", help="Emit machine-readable JSON."),
            )
        )
    if output_spec.support_jsonl:
        params.append(
            inspect.Parameter(
                "jsonl", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=bool,
                default=typer.Option(False, "--jsonl", help="Emit one JSON object per line."),
            )
        )
    params.append(
        inspect.Parameter(
            "dry_run",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            annotation=bool,
            default=typer.Option(
                False,
                "--dry-run",
                help="Plan the command without making persistent changes.",
            ),
        )
    )
    if output_spec.support_no_color_flag:
        params.append(
            inspect.Parameter(
                "no_color",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=bool,
                default=typer.Option(False, "--no-color", help="Disable ANSI styling."),
            )
        )
    params.append(
        inspect.Parameter(
            "debug",
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            annotation=bool,
            default=typer.Option(False, "--debug", help="Enable debug diagnostics."),
        )
    )
    if spec.config is not None:
        params.append(
            inspect.Parameter(
                "config",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=str | None,
                default=typer.Option(
                    None,
                    "--config",
                    metavar="PATH",
                    help="Use this config file for this invocation only.",
                ),
            )
        )
    if spec.runtime is not None:
        params.append(
            inspect.Parameter(
                "runtime_backend",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=str | None,
                default=typer.Option(
                    None,
                    "--runtime-backend",
                    metavar="BACKEND",
                    help="Select the execution backend.",
                    click_type=click.Choice(
                        [backend.name for backend in spec.runtime.supported_backends]
                    ),
                ),
            )
        )
    if spec.runtime is not None and spec.runtime.allow_skip_check:
        params.append(
            inspect.Parameter(
                "skip_runtime_check",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                annotation=bool,
                default=typer.Option(
                    False,
                    "--skip-runtime-check",
                    help="Skip runtime validation for this invocation.",
                ),
            )
        )
    if spec.context is not None:
        for option in spec.context.options:
            params.append(_context_signature_parameter(option))
    return inspect.Signature(params)


def _context_signature_parameter(option: ContextOptionSpec) -> inspect.Parameter:
    option_kwargs: dict[str, Any] = {
        "help": option.help,
        "show_default": option.default is not None,
    }
    annotation: Any
    if option.value_type == "bool":
        annotation = bool
        default = typer.Option(bool(option.default), *option.option_flags, **option_kwargs)
    elif option.value_type == "int":
        annotation = int | None
        default = typer.Option(option.default, *option.option_flags, **option_kwargs)
    elif option.value_type == "choice":
        annotation = str | None
        default = typer.Option(
            option.default,
            *option.option_flags,
            click_type=click.Choice(list(option.choices)),
            **option_kwargs,
        )
    else:
        annotation = str | None
        default = typer.Option(option.default, *option.option_flags, **option_kwargs)

    return inspect.Parameter(
        option.name,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        annotation=annotation,
        default=default,
    )


def _invocation_values(spec: CliSpec, root_params: dict[str, Any]) -> dict[str, Any]:
    if spec.context is None:
        return {}
    invocation: dict[str, Any] = {}
    for option in spec.context.options:
        if option.include_in_runtime_context:
            invocation[option.name] = root_params.get(option.name)
    return invocation


def _reserved_option_flags(spec: CliSpec, output_spec: OutputSpec) -> set[str]:
    flags = {"--help", "--debug", "--dry-run"}
    if output_spec.support_json:
        flags.add("--json")
    if output_spec.support_jsonl:
        flags.add("--jsonl")
    if output_spec.support_no_color_flag:
        flags.add("--no-color")
    if spec.config is not None:
        flags.add("--config")
    if spec.runtime is not None:
        flags.add("--runtime-backend")
    if spec.runtime is not None and spec.runtime.allow_skip_check:
        flags.add("--skip-runtime-check")
    return flags


def root_option_flags(spec: CliSpec) -> tuple[str, ...]:
    """Return the complete deterministic root-option surface for ``spec``."""

    flags = _reserved_option_flags(spec, _effective_output_spec(spec))
    if spec.context is not None:
        for option in spec.context.options:
            flags.update(option.option_flags)
    return tuple(sorted(flags))


