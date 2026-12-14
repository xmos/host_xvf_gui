# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""End-to-end tests of the window against the fake firmware.

Skipped where Tkinter or a display is unavailable, unless pytest is run with
--require-gui, as CI does, in which case they fail.
"""

import functools
import signal
import subprocess
import sys
import time

import pytest
from fake_firmware import FakeXvf3620
from test_startup_file import SW_XVF3620

from host_xvf_gui.device import PortInfo, Xvf3620Device
from host_xvf_gui.protocol import Xvf3620Link
from host_xvf_gui.settings import Settings

try:
    import tkinter as tk
except ImportError as error:  # not installed, or installed with a broken Tcl/Tk
    tk = None
    TK_IMPORT_ERROR = error

XVF_PORT = PortInfo("FAKE0", "XVF3620 (UAC2.0)", 0x20B1, 0x4E02)
TK_PROBE = "import tkinter; tkinter.Tk().destroy()"


def probe_window(code=TK_PROBE):
    """Try to open a Tk window in a child process.

    On macOS without access to the window server (for example, a CI agent
    that runs as a background service), Tk aborts the whole process instead
    of raising an error, so the test process must not try first. Returns None
    if a window opens, or the reason it cannot.
    """
    try:
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                timeout=60, check=False)
    except subprocess.TimeoutExpired:
        return "opening a Tk window did not finish within 60 s"
    if result.returncode == 0:
        return None
    if result.returncode < 0:
        try:
            how = f"was stopped by {signal.Signals(-result.returncode).name}"
        except ValueError:
            how = f"was stopped by signal {-result.returncode}"
    else:
        how = f"exited with code {result.returncode}"
    lines = result.stderr.strip().splitlines()
    detail = f": {lines[-1]}" if lines else ""
    return f"a process that opens a Tk window {how}{detail}"


@functools.lru_cache(maxsize=None)
def window_unavailable_reason():
    if tk is None:
        return f"cannot import tkinter: {TK_IMPORT_ERROR}"
    return probe_window()


class ScriptedDialogs:
    """Records every dialog and answers from pre-set responses."""

    def __init__(self):
        self.shown = []  # (kind, title, message)
        self.confirm_answer = True
        self.file = ""
        self.port = "FAKE0"
        self.change_filter = None  # None: accept every proposed change

    def info(self, title, message):
        self.shown.append(("info", title, message))

    def warning(self, title, message):
        self.shown.append(("warning", title, message))

    def error(self, title, message):
        self.shown.append(("error", title, message))

    def confirm(self, title, message):
        self.shown.append(("confirm", title, message))
        return self.confirm_answer

    def open_file(self, **_options):
        return self.file

    def save_file(self, **_options):
        return self.file

    def choose_port(self, ports):
        return self.port

    def choose_changes(self, file_name, changes):
        self.proposed = changes
        return changes if self.change_filter is None else [c for c in changes if self.change_filter(c)]

    def kinds(self):
        return [kind for kind, _title, _message in self.shown]


def test_window_probe_reports_a_crash():
    # This test does not need a display: it checks that the probe survives a
    # child process that aborts, as Tk does on macOS without a window server.
    reason = probe_window("import os; os.abort()")
    assert reason is not None and "Tk window" in reason
    if sys.platform != "win32":
        assert "SIGABRT" in reason
    assert probe_window("pass") is None


@pytest.fixture
def root(request):
    def unavailable(reason):
        if request.config.getoption("--require-gui"):
            pytest.fail(f"the window tests need Tkinter and a display: {reason}", pytrace=False)
        pytest.skip(reason)

    reason = window_unavailable_reason()
    if reason:
        unavailable(reason)
    try:
        root = tk.Tk()
    except tk.TclError as error:
        unavailable(f"no display: {error}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def firmware(registers):
    return FakeXvf3620(registers, ignore_writes=(0x01,))


@pytest.fixture
def app(root, registers, firmware, tmp_path):
    from host_xvf_gui.app import XvfApp

    def opener(port):
        device = Xvf3620Device(Xvf3620Link(firmware, timeout=0.2), port)
        device.read_info()
        return device

    application = XvfApp(root, registers=registers, settings=Settings(tmp_path / "settings.json"),
                         dialogs=ScriptedDialogs(), lister=lambda: [XVF_PORT], opener=opener, auto_detect=False)
    yield application
    if not application._closing:
        application.worker.cancel_all()
        application.worker.stop()


def settle(app, timeout=5.0):
    """Run the event loop until the worker is idle and its results delivered."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.root.update()
        # An idle worker may still have results waiting for the next Tk pump.
        # Deliver them now: a completion can queue more work (e.g. Read All).
        if not app.worker.busy and app.worker.drain() == 0:
            return
        time.sleep(0.01)
    raise AssertionError("GUI did not settle")


