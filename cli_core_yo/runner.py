"""Console and embedded command execution."""

from __future__ import annotations

import os
import sys
import traceback

import click

from cli_core_yo import output
from cli_core_yo.errors import CliCoreYoError, ContractViolationError
from cli_core_yo.spec import CliSpec


def command_status(value: object) -> int:
    """A callback returns a status. A planner returns a Plan instead."""
    if value is None:
        return 0
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    raise ContractViolationError(
        "Expected an integer exit code or None. Emit command data through output helpers."
    )


def run(spec: CliSpec, argv: list[str] | None = None) -> int:
    """Return the process status. Console entry points should return this value."""
    from cli_core_yo.app import create_app

    try:
        app = create_app(spec)
        result = app(
            args=list(sys.argv[1:] if argv is None else argv),
            prog_name=spec.prog_name,
            standalone_mode=False,
        )
        return command_status(result)
    except click.ClickException as exc:
        exc.show(file=sys.stderr)
        return exc.exit_code
    except click.exceptions.Exit as exc:
        return exc.exit_code
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return int(exc.code)
        print(exc.code, file=sys.stderr)
        return 1
    except CliCoreYoError as exc:
        output.error(str(exc))
        return exc.exit_code
    except (KeyboardInterrupt, click.Abort):
        return 130
    except Exception as exc:
        if os.environ.get("CLI_CORE_YO_DEBUG") == "1":
            traceback.print_exc(file=sys.stderr)
        output.error(f"Command failed: {exc}")
        return 1
