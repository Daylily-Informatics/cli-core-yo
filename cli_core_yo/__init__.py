"""Public package identity and output helpers."""

from importlib.metadata import version

from cli_core_yo.output import ccyo_out

__all__ = ["__version__", "ccyo_out"]


def __getattr__(name: str) -> str:
    if name == "__version__":
        return version("cli-core-yo")
    raise AttributeError(name)