def select(app, name):
    register = app.registers.by_name[name]
    app.tree.selection_set(register.key)
    app.root.update()
    return register


def connect(app):
    app.detect()
    settle(app)
    assert app.device is not None


@pytest.mark.parametrize("column", ["name", "module", "access"])
def test_text_column_heading_toggles_sort_direction(app, column):
    command = app.tree.heading(column, "command")
    for descending in (False, True):
        app.root.tk.call(command)
        labels = [app.tree.set(row, column).casefold() for row in app.tree.get_children()]
        assert labels == sorted(labels, reverse=descending)
        assert app.tree.heading(column, "text").endswith("▼" if descending else "▲")


def test_numeric_sort_keeps_selection_and_unread_values_last(app):
    select(app, "AFENEXT_AEC_ON_OFF")
    app.write_var.set("1")
    app._store({0x00: 10, 0x01: 2, 0x10: 100})

    app.root.tk.call(app.tree.heading("value", "command"))
    assert app.tree.get_children()[:3] == ("0x01", "0x00", "0x10")
    app.root.tk.call(app.tree.heading("value", "command"))
    assert app.tree.get_children()[:3] == ("0x10", "0x00", "0x01")

    app._store({0x01: 20})
    assert app.tree.get_children()[:3] == ("0x10", "0x01", "0x00")
    app.root.update()
    assert app.tree.selection() == ("0x00",)
    assert app.write_var.get() == "1"

    app.filter_var.set("on_off")
    assert app.tree.get_children()[:2] == ("0x10", "0x00")
    app.root.tk.call(app.tree.heading("id", "command"))
    ids = [int(row, 16) for row in app.tree.get_children()]
    assert ids == sorted(ids)


def test_detect_connects_and_reads_everything(app, firmware):
    firmware.values[0x33] = 30
    connect(app)
    assert "lib_afenext 1.0.0" in app.device_var.get()
    assert len(app.values) == len(app.registers)
    assert app.tree.set("0x33", "value") == "30"


def test_nothing_found(app):
    app.lister = lambda: [PortInfo("COM1", "Bluetooth", 0x1234, 0x5678)]
    app.detect()
    settle(app)
    assert app.device is None
    assert "No XVF3620" in app.status_var.get()


def test_patch_release_allows_writes_with_a_warning(app, firmware):
    firmware.values[0xF2] = 1  # lib_afenext 1.0.1
    connect(app)
    select(app, "AFENEXT_AGC_MIN_GAIN_DB")
    assert app.write_button.instate(["!disabled"])
    assert "Patch releases share a register map" in app.console.get("1.0", "end")
    app.write_var.set("40")
    app.write_selected()
    settle(app)
    assert firmware.values[0x33] == 40
    assert app.dialogs.shown == []


def test_version_mismatch_allows_reads_but_not_writes(app, firmware):
    firmware.values[0xF1] = 1  # lib_afenext 1.1.0
    connect(app)
    select(app, "AFENEXT_AGC_MIN_GAIN_DB")
    assert app.write_button.instate(["disabled"])
    firmware.commands.clear()
    app.read_selected()
    app.command_var.set("s 0x33 40")
    app.send_command()
    settle(app)
    assert firmware.commands == ["g 0x33"]
    assert app.dialogs.kinds() == ["error"]


def test_write_is_read_back(app, firmware):
    connect(app)
    register = select(app, "AFENEXT_AGC_MIN_GAIN_DB")
    app.write_var.set("0x28")
    app.write_selected()
    settle(app)
    assert firmware.values[register.reg_id] == 40
    assert app.current_var.get() == "40"
    assert app.dialogs.shown == []


def test_out_of_range_write_is_refused(app, firmware):
    connect(app)
    select(app, "AFENEXT_AGC_MIN_GAIN_DB")
    firmware.commands.clear()
    app.write_var.set("300")
    app.write_selected()
    settle(app)
    assert app.dialogs.kinds() == ["error"]
    assert firmware.commands == []


