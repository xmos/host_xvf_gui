# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Command-line entry point: ``host_xvf_gui`` or ``python -m host_xvf_gui``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .registers import RegisterMapError, load_register_map


def _enable_windows_dpi_awareness() -> None:
    """Stop Windows from bitmap-scaling (blurring) the window on high-DPI displays."""
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="host_xvf_gui", description="Configure an XMOS XVF3620 voice processor.")
    parser.add_argument("--port", help="connect to this serial port instead of detecting the device")
    parser.add_argument("--register-map", type=Path, metavar="CSV",
                        help="use this register map instead of the built-in one")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    try:
        import serial  # noqa: F401
    except ImportError:
        print("error: pyserial is not installed. Install it with: python -m pip install pyserial", file=sys.stderr)
        return 1
    try:
        registers = load_register_map(args.register_map)
    except RegisterMapError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    try:
        import tkinter as tk
    except ImportError as error:
        print(f"error: cannot start the GUI: {error}\nThis Python installation does not include a working Tkinter.",
              file=sys.stderr)
        return 1
    if sys.platform == "win32":
        _enable_windows_dpi_awareness()
    try:
        root = tk.Tk()
    except (RuntimeError, tk.TclError) as error:
        print(f"error: cannot start the GUI: {error}", file=sys.stderr)
        return 1

    from .app import XvfApp

    app = XvfApp(root, registers=registers, auto_detect=args.port is None)
    if args.port:
        root.after(100, lambda: app.connect_port(args.port))
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
