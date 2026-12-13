"""Package version comes from installed distribution metadata."""

from importlib.metadata import PackageNotFoundError

import pytest

import cli_core_yo


def test_import_reports_installed_version(monkeypatch) -> None:
    monkeypatch.setattr(cli_core_yo, "version", lambda name: "9.9.9")
    assert cli_core_yo.__version__ == "9.9.9"


def test_missing_distribution_metadata(monkeypatch) -> None:
    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(cli_core_yo, "version", missing)
    with pytest.raises(PackageNotFoundError):
        _ = cli_core_yo.__version__
