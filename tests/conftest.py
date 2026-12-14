# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
sys.path.insert(0, str(TESTS_DIR))
sys.path.insert(0, str(REPO_ROOT))

from fake_firmware import FakeXvf3620  # noqa: E402
from host_xvf_gui.device import Xvf3620Device  # noqa: E402
from host_xvf_gui.protocol import Xvf3620Link  # noqa: E402
from host_xvf_gui.registers import load_register_map  # noqa: E402


def pytest_addoption(parser):
    parser.addoption(
        "--require-gui", action="store_true", default=False,
        help="fail, rather than skip, the window tests when Tkinter or a display is unavailable (used by CI)",
    )


@pytest.fixture(scope="session")
def registers():
    return load_register_map()


@pytest.fixture
def fake(registers):
    return FakeXvf3620(registers)


@pytest.fixture
def link(fake):
    return Xvf3620Link(fake, timeout=0.2)


@pytest.fixture
def device(link):
    return Xvf3620Device(link, "FAKE0")
