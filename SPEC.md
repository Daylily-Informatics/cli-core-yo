# cli-core-yo 3.0.3 API and behavior

This is the public contract for the 3.0.3 distribution. For examples see the [integration guide](docs/integration.md). For removed interfaces see [Migrating from v2](docs/migration-v3.md).

## Execution

```mermaid
flowchart TD
    S[CliSpec and plugins] --> R[Frozen command registry]
    R --> I[Help and optional inventory]
    R --> T[Typer and Click select and parse the command]
    T --> C[Resolve service settings and evaluate the selected policy]
    C -->|blocked| B[Report and exit 3]
    C -->|ordinary| H[Call handler]
    C -->|previewable| P[Compute one Plan]
    P -->|dry run| D[Emit preview fields]
    P -->|live| A[Apply private value]
    H --> E[Return exit status]
    D --> E
    A --> E
    S --> U[Explicit settings for a non-CLI launcher]
```

`cli_core_yo.app.create_app(spec)` returns a Typer application with public `spec` and `registry` attributes. It constructs commands and loads plugins. It does not initialize service settings, create XDG directories or evaluate prerequisites. Imports and plugin registration should be free of side effects.

`cli_core_yo.app.run(spec, argv=None)` builds the app, accepts arguments excluding the executable name and returns a process status. Omitting `argv` uses the process arguments. An installed console script returns that integer from its entry function. A module launched as a script uses `raise SystemExit(main())`.

| Outcome | Status |
| --- | --- |
| Normal callback or apply handler returns `None` | 0 |
| Integer return, `typer.Exit(code)` or `SystemExit(code)` with an integer | Requested code |
| `SystemExit` with a message | 1 and the message on stderr |
| Unexpected exception | 1 with a diagnostic |
| Invalid arguments, unsupported mode or invalid return type | 2 |
| Successful `--json` exit without a result or a second call to `emit_json` | 2 |
| Enforced runtime prerequisite blocks execution | 3 |
| Keyboard interruption | 130 |

A Boolean is an invalid callback result. Send data through output helpers. A planner returns a `Plan`, never a process status. A service that catches an error and returns success has already discarded the failure.

An application handler may return its own integer code. For example, status 3 can come from the framework’s runtime policy or an application callback. Interpret the diagnostic and the service’s result alongside the code. See [How a service command produces a result](docs/dayhoff-guide.md) for the differences between preview, execution and result handling.

## Application specification

Use the frozen types in `cli_core_yo.spec`. Supply `prog_name`, `app_display_name`, `dist_name`, `root_help` and `xdg=XdgSpec(app_dir_name=...)`. Program and command names start with a lowercase letter and contain lowercase letters, digits and hyphens. Choose a single directory name for XDG paths.

| Optional field | Contract |
| --- | --- |
| `plugins` | `PluginSpec(explicit=(...), entry_points=(...))` loads dotted callable names in order, then named members of `cli_core_yo.plugins`. Each callable takes `(registry, spec)`. Missing or ambiguous entry points fail. |
| `version_provider` | A zero-argument callable returning a version string. Otherwise the distribution named by `dist_name` supplies the version. |
| `info_hooks` | Callables returning lists of displayable key and value pairs. Choose public values only. |
| `config` | `ConfigSpec` declares the source, optional template, display function and validator. |
| `runtime` | `RuntimeSpec` declares backends, guard mode and prerequisites. |
| `env` | `EnvSpec` supplies environment names and activation instructions. |
| `context` | `InvocationContextSpec(options=(... ,))` declares typed root selectors. |
| `output` | `OutputSpec` can disable the root flags with `support_json=False`, `support_jsonl=False` or `support_no_color_flag=False`. |

Root options precede the command. `--debug` enables debug messages. `--no-color` or `NO_COLOR` disables ANSI color for library output. `--config` requires a config declaration. `--runtime-backend` requires a runtime declaration. `--skip-runtime-check` exists only if the runtime explicitly permits it. `--dry-run`, `--json` and `--jsonl` are evaluated against the selected command. `root_option_flags(spec)` lists the framework flags and declared selectors.

