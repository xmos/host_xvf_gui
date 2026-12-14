# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Release hygiene not covered by the XMOS repository checks.

Licence headers, the licence file and the README, settings.yml and
changelog formats are checked by the repository checks in CI.
"""

import re
import subprocess
import sys
from pathlib import Path

import host_xvf_gui

REPO_ROOT = Path(__file__).resolve().parent.parent


def read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_versions_match():
    # The repository checks compare README.rst, settings.yml and CHANGELOG.rst
    # but not the Python package version.
    version = host_xvf_gui.__version__
    assert re.search(rf"^:version: {re.escape(version)}$", read("README.rst"), re.MULTILINE)
    assert re.search(rf"^version: {re.escape(version)}$", read("settings.yml"), re.MULTILINE)
    assert re.search(rf'^version = "{re.escape(version)}"$', read("pyproject.toml"), re.MULTILINE)
    changelog = [line for line in read("CHANGELOG.rst").splitlines()[3:] if line.strip()]
    assert changelog[0] == version


def test_command_line_without_a_display():
    result = subprocess.run([sys.executable, "-m", "host_xvf_gui", "--version"], cwd=REPO_ROOT,
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0
    assert host_xvf_gui.__version__ in result.stdout
