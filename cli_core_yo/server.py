"""Independent log, environment and display utilities for service commands."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def new_log_path(log_dir: Path, prefix: str = "server") -> Path:
    """Return a timestamped log file path under *log_dir*."""
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return log_dir / f"{prefix}_{ts}.log"


def latest_log(log_dir: Path, prefix: str = "server") -> Path | None:
    """Return the most recent ``{prefix}_*.log`` file, or None."""
    if not log_dir.exists():
        return None
    logs = sorted(log_dir.glob(f"{prefix}_*.log"), reverse=True)
    return logs[0] if logs else None


def list_logs(log_dir: Path, prefix: str = "server", limit: int = 20) -> list[Path]:
    """Return up to *limit* log files sorted newest-first."""
    if not log_dir.exists():
        return []
    return sorted(log_dir.glob(f"{prefix}_*.log"), reverse=True)[:limit]


def tail_follow(log_file: Path, lines: int = 50) -> None:
    """``tail -f -n`` wrapper -- blocks until Ctrl-C."""
    subprocess.run(["tail", "-f", "-n", str(lines), str(log_file)], check=True)


# -- Env file sourcing ----------------------------------------------------------


def source_env_file(env_file: Path) -> None:
    """Parse a simple KEY=VALUE ``.env`` file into ``os.environ``.

    Ignores comments (``#``) and blank lines.  Strips surrounding quotes.
    Missing files raise FileNotFoundError.
    """
    with open(env_file) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip().strip('"').strip("'")
            os.environ[key.strip()] = value


# -- Display helpers -------------------------------------------------------------


def display_host(host: str) -> str:
    """Map bind-all addresses to ``localhost`` for user-facing URLs."""
    if host in ("0.0.0.0", "::", "127.0.0.1"):
        return "localhost"
    return host