A `ContextOptionSpec` declares a unique `name`, `option_flags` and `value_type` of `str`, `int`, `bool` or `choice`. Use `choices` for a choice and `default` for a declared value. `include_in_runtime_context=False` excludes the value from the invocation mapping. Names and flags cannot shadow reserved options.

## Registration and dispatch

`CommandRegistry` is mutable during registration. Commands are indexed by path. Freeze prevents subsequent edits. Register a root command with `group_path=None`. A grouped command uses a slash-delimited path such as `"storage/local"` and a separate leaf name.

| Method | Use |
| --- | --- |
| `add_group(path, help_text=..., order=...)` | Declare nested help and position. Adding a leaf also creates missing parent groups. |
| `add_command(group_path, name, callback, policy=..., help_text=..., order=..., apply=...)` | Register a typed callback or a planner plus apply handler. |
| `replace_builtin(path, callback, policy=..., help_text=..., apply=...)` | Deliberately replace an existing built-in once. Other duplicate paths fail. |
| `set_order(path, order)` | Set a command or group’s position in its parent. Lower numbers sort first. Ties use the name. |
| `get_command(path)` | Retrieve a registration by slash path or tuple. Unknown paths return `None`. |
| `group_paths()` and `command_registrations()` | Inspect deterministic path-sorted snapshots without invoking callbacks. |

Every leaf requires `CommandPolicy(mutates_state=...)`. This declares the service’s effect. Authorization and recovery remain with the service. `supports_json`, `supports_jsonl` and `forward_args` are opt-in. `interactive` and `long_running` describe a command. `runtime_guard` and `prereq_tags` select runtime behavior.

A leaf with `forward_args=True` uses Click’s extra-argument, unknown-option and non-interspersed parsing settings. Read the remainder from `typer.Context.args`. Use `--` before delegated options if they could otherwise select a local option. Other leaves use ordinary Click parsing. The parsed leaf carries its own registration, so command policy lookup does not reparse arguments.

## Planning and applying

To expose dry runs, declare a write and supply a separate `apply` callable. The typed callback computes `Plan(value, preview)`. Use a mapping of approved public fields for `preview`. Keep private inputs in `value`. The command’s `supports_dry_run` property is derived from the presence of the apply handler.

- In preview mode, the library renders just the preview mapping. A supported JSON Lines preview is a single event.
- In live mode, the library calls `apply(value)` once. Its result follows the exit contract above.
- If the planner raises an error, apply never runs. A dry run without a planner and apply pair fails before the ordinary handler runs.

Each invocation computes a fresh plan. There is no stored approval or replay. Argument callbacks, imports, prerequisites and planners are service code. They must avoid persistent changes during a preview.

## Settings and configuration

`cli_core_yo.runtime.service_settings(spec, config=...)` returns `ServiceSettings(xdg_paths, config)` without loading plugins or constructing an app. The CLI uses the same resolver. `get_context()` returns the active `RuntimeContext`, including `settings`, `command_path`, `invocation`, backend selection, guard mode, skip state and output flags. Nested dispatch restores the caller’s context on return or error. Calling `get_context()` outside dispatch raises `ContextNotInitializedError`.

An explicit argument selects the path first. Otherwise use exactly one source declared by `ConfigSpec`. A selection retains `source`, `original`, resolved `path` and, where applicable, `env_var`. A missing required environment variable fails. An explicit selection never causes a search for another file.

| Source | Meaning |
| --- | --- |
| `argument` | `--config PATH` or the explicit `config` argument to `service_settings` |
| `environment` | The variable named in `ConfigSpec.env_var` |
| `absolute` | The declared `absolute_path` |
| `xdg` | The declared `xdg_relative_path` under this app’s XDG config directory |

Resolving paths does not read the selected file or create directories. An application requiring an existing file must open the selected path. The init operation can intentionally target a new file.

| Built-in | Availability and behavior |
| --- | --- |
| `version` and `info` | Always registered. Display version, platform and configured public information. |
| `config path` | With a config source. Text prints the path. JSON includes selection provenance. |
| `config show` | Only with `display(path)`. The application returns an explicit dictionary of safe fields for both formats. |
| `config validate` | Only with `validator(text)`. Return a list of error messages. A nonempty list yields status 1. |
| `config init` | With `template_bytes` or a `template_resource=(package, name)`. A new file is created exclusively unless `--force` is supplied. Supports preview. |
| `config reset` | Same template requirement. An existing file is backed up after confirmation unless `--yes` skips the prompt. Supports preview. |
| `config edit` | Uses `EDITOR` for an existing file on an interactive terminal. |
| `env status` | With `EnvSpec`. Reports declared environment values. Only name fields suitable for display. |
| `env activate`, `env deactivate` and `env reset` | Print shell guidance. `allow_reset=False` removes reset. |

