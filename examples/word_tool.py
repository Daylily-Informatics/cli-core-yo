"""A small CLI with text, JSON, streaming, forwarding and previewable writes."""

from pathlib import Path

import typer

from cli_core_yo import output
from cli_core_yo.app import run
from cli_core_yo.registry import CommandRegistry, Plan
from cli_core_yo.runtime import get_context
from cli_core_yo.spec import CliSpec, CommandPolicy, PluginSpec, XdgSpec


def count(words: list[str] = typer.Argument(...)) -> int:
    if get_context().json_mode:
        output.emit_json({"count": len(words)})
    else:
        output.print_text(len(words))
    return 0


def events(words: list[str] = typer.Argument(...)) -> None:
    for position, word in enumerate(words, start=1):
        if get_context().jsonl_mode:
            output.emit_jsonl({"position": position, "word": word})
        else:
            output.print_text(word)


def arguments(ctx: typer.Context) -> None:
    for word in ctx.args:
        output.print_text(word)


def plan_note(path: Path, text: str) -> Plan[tuple[Path, str]]:
    """Keep the note body out of the public preview."""
    return Plan((path, text), {"operation": "create", "path": path})


def create_note(change: tuple[Path, str]) -> None:
    path, text = change
    with path.open("x", encoding="utf-8") as target:
        target.write(text)
    if get_context().json_mode:
        output.emit_json({"created": path})
    else:
        output.print_text(path)


def register(registry: CommandRegistry, spec: CliSpec) -> None:
    registry.add_command(
        None, "count", count, help_text="Count words.",
        policy=CommandPolicy(mutates_state=False, supports_json=True),
    )
    registry.add_command(
        None, "events", events, help_text="Stream words.",
        policy=CommandPolicy(mutates_state=False, supports_jsonl=True),
    )
    registry.add_group("tools/inspect", help_text="Inspect delegated arguments.")
    registry.add_command(
        "tools/inspect", "args", arguments, help_text="Print each delegated argument.",
        policy=CommandPolicy(mutates_state=False, forward_args=True),
    )
    registry.add_command(
        None, "note", plan_note, apply=create_note, help_text="Create a new note.",
        policy=CommandPolicy(mutates_state=True, supports_json=True),
    )


SPEC = CliSpec(
    prog_name="word-tool",
    app_display_name="Word Tool",
    dist_name="word-tool",
    root_help="Count, stream and save words.",
    xdg=XdgSpec(app_dir_name="word-tool"),
    plugins=PluginSpec(explicit=(f"{__name__}.register",)),
    version_provider=lambda: "1.0.0",
)


def main() -> int:
    return run(SPEC)


if __name__ == "__main__":
    raise SystemExit(main())
