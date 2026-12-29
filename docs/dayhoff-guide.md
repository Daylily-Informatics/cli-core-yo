# How a service command produces a result

A count of three records is useful data. Returning the integer `3` from the handler instead makes the shell see a failure. In cli-core-yo 3, the host application exposes the console entry point, the framework dispatches one command and the service emits its result separately from the process status.

## Where should a change go?

| Change | Responsible code |
| --- | --- |
| New argument or nested command | The service plugin registers the typed callback and its `CommandPolicy` before the registry freezes. Click parses the chosen path. |
| Required runtime capability | The host declares the prerequisite and the command selects its tags. The framework evaluates the selected policy for this invocation. |
| Permission to change an object | The service authorizes the operation and records the outcome. A `mutates_state` declaration describes a callback’s intent. |
| Reusable configuration for a worker | Call `service_settings` with the service specification and explicit configuration. A CLI callback can read its own invocation through `get_context()`. |
| Structured response | The service selects the fields. The framework enforces the requested output mode and maps handler returns to process status. |

## How does preview differ from a write?

For the [note command](../README.md#a-previewable-write), the registration supplies a planner and an `apply` handler. Each invocation calls the planner once after mode selection and prerequisite checks.

| Invocation | What runs | What the caller receives |
| --- | --- | --- |
| `word-tool --json --dry-run note draft.txt "hello"` | The planner creates a `Plan`. The framework displays its `preview` mapping. | Operation and path. The note text stays in the private value. |
| `word-tool note draft.txt "hello"` | The planner runs, then `apply` receives the private `value`. | The handler prints the path after creating the file. |
| `word-tool --dry-run count "hello"` | The selected command has no `apply` handler. Dispatch rejects the mode before calling the handler. | Status 2 with a diagnostic. |

An ordinary mutating callback can exist without preview support. To add preview, separate planning from execution. Keep registration, argument conversion and planning free of writes. A preview has no way to roll back side effects in those stages.

## What should a caller consume?

- **One response.** Place `--json` before the command. A successful invocation emits one JSON document. Data goes to stdout and diagnostics to stderr.
- **An event stream.** Choose `--jsonl` for a command that declares streaming support. Earlier complete records remain readable when the process exits nonzero. The final process status describes the invocation.
- **Embedded use.** Pass `run(spec, argv)` arguments without the executable name. Return its status to the caller. Keep configuration and context scoped to the invocation.

A contract violation can surface before dispatch or after a callback, for example if a successful JSON handler emitted nothing. The status alone cannot establish whether a write happened. For a disputed operation, consult the service’s own receipt and recovery contract before repeating it.

## Where to look next

[Execution and exit codes](../SPEC.md#execution) · [Host integration](integration.md) · [Migration from v2](migration-v3.md) · [Registry](../cli_core_yo/registry.py) · [Dispatch](../cli_core_yo/app.py) · [Exit handling](../cli_core_yo/runner.py)
