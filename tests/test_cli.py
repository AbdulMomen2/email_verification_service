from importlib.metadata import version
from subprocess import run

import pytest

from oikko_email.cli import main


def test_cli_without_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "campaign readiness engine" in capsys.readouterr().out


def test_installed_command_reports_package_version() -> None:
    result = run(["oikko-email", "--version"], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == version("oikko-email")
