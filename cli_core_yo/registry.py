"""One registry for parsing, policy, help and inspection."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeVar

import click
import typer

from cli_core_yo.errors import RegistryConflictError, RegistryFrozenError
from cli_core_yo.spec import NAME_RE, CommandPolicy

T = TypeVar("T")
Path = tuple[str, ...]


@dataclass(frozen=True)
class Plan(Generic[T]):
    """Private input to apply and the separate fields safe for a preview."""

    value: T
    preview: Mapping[str, Any]


@dataclass(frozen=True)
class CommandRegistration:
    path: Path
    callback: Callable[..., Any]
    help_text: str
    order: int
    policy: CommandPolicy
    apply: Callable[[Any], int | None] | None = None

    @property
    def name(self) -> str:
        return self.path[-1]

    @property
    def supports_dry_run(self) -> bool:
        return self.apply is not None


@dataclass(frozen=True)
class GroupRegistration:
    path: Path
    help_text: str
    order: int


Dispatch = Callable[[CommandRegistration, click.Context, Callable[[], Any]], int]


def _command_type(registration: CommandRegistration, dispatch: Dispatch) -> type[typer.core.TyperCommand]:
    """Bind the policy to the parsed leaf, keeping the callback signature intact."""
    class RegisteredCommand(typer.core.TyperCommand):
        def invoke(self, ctx: click.Context) -> Any:
            invoke = super().invoke
            status = dispatch(registration, ctx, lambda: invoke(ctx))
            if status:
                ctx.exit(status)
            return status

    return RegisteredCommand


def _path(value: str) -> Path:
    parts = tuple(value.split("/"))
    if not all(NAME_RE.fullmatch(part) for part in parts):
        raise ValueError(f"Invalid registry path: {value!r}")
    return parts


class CommandRegistry:
    """Register commands using slash-delimited group paths before freezing."""

    def __init__(self) -> None:
        self._groups: dict[Path, GroupRegistration] = {}
        self._commands: dict[Path, CommandRegistration] = {}
        self._builtins: set[Path] = set()
        self._frozen = False
        self._counter = 0

    def _editing(self) -> None:
        if self._frozen:
            raise RegistryFrozenError()

    def _order(self, order: int | None) -> int:
        self._counter += 1
        return self._counter if order is None else order

    def _parents(self, path: Path) -> None:
        for length in range(1, len(path) + 1):
            parent = path[:length]
            if parent in self._commands:
                raise RegistryConflictError("/".join(parent), "already a command")
            if parent not in self._groups:
                self._groups[parent] = GroupRegistration(parent, "", self._order(None))

    def add_group(self, path: str, *, help_text: str = "", order: int | None = None) -> None:
        self._editing()
        parts = _path(path)
        self._parents(parts)
        group = self._groups[parts]
        if group.help_text and help_text and group.help_text != help_text:
            raise RegistryConflictError(path, "group help mismatch")
        self._groups[parts] = GroupRegistration(
            parts, help_text or group.help_text, group.order if order is None else order
        )

    def add_command(
        self,
        group_path: str | None,
        name: str,
        callback: Callable[..., Any],
        *,
        policy: CommandPolicy,
        help_text: str = "",
        order: int | None = None,
        apply: Callable[[Any], int | None] | None = None,
    ) -> None:
        """With apply, callback is the typed planner and must return Plan."""
        self._editing()
        if not NAME_RE.fullmatch(name):
            raise ValueError(f"Invalid command name: {name!r}")
        parent = () if group_path is None else _path(group_path)
        path = (*parent, name)
        if path in self._commands or path in self._groups:
            raise RegistryConflictError("/".join(path), "already registered")
        self._parents(parent)
        self._commands[path] = self._registration(
            path, callback, help_text, self._order(order), policy, apply
        )

    @staticmethod
    def _registration(path: Path, callback: Callable[..., Any], help_text: str, order: int,
                      policy: CommandPolicy, apply: Callable[..., Any] | None) -> CommandRegistration:
        if not callable(callback) or not isinstance(policy, CommandPolicy):
            raise TypeError("A callable and explicit CommandPolicy are required.")
        if apply is not None and (not callable(apply) or not policy.mutates_state):
            raise ValueError("An apply handler requires a mutating command and a callable.")
        return CommandRegistration(path, callback, help_text, order, policy, apply)

    def _mark_builtins(self) -> None:
        self._editing()
        self._builtins = set(self._commands)

    def replace_builtin(
        self, path: str, callback: Callable[..., Any], *, policy: CommandPolicy,
        help_text: str, apply: Callable[[Any], int | None] | None = None,
    ) -> None:
        """Replace one built-in exactly once, retaining its position."""
        self._editing()
        parts = _path(path)
        if parts not in self._builtins:
            raise RegistryConflictError(path, "no replaceable built-in at this path")
        self._commands[parts] = self._registration(
            parts, callback, help_text, self._commands[parts].order, policy, apply
        )
        self._builtins.remove(parts)

    def set_order(self, path: str, order: int) -> None:
        self._editing()
        parts = _path(path)
        if parts in self._groups:
            self._groups[parts] = replace(self._groups[parts], order=order)
        elif parts in self._commands:
            self._commands[parts] = replace(self._commands[parts], order=order)
        else:
            raise RegistryConflictError(path, "unknown path")

    def freeze(self) -> None:
        self._frozen = True

    @property
    def is_frozen(self) -> bool:
        return self._frozen

    def get_command(self, path: str | Path) -> CommandRegistration | None:
        key = tuple(path.split("/")) if isinstance(path, str) else path
        return self._commands.get(key)

    def command_registrations(self) -> tuple[CommandRegistration, ...]:
        return tuple(self._commands[path] for path in sorted(self._commands))

    def group_paths(self) -> tuple[Path, ...]:
        return tuple(sorted(self._groups))

    def group_type(self, parent: Path = ()) -> type[typer.core.TyperGroup]:
        """Use the public Click ordering hook for root and nested help."""
        positions = {
            row.path[-1]: row.order
            for row in (*self._groups.values(), *self._commands.values())
            if row.path[:-1] == parent
        }

        class OrderedGroup(typer.core.TyperGroup):
            def list_commands(self, ctx: click.Context) -> list[str]:
                return sorted(self.commands, key=lambda name: (positions[name], name))

        return OrderedGroup

    def bind(self, app: typer.Typer, dispatch: Dispatch) -> None:
        """Build the Typer tree once. Click resolves paths and parses arguments."""
        groups: dict[Path, typer.Typer] = {(): app}
        for path in self.group_paths():
            group = self._groups[path]
            child = typer.Typer(
                name=path[-1], cls=self.group_type(path), help=group.help_text,
                no_args_is_help=True, rich_markup_mode="rich",
            )
            groups[path[:-1]].add_typer(child, name=path[-1], help=group.help_text)
            groups[path] = child
        for entry in self.command_registrations():
            settings = {}
            if entry.policy.forward_args:
                settings.update(
                    allow_extra_args=True, ignore_unknown_options=True, allow_interspersed_args=False
                )
            groups[entry.path[:-1]].command(
                name=entry.name, help=entry.help_text,
                cls=_command_type(entry, dispatch), context_settings=settings,
            )(entry.callback)