def test_ignored_write_is_reported(app, firmware):
    connect(app)
    select(app, "AFENEXT_HIGHPASS_CUTOFF")
    app.write_var.set("100")
    app.write_selected()
    settle(app)
    assert app.dialogs.kinds() == ["warning"]
    assert app.current_var.get() == "150"


def test_read_only_register_cannot_be_written(app):
    connect(app)
    select(app, "AFENEXT_AGC_INIT_GAIN_DB")
    assert app.write_button.instate(["disabled"])
    assert "read-only" in app.write_note.get()


def test_console_command(app, firmware):
    connect(app)
    app.command_var.set("s AFENEXT_AI_DENOISING_LEVEL 20")
    app.send_command()
    settle(app)
    assert firmware.values[0x61] == 20
    assert app.tree.set("0x61", "value") == "20"
    assert "AFENEXT_AI_DENOISING_LEVEL = 20" in app.console.get("1.0", "end")


def test_polls_do_not_starve_user_actions(app, firmware):
    connect(app)
    select(app, "AFENEXT_AGC_MIN_GAIN_DB")
    app.auto_ms.set("200")
    app.auto_var.set(True)
    app._schedule("selected")
    app.write_var.set("50")
    app.write_selected()
    settle(app)
    assert firmware.values[0x33] == 50
    app.auto_var.set(False)
    app._schedule("selected")


def test_settings_file_round_trip(app, firmware, tmp_path):
    connect(app)
    path = tmp_path / "snapshot.json"  # not settings.json: that holds the app's own preferences
    firmware.values[0x33] = 44
    app.dialogs.file = str(path)
    app.save_settings_file()
    settle(app)
    assert path.is_file()

    firmware.values[0x33] = 0
    app.apply_settings_file()
    settle(app)
    assert firmware.values[0x33] == 44
    assert app.dialogs.kinds() == ["confirm"]
    # HIGHPASS_CUTOFF is ignored by this firmware but holds its default, so it still matches.
    assert app.status_var.get() == "Applied 20 settings from snapshot.json"


def test_settings_file_reports_values_not_applied(app, firmware, tmp_path):
    connect(app)
    path = tmp_path / "snapshot.json"
    firmware.values[0x01] = 120  # as if set before this firmware started ignoring writes
    app.dialogs.file = str(path)
    app.save_settings_file()
    settle(app)
    firmware.values[0x01] = 150
    app.apply_settings_file()
    settle(app)
    assert app.dialogs.kinds() == ["confirm", "warning"]
    assert "AFENEXT_HIGHPASS_CUTOFF: wrote 120, reads back 150" in app.dialogs.shown[-1][2]


def test_script(app, firmware, tmp_path):
    connect(app)
    script = tmp_path / "script.txt"
    script.write_text("# tune\ns AFENEXT_AGC_MAX_GAIN_DB 70\ns 0x61 30\ng 0x61\n")
    app.dialogs.file = str(script)
    app.run_script()
    settle(app)
    assert (firmware.values[0x34], firmware.values[0x61]) == (70, 30)
    assert app.status_var.get() == "script.txt: 3 commands run"


def test_script_with_an_error_does_not_run(app, firmware, tmp_path):
    connect(app)
    script = tmp_path / "script.txt"
    script.write_text("s 0x34 70\ns 0x61 999\n")
    app.dialogs.file = str(script)
    firmware.commands.clear()
    app.run_script()
    settle(app)
    assert firmware.commands == []
    assert app.dialogs.kinds() == ["error"]


def test_update_startup_file(app, firmware, tmp_path):
    path = tmp_path / "startup_control.xc"
    path.write_text(SW_XVF3620)
    connect(app)
    for reg_id, value in {0x33: 30, 0x34: 80, 0x41: 10, 0x43: 4, 0x11: 2}.items():
        firmware.values[reg_id] = value
    app.dialogs.file = str(path)
    app.update_startup_file()
    settle(app)
    assert [change.register.name for change in app.dialogs.proposed] == ["AFENEXT_ES_STRENGTH"]
    assert "handle_reg_write(AFENEXT_ES_STRENGTH, 2, hci, hci_aec);" in path.read_text()
    assert (tmp_path / "startup_control.xc.bak").read_text() == SW_XVF3620


def test_connection_loss_disconnects(app, firmware):
    connect(app)
    firmware.unplug()
    app.read_all()
    settle(app)
    assert app.device is None
    assert app.dialogs.kinds() == ["error"]
    assert all(widget.instate(["disabled"]) for widget in app._device_controls)


def test_close(app):
    connect(app)
    app.close()
    assert app._closing
