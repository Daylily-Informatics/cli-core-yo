# Migrating from cli-core-yo 2.x to 3.0.3

**Version 3 breaks compatibility with 2.x.** Upgrade the command definitions, entry point and callers together. Applications locked to 2.1.1 or 2.2.0 remain on those versions until their dependency declarations and lockfiles change. Coordinate shared library pins first. Treat isolated command environments independently.

## Updating from earlier 3.0 releases

Install `cli-core-yo==3.0.3`. Existing v3 registrations and static command probes remain supported.

- **From 3.0.2** — A coroutine run by a synchronous handler can call `emit_json` directly. Remove any duplicate emission in the parent. Successful `--json` exits now require a document even with `typer.Exit(0)` or `SystemExit()`. Emit the result before exiting or return a failure status when the operation failed.
- **Config-dependent probes** — Replace argument capture from `sys.argv` with a [probe builder](integration.md#build-a-probe-from-the-selected-configuration). It receives the selected config, backend and target command during dispatch and diagnostics. Existing fixed argument tuples remain literal.

- **From 3.0.0** — When a command rejects `--json` or `--jsonl` without extra error details, 3.0.0 could fail in the error formatter and return 1. Starting with 3.0.1, the CLI reports the command and returns usage status 2.
- **From 3.0.1** — Version 3.0.2 updates the installation instructions and package links. Runtime behavior is unchanged.

## 1. Port the entry point

Use `from cli_core_yo.app import run` and return `run(SPEC)` from the console entry function. A returned integer now reaches the caller. Remove local status translation when it only compensated for v2 ignoring return values.

| v2 usage | v3 replacement |
| --- | --- |
| A callback returns a count | Emit the count as data. Return `0` or `None` for success. |
| Boolean or dictionary return | Choose a status explicitly and emit result fields through the output helpers. |
| `typer.Exit(1)` or `SystemExit(1)` | Both preserve failure. A string passed to `SystemExit` goes to stderr and exits 1. |
| Module-level version override | Pass `version_provider` to `CliSpec` or use installed distribution metadata. |
| `PolicySpec`, `CliSpec.policy`, `DeploySpec` or `CliSpec.deploy` | Remove these declarations. Attach policy and behavior to individual registrations. |

## 2. Move metadata into the registry

Register typed Python callbacks through one plugin. Remove private tree walks, command copying, custom root parsing and native app mounting. No command should need a second declaration to appear in help or in the inventory.

| Old pattern | Public interface |
| --- | --- |
| Private parent lookup or group metadata edits | `registry.add_group("parent/child", help_text=..., order=...)` |
| A separate Typer decorator carrying extra-argument settings | `CommandPolicy(mutates_state=False, forward_args=True)` and `typer.Context.args` |
| Private dictionaries edited to replace `info` | `registry.replace_builtin("info", callback, policy=..., help_text=...)` |
| Root subclass to sort help | `registry.set_order(path, order)` |
| Private app registry or spec attributes | `app.registry` and `app.spec` |
| `resolve_command_args` over raw tokens | Use `get_command` for a known registered path. During dispatch use `get_context().command_path`. |
| `CommandPolicySurface.from_policy` | `CommandPolicySurface.from_registration(entry)` includes capabilities derived from the handler pair. |

Explicitly set `mutates_state` for every command. Classify imports, resets and replacements by their actual effects. A policy declaration does not perform authorization.

## 3. Split planning from writing

Replace `supports_dry_run=True` and an in-handler Boolean branch with a typed planner and `apply=writer`. Return `Plan(private_value, preview_fields)` from the planner. Move persistence, process starts and other effects into the writer. Pass the selected inputs through the plan. Avoid reading a different file in apply. The [example](../examples/word_tool.py) shows how to keep note contents private.

## 4. Make configuration and runtime selection explicit

- Replace manual `initialize` and global resets with `service_settings(spec, config=path)` for non-CLI launchers. Use `get_context().settings` during dispatch. Read `settings.config.source`, `original` and `path` instead of reconstructing argv.
- Supply one config source. Without `display` there is no `config show`. Without a validator there is no `config validate`. Templates are optional. Supplying one enables `init` and `reset`. `config edit` uses `EDITOR`.
- Path resolution no longer creates directories. The component that writes owns directory creation. Keep registration and planning read-only.
- Remove `BackendDetectSpec` and `ExecutionBackendSpec.detect`. Declare `default_backend` or pass `--runtime-backend`, even for a single backend. Existing validation rules stay with the backend.
- Replace a bare `runtime check` with `runtime check --command "group leaf"`. Use `runtime status` for an overview. A blocking check exits 3. Use `runtime explain --command "group leaf"` for guidance. Do not introduce a second prerequisite pass.
- Treat spec collections as immutable. Use tuples for ordered inputs and frozen sets for tags. See [integration examples](integration.md).

## 5. Change machine callers and producers together

| Output | Producer | Caller |
| --- | --- | --- |
| One document | Declare `supports_json=True` and use `emit_json` once. | Pass `--json` and parse stdout once. |
| Event stream | Declare `supports_jsonl=True` and use `emit_jsonl` per object. | Pass `--jsonl` and parse each line independently. |
| Diagnostic | Use warning, error or debug helpers. | Read stderr separately and preserve the process status. |

A stream can emit a final record during shutdown. Moving a producer to JSON Lines also requires changing generated worker arguments, service wrappers and readers. The library never guesses a format. Output helpers reject arbitrary object serialization. Project explicit fields instead.

The conformance helpers use Click’s separate stdout and stderr. Remove `mix_stderr`. Use `json_output` for one document and `jsonl_output` for a completed stream. Validation remains optional. An absent policy target now produces `missing_command`.

## 6. Return process ownership to services

Remove imports of `read_pid`, `write_pid` and `stop_pid`. Invoke the manager that owns the server instance from a normal service command. Keep recovery state when a stop fails and return the manager’s failure. Never infer process identity from a stale process number. The library provides no replacement supervisor.

Log paths, log listing, tailing and display helpers remain. `source_env_file` requires an existing file. Pass `cert_path` and `key_path` explicitly to `resolve_https_certs`. Remove ambient lookup, shared-directory discovery and automatic generation from resolution. Request local certificate creation separately through `ensure_certs`.

## Adoption boundary

The library release changes no deployed service and updates no downstream pin. Each service owner controls its migration, release and deployment. Keep the prior compatible library and service revisions together until their replacements are ready.
