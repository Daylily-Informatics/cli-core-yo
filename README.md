# cli-core-yo 3

Build a Python CLI with typed Typer callbacks, a public command registry and predictable process results. The registry describes each command’s inputs, policy and output modes. Click parses the selected command. Your service owns authorization, data and writes.

**Upgrading from 2.x?** Version 3 changes the command registration and execution APIs. Read the [migration guide](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/docs/migration-v3.md) before changing the pin.

See [How a service command produces a result](docs/dayhoff-guide.md) to follow one command through policy selection, preview, execution and the caller’s response.

## Install

Python 3.10 or later is required. Install the library in the environment that runs your application.

```console
python -m pip install cli-core-yo==3.0.3
```

## Start with one command

Save the following as `word_tool.py`. A plugin receives the registry and the application specification. The command emits the count as data and returns the process status separately.

```python
from cli_core_yo import output
from cli_core_yo.app import run
from cli_core_yo.registry import CommandRegistry
from cli_core_yo.runtime import get_context
from cli_core_yo.spec import CliSpec, CommandPolicy, PluginSpec, XdgSpec


def count(text: str) -> int:
    total = len(text.split())
    if get_context().json_mode:
        output.emit_json({"count": total})
    else:
        output.print_text(total)
    return 0


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    registry.add_command(
        None, "count", count,
        policy=CommandPolicy(mutates_state=False, supports_json=True),
        help_text="Count words in a string.",
    )


SPEC = CliSpec(
    prog_name="word-tool",
    app_display_name="Word Tool",
    dist_name="word-tool",
    root_help="Count words.",
    xdg=XdgSpec(app_dir_name="word-tool"),
    plugins=PluginSpec(explicit=(f"{__name__}.register",)),
    version_provider=lambda: "1.0.0",
)


def main() -> int:
    return run(SPEC)
```

Expose the function in your installed project. Include the module in your distribution.

```toml
[project.scripts]
word-tool = "word_tool:main"
```

```console
$ word-tool count "a red kite"
3
$ word-tool --json count "a red kite"
{
  "count": 3
}
```

Both invocations return status zero. Returning `3` from the callback would make the shell see status `3`. Installed services normally omit `version_provider` so the built-in `version` reads their distribution metadata.

## Pick an output contract

Put root flags before the command. Passing both output flags or requesting an unsupported mode returns `2` before the handler runs. A missing or duplicate JSON document can also produce status `2` after the handler starts. Callers of mutating commands need the service’s receipt to distinguish those cases.

| Caller | Registration | Output |
| --- | --- | --- |
| Person at a terminal | No machine flag | `print_text` preserves line breaks, long paths and literal shell syntax. |
| One result | `supports_json=True` | `--json` selects one document from `emit_json`. |
| Continuous consumer | `supports_jsonl=True` | `--jsonl` selects one compact object per line from `emit_jsonl`. |

A successful `--json` command must emit exactly one document, including when it exits through `typer.Exit(0)` or `SystemExit(0)`. A synchronous callback may use `asyncio.run()` and emit its result inside the coroutine. Tasks in that invocation share the same one-document limit.

Warnings and diagnostics go to stderr. If a stream fails after writing records, consume the complete records and use the exit status to determine the outcome.

## A previewable write

Register a planner with an `apply` handler. Both modes call the planner once. Only a live invocation passes the private value to `apply`. Choose preview fields explicitly.

```python
from pathlib import Path
from cli_core_yo.registry import Plan


def plan_note(path: Path, text: str) -> Plan[tuple[Path, str]]:
    return Plan((path, text), {"operation": "create", "path": path})


def create_note(change: tuple[Path, str]) -> None:
    path, text = change
    with path.open("x", encoding="utf-8") as target:
        target.write(text)
    output.print_text(path)


def register_note(registry: CommandRegistry, spec: CliSpec) -> None:
    registry.add_command(
        None, "note", plan_note, apply=create_note,
        policy=CommandPolicy(mutates_state=True),
        help_text="Create a note.",
    )
```

Call `register_note(registry, spec)` from the plugin to expose it. `word-tool --dry-run note draft.txt "hello"` then shows the operation and path without opening the file. Keep the planner and argument callbacks free of writes. The library cannot undo side effects in application code.

## Explore the complete example

The [standalone example](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/examples/word_tool.py) includes an entry point, a nested forwarding command, a write and a stream. From its directory, the following commands use the installed library.

```console
$ python word_tool.py --jsonl events red kite
{"position":1,"word":"red"}
{"position":2,"word":"kite"}
$ python word_tool.py tools inspect args -- --region west
--region
west
$ python word_tool.py --json --dry-run note draft.txt "hello"
{
  "operation": "create",
  "path": "draft.txt"
}
```

## Reference

- [Public API and command behavior](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/SPEC.md) covers configuration sources, runtime diagnostics, help order, output and exit codes.
- [Integration examples](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/docs/integration.md) show safe configuration display, non-CLI startup, command-specific prerequisites and optional syntax reports.
- [Migration guide](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/docs/migration-v3.md) maps removed interfaces to replacements.
- [MIT license](https://github.com/Daylily-Informatics/cli-core-yo/blob/3.0.3/LICENSE)