## Runtime requirements

`ExecutionBackendSpec` declares `name`, `kind`, `entry_guidance` and `BackendValidationSpec`. Select a backend explicitly with `--runtime-backend` or declare `RuntimeSpec.default_backend`. Selection never guesses from the environment, number or order of backends. Supported kinds are `system`, `venv`, `conda`, `docker`, `podman` and `apptainer`.

A `PrereqSpec` describes an environment variable, executable, Python import, file, directory or command probe. Use `applies_to_backends` to restrict backend names. A tagged prerequisite applies when at least one tag matches `CommandPolicy.prereq_tags`. Untagged prerequisites apply across commands subject to backend restrictions. Non-applicable checks are reported as skipped. Severity `error` can block in enforced mode. Advisory findings remain visible.

Both `BackendValidationSpec.command_probe` and `PrereqSpec(kind="command_probe", value=...)` accept a fixed argument tuple or a callable taking one frozen `cli_core_yo.spec.ProbeContext`. The callable returns a nonempty tuple of nonempty strings for direct execution. An invalid return is a contract error (status 2). The probe process reports success or failure through its exit code.

| Probe input | Meaning |
| --- | --- |
| `config` | The same `ConfigSelection` used by the command, or `None` when the service has no config declaration. |
| `backend` | The selected `BackendResolution`, including its name, kind and how it was selected. |
| `command_path` | Tuple of names for the target leaf, including its parent groups. |

The callable runs only for an applicable probe. Dispatch, `runtime check` and `runtime explain` supply the target’s inputs. Use the argument to the callable for this information. Probes run before the command handler and receive no raw application arguments. See [the probe example](docs/integration.md#build-a-probe-from-the-selected-configuration).

| Request | Result |
| --- | --- |
| `runtime status` | Environment and service guard mode. No claim about eligibility of any command. |
| `runtime check --command "storage sync"` | Evaluate the named leaf’s existing runtime requirements. Return 3 when blocked, 0 otherwise. Missing or unknown targets return 2. |
| `runtime explain --command "storage sync"` | Describe the named requirements, selected backend and findings. This is an informational report. |

A `required` leaf uses the service guard mode. An `advisory` leaf reports problems without blocking. An `exempt` leaf has its guard off. Diagnostic commands never call the target callback, planner or writer. A skipped or exempt result describes how policy was applied. It does not establish that an operation would succeed.

## Output and inspection

The one-document rule applies to normal returns, `typer.Exit(0)`, `SystemExit(0)` and a bare `SystemExit()`. Nonzero exits keep their status even when there is no document. A synchronous handler can emit from a coroutine it runs with `asyncio.run()`. Child tasks that inherit the current context share one result. Finish those tasks before returning. Nested CLI invocations have independent result scopes and restore the caller’s scope on exit. The caller owns redirection of nested stdout.

Use `cli_core_yo.output.print_text` for unwrapped text, `print_rich` for styled output, `emit_json` for a single document and `emit_jsonl` for compact event objects. No automatic serialization of arbitrary object attributes occurs. Use explicit fields. JSON supports primitive values, mappings, sequences, paths and sortable sets. Avoid nonfinite numbers. Human output helpers suppress stdout in machine modes. Diagnostics use stderr. Services that write directly to stdout own those writes.

The optional `normalize_cli`, `validate_cli` and `validate_surface` functions in `cli_core_yo.validation` operate on declarations. They do not execute commands or prove that a callback honors its declared effects. See [examples and report semantics](docs/integration.md#inspect-command-declarations).

Independent log and display helpers remain in `cli_core_yo.server`. Services control process lifetime. `resolve_https_certs` takes an explicit certificate and key. Request local certificate creation separately with `ensure_certs`. No certificate source is inferred.
