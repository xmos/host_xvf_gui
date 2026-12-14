#############################################
host_xvf_gui: GUI for configuring XVF devices
#############################################

Installation
============

Use Python 3.10 or later with Tkinter. On Windows, include Tcl/Tk when
installing Python. On Linux, install your distribution's Tkinter package if
it is not already present (for example, ``python3-tk`` on Debian or Ubuntu).

On macOS, use a Python that includes Tk 8.6 or later, such as one from the
python.org installer or from ``uv python install``. Python builds that use
the Tk 8.5 framework supplied with macOS can open a blank window. To check
which Tk a Python uses, run::

    python3 -c "import tkinter; print(tkinter.TkVersion)"

From the repository root, on macOS or Linux::

    python3 -m venv .venv
    .venv/bin/python -m pip install .
    .venv/bin/host_xvf_gui

On Windows::

    py -3 -m venv .venv
    .venv\Scripts\python -m pip install .
    .venv\Scripts\host_xvf_gui

If the window does not open, run ``python -m tkinter`` with the same Python
to check that Tk and a graphical display are available.

Connecting
==========

Connect a board running XVF3620 USB firmware, such as the ``UA`` build of
``sw_xvf3620``. This firmware exposes a USB CDC virtual COM port. Close any
serial terminal using the same port. On Linux your account needs permission
to access the serial device.

The GUI detects standard XMOS XVF3620 USB IDs at startup. To choose a port
yourself, select **Device > Connect to Port**, or launch with
``host_xvf_gui --port COM3`` (substitute your port). The device banner shows
the library and DSP versions. The included register map was generated from
``lib_afenext`` 1.0.0 and applies to any 1.0.x release; a different patch
release is noted in the console. With a different major or minor version,
register writes and startup edits are disabled.

Reading and writing registers
=============================

Filter by register name, address, module or description. Click a column
heading to sort by it; click again to reverse the order. Select an entry
to see its range and default in the **Register** tab, then use **Read** or
enable **Auto refresh**. Select **Add to Watch List** to monitor that
register alongside others in the **Watch List** tab.

Enter a decimal or ``0x``-prefixed hexadecimal value and select **Write**.
The value shown under **On device** comes from a device read. A write that
receives an acknowledgement but reads back differently is reported in the
console. An I/O error may leave the outcome of the write unknown; read the
register again after reconnecting.

The console and **Run Script** accept one command per line. Either a
register address or its name works::

    g 0x33
    s AFENEXT_AGC_MAX_GAIN_DB 80
    g AFENEXT_AGC_MAX_GAIN_DB

An address absent from the map can be read for diagnostics. Writes require a
writable register in the map. Script files can contain blank lines and full-line comments starting with
``#``, ``;`` or ``//``. The GUI validates the whole file before sending
anything. Device communication failures can stop a script after earlier
commands have run.

Saving and restoring settings
=============================

**Save Settings File** reads the writable registers and saves them to JSON.
**Apply Settings File** validates an XVF3620 snapshot and asks for
confirmation before writing. The original *Unified XVF register snapshot*
format is accepted for XVF3620. Read-only entries are skipped. Individual
writes are verified; consult the console if any fail.

Use **Actions > Export Values as CSV** to export the values already read,
including read-only registers.

Updating firmware startup values
================================

Choose **Update Startup File** and select the application's
``startup_control.xc``. The GUI reads the writable registers, then previews
changes to simple ``handle_reg_write`` statements inside
``startup_control()``. You can deselect any change. A write for a register
at its documented default can be removed. Use a matching register map and
review the preview against your application defaults.

The original file is saved as ``startup_control.xc.bak`` when changes are
applied. Rebuild and reflash the application separately for those settings
to take effect.

Development
===========

With the virtual environment active, run the tests from the repository
root::

    cd tests
    python -m pip install -r requirements.txt
    python -m pytest

The tests use a simulated serial device. The window tests also require
Tkinter and a graphical display; they skip when either is unavailable, or
fail if ``--require-gui`` is given, as CI does.
To regenerate the register map from a matching source checkout, run from
the repository root::

    python tools/update_register_map.py --lib-afenext /path/to/lib_afenext

Set ``LIB_AFENEXT_PATH`` to the same checkout when running tests to
compare the checked-in register map with freshly generated output.
