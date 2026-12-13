"""Explicit service settings and dynamically scoped CLI state."""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from cli_core_yo.errors import ContextNotInitializedError, ContractViolationError
from cli_core_yo.runtime_checks import BackendResolution
from cli_core_yo.spec import CliSpec, ConfigSpec
from cli_core_yo.xdg import XdgPaths, resolve_paths


@dataclass(frozen=True)
class ConfigSelection:
    """Retain the selected input even when its spelling is relative."""

    source: Literal["argument", "environment", "absolute", "xdg"]
    original: str
    path: Path
    env_var: str | None = None


@dataclass(frozen=True)
class ServiceSettings:
    """Paths for CLI or server code. Constructing settings performs no writes."""

    xdg_paths: XdgPaths
    config: ConfigSelection | None


def _select_config(spec: ConfigSpec, paths: XdgPaths, override: str | Path | None) -> ConfigSelection:
    if override is not None:
        raw = str(override)
        if not raw.strip():
            raise ContractViolationError("The config argument must name a file.")
        return ConfigSelection("argument", raw, Path(raw).expanduser().resolve())
    if spec.env_var is not None:
        raw = os.environ.get(spec.env_var)
        if not raw or not raw.strip():
            raise ContractViolationError(f"Missing config path in {spec.env_var}.")
        return ConfigSelection("environment", raw, Path(raw).expanduser().resolve(), spec.env_var)
    if spec.xdg_relative_path is not None:
        raw = spec.xdg_relative_path
        return ConfigSelection("xdg", raw, (paths.config / raw).resolve())
    if spec.absolute_path is None:
        raise ContractViolationError("Missing config source.")
    raw = str(spec.absolute_path)
    return ConfigSelection("absolute", raw, Path(raw).expanduser().resolve())


def service_settings(spec: CliSpec, *, config: str | Path | None = None) -> ServiceSettings:
    """Resolve a specific service's inputs without constructing or invoking a CLI."""
    paths = resolve_paths(spec.xdg)
    if spec.config is None:
        if config is not None:
            raise ContractViolationError("This service does not declare a config source.")
        return ServiceSettings(paths, None)
    return ServiceSettings(paths, _select_config(spec.config, paths, config))


@dataclass(frozen=True)
class RuntimeContext:
    """One command's settings, policy and explicitly selected options."""

    spec: CliSpec
    settings: ServiceSettings
    command_path: tuple[str, ...]
    invocation: Mapping[str, Any]
    backend: BackendResolution | None
    runtime_guard_mode: str
    runtime_check_skipped: bool
    json_mode: bool
    jsonl_mode: bool
    debug: bool
    no_color: bool
    dry_run: bool

    @property
    def backend_name(self) -> str | None:
        return self.backend.backend_name if self.backend is not None else None

    @property
    def backend_kind(self) -> str | None:
        return self.backend.backend_kind if self.backend is not None else None

    @property
    def config_path(self) -> Path | None:
        config = self.settings.config
        return config.path if config is not None else None


_current: ContextVar[RuntimeContext | None] = ContextVar("cli_core_yo", default=None)


def get_context() -> RuntimeContext:
    """Get the innermost invocation, or fail outside CLI dispatch."""
    ctx = _current.get()
    if ctx is None:
        raise ContextNotInitializedError()
    return ctx


@contextmanager
def invocation_context(ctx: RuntimeContext) -> Iterator[None]:
    token = _current.set(ctx)
    try:
        yield
    finally:
        _current.reset(token)
