# Integration examples for v3

The [word tool](../examples/word_tool.py) contains a complete plugin and entry point. The examples below show independent pieces you can use in an application.

## Select one configuration file

The command and the server can share settings without sharing a global invocation. Select an explicit source. Expose a small display function that returns only public fields.

```python
import json
from pathlib import Path

from cli_core_yo.runtime import service_settings
from cli_core_yo.spec import CliSpec, ConfigSpec, XdgSpec


def display_config(path: Path) -> dict[str, str]:
    settings = json.loads(path.read_text(encoding="utf-8"))
    return {"region": settings["region"]}


SPEC = CliSpec(
    prog_name="store",
    app_display_name="Store",
    dist_name="store",
    root_help="Manage a store.",
    xdg=XdgSpec("store"),
    config=ConfigSpec(env_var="STORE_CONFIG", display=display_config),
)


def load_for_server(path: Path) -> dict:
    selected = service_settings(SPEC, config=path).config
    if selected is None:
        raise ValueError("A store configuration is required.")
    return json.loads(selected.path.read_text(encoding="utf-8"))
```

`store --config settings.json --json config path` reports the original argument, source and resolved path. Without the argument, the service has explicitly selected `STORE_CONFIG`. When neither is supplied, resolution fails. The environment value does not override an explicit argument.

`store --json config show` with that variable set returns only the region. The server consumes the full settings privately. Do not include credentials in display fields, validation messages or log output. Direct service startup does not run command prerequisites.

## Bind requirements to a command

```python
from cli_core_yo.spec import (
    BackendValidationSpec, CommandPolicy, ExecutionBackendSpec, PrereqSpec, RuntimeSpec,
)

RUNTIME = RuntimeSpec(
    supported_backends=(
        ExecutionBackendSpec(
            name="local",
            kind="system",
            entry_guidance="Use the configured store environment.",
            validation=BackendValidationSpec(env_vars=("PATH",)),
        ),
    ),
    default_backend="local",
    prereqs=(
        PrereqSpec(
            key="storage-region",
            kind="env_var",
            value="STORE_REGION",
            tags=frozenset({"storage"}),
            help="Select the configured storage region.",
        ),
    ),
)

SYNC = CommandPolicy(mutates_state=True, prereq_tags=frozenset({"storage"}))
```

Supply `runtime=RUNTIME` in the service specification. Register the service’s sync handler with `registry.add_command("storage", "sync", sync, policy=SYNC)`. The following requests illustrate the contract for that registered service.

| Invocation | Purpose |
| --- | --- |
| `store runtime status` | Show the selected backend. |
| `store runtime explain --command "storage sync"` | Explain applicable requirements without invoking sync. |
| `store --json runtime check --command "storage sync"` | Return the targeted report. A missing required region blocks the command with exit 3. |
| `store runtime check` | Return usage status 2 because the command is missing. |

No separate diagnostic invocation is required before normal dispatch.

## Build a probe from the selected configuration

Use a fixed tuple for a probe whose inputs are constant. If the command accepts `--config`, a callable can build the probe’s argument tuple after CLI Core has selected the file. This applies to embedded calls such as `run(spec, argv)` as well as console scripts.

```python
from cli_core_yo.errors import ContractViolationError
from cli_core_yo.spec import PrereqSpec, ProbeContext


def store_probe(target: ProbeContext) -> tuple[str, ...]:
    if target.config is None:
        raise ContractViolationError("The storage probe requires a config source.")
    return (
        "store-probe",
        "--config", str(target.config.path),
        "--backend", target.backend.backend_name,
        "--command", " ".join(target.command_path),
    )


STORAGE = PrereqSpec(
    key="storage",
    kind="command_probe",
    value=store_probe,
    tags=frozenset({"storage"}),
)
```

In this example the application supplies the read-only `store-probe` executable. Include `STORAGE` in `RuntimeSpec.prereqs` for storage commands. To check a whole backend instead, set `BackendValidationSpec(command_probe=store_probe)` on that backend.

For the same config and backend, both `store storage sync` and `store runtime check --command "storage sync"` pass `("storage", "sync")` to the builder. The diagnostic never calls the sync handler. Use `target.config.original` if the service has rules about the original spelling of a path. Keep credentials out of arguments. The library passes the returned tuple directly to the subprocess and leaves the parent environment unchanged.

## Customize existing commands

Use these calls inside a plugin. The replacement defines its own output modes and policy. Other plugins cannot silently overwrite it.

```python
from cli_core_yo import output
from cli_core_yo.registry import CommandRegistry
from cli_core_yo.spec import CliSpec, CommandPolicy


def public_info() -> None:
    output.print_text("Store command line")


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    registry.replace_builtin(
        "info", public_info, help_text="Describe this service.",
        policy=CommandPolicy(mutates_state=False, runtime_guard="exempt"),
    )
    registry.set_order("info", 0)
    registry.set_order("version", 1)
```

For a delegated command, declare `forward_args=True` and read `ctx.args` from a `typer.Context` argument. Preserve the order of tokens. The [working example](../examples/word_tool.py) prints the delegated arguments without running another command.

## Inspect command declarations

The inventory is a snapshot of what the service registered. It includes path, policy, prerequisite tags, output flags, forwarding and the presence of an apply handler. It does not enumerate every parsed parameter or execute callbacks.

```python
from cli_core_yo.app import create_app
from cli_core_yo.validation import (
    CliSyntaxValidationConfig, CommandPolicyExpectation, validate_cli,
)


def describe(spec):
    expectations = CliSyntaxValidationConfig(
        required_root_flags=("--json",),
        policy_expectations={
            "storage/sync": CommandPolicyExpectation(
                mutates_state=True, prereq_tags=("storage",),
            )
        },
        mode="warn",
    )
    report = validate_cli(create_app(spec), expectations)
    return report.format_text(), report.to_dict()
```

A policy expectation for an absent command reports `missing_command` even when `required_commands` omits it. A difference in policy reports `policy_mismatch`. Expectations for tags compare the entire set. Use spaces in CLI targets and slashes in registry paths.

`warn` returns a report with exit code zero while preserving findings. `fail` returns one for unresolved findings. An explicit `FindingAllowance` matches a finding code and optional path or root flag. Allowed findings stay visible. Validation runs only when requested by the application.

## Consume a stream

A producer calls `emit_jsonl` once per event. Readers can process complete records as they arrive and handle the final command status separately.

```python
import json


def read_events(stream):
    for line in stream:
        yield json.loads(line)
```

A successful event does not establish how a long-running producer eventually exits. Use the caller’s process result for that decision. A service can choose its own event fields. Avoid emitting internal exception objects or whole configuration dictionaries.
