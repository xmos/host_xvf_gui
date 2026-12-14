# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""The main window of the XVF3620 control GUI.

All device I/O runs on a single background worker (see ``worker.py``); this
module only builds widgets, submits jobs and presents their results.
"""

from __future__ import annotations

import csv
import traceback
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import font, ttk
from typing import Callable

from . import __version__
from .commands import Command, parse_command, parse_script
from .device import PortInfo, WriteResult, Xvf3620Device, detect_device, list_ports, open_port
from .dialogs import Dialogs, ToolTip
from .protocol import ConnectionLost, ProtocolError
from .registers import Register, RegisterMap, load_register_map, parse_value
from .settings import Settings
from .snapshot import SnapshotError, load_snapshot, save_snapshot
from .startup_file import (
    StartupFile,
    StartupFileError,
    apply_startup_changes,
    plan_startup_changes,
    read_startup_file,
    write_startup_file,
)
from .worker import POLL, USER, JobContext, Worker

LOG_LIMIT = 2000  # console lines kept
PUMP_MS = 30  # how often worker results are collected
MIN_POLL_MS = 200
DEFAULT_POLL_MS = "1000"
COLOURS = {"idle": "#888888", "busy": "#d99a00", "ok": "#159447", "error": "#c62828"}
NOT_CONNECTED = "Connect to an XVF3620 first (Device > Detect)."
NO_SELECTION = "Choose a row to see its description and controls. You can browse the register map offline."


def _major_minor(version: str) -> tuple[str, ...]:
    """The major and minor parts of a version such as ``1.0.2``."""
    return tuple(version.split(".")[:2])


class XvfApp:
    """The application. ``root`` is the Tk root window it builds into."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        registers: RegisterMap | None = None,
        settings: Settings | None = None,
        dialogs: Dialogs | None = None,
        lister: Callable[[], list[PortInfo]] = list_ports,
        opener: Callable[[str], Xvf3620Device] = open_port,
        auto_detect: bool = True,
    ):
        self.root = root
        self.registers = registers or load_register_map()
        self.settings = settings or Settings()
        self.dialogs = dialogs or Dialogs(root)
        self.lister = lister
        self.opener = opener
        self.device: Xvf3620Device | None = None
        self.current: Register | None = None
        self.values: dict[int, int] = {}
        self.watches: list[Register] = []
        self._sort_column = "id"
        self._sort_descending = False
        self.worker = Worker(on_unhandled_error=self._job_failed)
        self._closing = False
        self._draining = False
        self._timers: dict[str, str] = {}
        self._last_poll_error: str | None = None
        self._device_controls: list[ttk.Widget] = []
        self._device_menu_items: list[tuple[tk.Menu, int]] = []

        root.title(f"XVF3620 Control GUI {__version__}")
        root.geometry("1240x760")
        root.minsize(980, 620)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self._populate_tree()
        first_register = self.tree.get_children()[0]
        self.tree.selection_set(first_register)
        self.tree.focus(first_register)
        self._on_select()
        self._set_connected(None)
        self._set_status("Not connected", "idle")
        self._pump()
        if auto_detect:
            root.after(100, self.detect)

    # ------------------------------------------------------------------ layout

    def _device_control(self, widget: ttk.Widget) -> ttk.Widget:
        """Register a widget that is only usable while a device is connected."""
        self._device_controls.append(widget)
        return widget

    def _build(self) -> None:
        default_font = font.nametofont("TkDefaultFont", root=self.root)
        self.title_font = default_font.copy()
        self.title_font.configure(size=abs(default_font.cget("size")) + 6, weight="bold")
        self.heading_font = default_font.copy()
        self.heading_font.configure(weight="bold")
        ttk.Style(self.root).configure(
            "Xvf.Treeview", rowheight=default_font.metrics("linespace") + 10,
        )
        self._build_menu()
        self._build_header()
        self._build_footer()  # packed before the panes so it never gets squeezed out
        pane = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
        left = ttk.Frame(pane, padding=(0, 0, 10, 0))
        workspace = ttk.Notebook(pane)
        pane.add(left, weight=3)
        pane.add(workspace, weight=2)
        self._build_register_list(left)

        register_tab = ttk.Frame(workspace, padding=14)
        watch_tab = ttk.Frame(workspace, padding=14)
        console_tab = ttk.Frame(workspace, padding=14)
        workspace.add(register_tab, text="Register", underline=0)
        workspace.add(watch_tab, text="Watch List", underline=0)
        workspace.add(console_tab, text="Console", underline=0)
        workspace.enable_traversal()
        self._build_value(register_tab)
        self._build_details(register_tab)
        self._build_watch(watch_tab)
        self._build_console(console_tab)

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)
        device = tk.Menu(menubar, tearoff=False)
        device.add_command(label="Detect", command=self.detect)
        device.add_command(label="Connect to Port…", command=self.connect_port)
        device.add_command(label="Disconnect", command=self.disconnect)
        self._device_menu_items.append((device, 2))
        device.add_separator()
        device.add_command(label="Quit", command=self.close)
        menubar.add_cascade(label="Device", menu=device)

        actions = tk.Menu(menubar, tearoff=False)
        entries = (
            ("Read All Registers", self.read_all),
            ("Run Script…", self.run_script),
            ("Save Settings File…", self.save_settings_file),
            ("Apply Settings File…", self.apply_settings_file),
            ("Update Startup File…", self.update_startup_file),
        )
        for index, (label, command) in enumerate(entries):
            actions.add_command(label=label, command=command)
            self._device_menu_items.append((actions, index))
        actions.add_separator()
        actions.add_command(label="Export Values as CSV…", command=self.export_csv)
        menubar.add_cascade(label="Actions", menu=actions)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="About", command=self.about)
        menubar.add_cascade(label="Help", menu=help_menu)
        self.root.configure(menu=menubar)

    def _build_header(self) -> None:
        bar = ttk.Frame(self.root, padding=(16, 12))
        bar.pack(fill=tk.X)
        connection = ttk.Frame(bar)
        connection.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(connection, text="XVF3620 Control", font=self.title_font).pack(anchor="w")
        self.device_var = tk.StringVar(value="Not connected")
        ttk.Label(connection, textvariable=self.device_var).pack(anchor="w", pady=(2, 0))

        controls = ttk.Frame(bar)
        controls.pack(side=tk.RIGHT, padx=(12, 0))
        detect = ttk.Button(controls, text="Detect", command=self.detect)
        detect.pack(side=tk.LEFT)
        ToolTip(detect, "Find a USB-connected XVF3620 and connect to it")
        connect = ttk.Button(controls, text="Connect to Port…", command=self.connect_port)
        connect.pack(side=tk.LEFT, padx=6)
        ToolTip(connect, "Choose the serial port yourself, for firmware with non-standard USB IDs")
        self._device_control(ttk.Button(controls, text="Disconnect", command=self.disconnect)).pack(side=tk.LEFT)
        ttk.Separator(self.root).pack(fill=tk.X)

    def _build_register_list(self, parent: ttk.Frame) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(bar, text="Filter registers").pack(side=tk.LEFT, padx=(0, 8))
        self.filter_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.filter_var, width=20).pack(side=tk.LEFT, fill=tk.X, expand=True)
        read_all = self._device_control(ttk.Button(bar, text="Read All", command=self.read_all))
        read_all.pack(side=tk.RIGHT, padx=(8, 0))
        ToolTip(read_all, "Read every register from the device")

        columns = (
            ("name", "Register", 270, 245, True, "w"),
            ("id", "ID", 52, 52, False, "center"),
            ("module", "Module", 108, 96, True, "w"),
            ("access", "Access", 88, 78, False, "w"),
            ("value", "Value", 56, 56, False, "e"),
            ("range", "Range", 108, 95, True, "w"),
        )
        table = ttk.Frame(parent)
        table.pack(fill=tk.BOTH, expand=True)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table, columns=[column[0] for column in columns], show="headings",
            selectmode="browse", style="Xvf.Treeview",
        )
        self._register_headings = {}
        for key, heading, width, minimum, stretch, anchor in columns:
            self._register_headings[key] = heading
            self.tree.heading(key, anchor=anchor, command=lambda column=key: self._sort_by(column))
            self.tree.column(key, width=width, minwidth=minimum, stretch=stretch, anchor=anchor)
        self._update_sort_headings()
        vertical = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        horizontal = ttk.Scrollbar(table, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.filter_var.trace_add("write", lambda *_args: self._populate_tree())

    def _build_details(self, parent: ttk.Frame) -> None:
        self.detail_vars = {label: tk.StringVar(value="—") for label in ("Name", "ID", "Access", "Range", "Default")}
        self.detail_vars["Name"].set("Select a register")
        ttk.Label(parent, textvariable=self.detail_vars["Name"], font=self.heading_font).pack(anchor="w")

        facts = ttk.Frame(parent)
        facts.pack(fill=tk.X, pady=(10, 8))
        for column, label in enumerate(("ID", "Access", "Range", "Default")):
            facts.columnconfigure(column, weight=1)
            ttk.Label(facts, text=label, font=self.heading_font).grid(row=0, column=column, sticky="w")
            ttk.Label(facts, textvariable=self.detail_vars[label]).grid(row=1, column=column, sticky="w", pady=(2, 0))

        description_box = ttk.Frame(parent)
        description_box.pack(fill=tk.BOTH, expand=True)
        self.description = tk.Text(
            description_box, width=1, height=5, wrap="word", relief="flat", borderwidth=0,
            highlightthickness=0, font="TkDefaultFont", takefocus=False,
        )
        style = ttk.Style(self.root)
        for option in ("foreground", "background"):
            colour = style.lookup("TLabel", option)
            if colour:
                self.description.configure(**{option: colour})
        scroll = ttk.Scrollbar(description_box, orient=tk.VERTICAL, command=self.description.yview)
        self.description.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.description.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._set_description(NO_SELECTION)

    def _build_value(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent, padding=(0, 12, 0, 0))
        frame.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Separator(frame).pack(fill=tk.X, pady=(0, 10))

        row = ttk.Frame(frame)
        row.pack(fill=tk.X)
        ttk.Label(row, text="On device", font=self.heading_font).pack(side=tk.LEFT)
        self.current_var = tk.StringVar(value="-")
        ttk.Label(row, textvariable=self.current_var, font=self.heading_font, width=5).pack(side=tk.LEFT, padx=6)
        self._device_control(ttk.Button(row, text="Read", command=self.read_selected)).pack(side=tk.LEFT)

        row = ttk.Frame(frame)
        row.pack(fill=tk.X, pady=(6, 0))
        self.auto_var = tk.BooleanVar(value=False)
        self.auto_ms = tk.StringVar(value=DEFAULT_POLL_MS)
        ttk.Checkbutton(row, text="Auto refresh every", variable=self.auto_var,
                        command=lambda: self._schedule("selected")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Entry(row, textvariable=self.auto_ms, width=6).pack(side=tk.LEFT)
        ttk.Label(row, text="ms").pack(side=tk.LEFT, padx=(2, 0))

        row = ttk.Frame(frame)
        row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(row, text="New value:").pack(side=tk.LEFT)
        self.write_var = tk.StringVar()
        self.write_spin = ttk.Spinbox(row, textvariable=self.write_var, width=8, from_=0, to=255, increment=1)
        self.write_spin.pack(side=tk.LEFT, padx=6)
        self.write_spin.bind("<Return>", lambda _event: self.write_selected())
        self.write_button = ttk.Button(row, text="Write", command=self.write_selected)
        self.write_button.pack(side=tk.LEFT)
        ToolTip(self.write_button, "Write the value, then read it back to confirm the device accepted it")

        row = ttk.Frame(frame)
        row.pack(fill=tk.X, pady=(8, 0))
        self.default_button = ttk.Button(row, text="Use Default", command=self._use_default)
        self.default_button.pack(side=tk.LEFT)
        ttk.Button(row, text="Add to Watch List", command=self.add_watch).pack(side=tk.RIGHT)
        self.write_note = tk.StringVar()
        ttk.Label(frame, textvariable=self.write_note).pack(anchor="w", pady=(4, 0))

    def _build_watch(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame)
        bar.pack(fill=tk.X)
        add = ttk.Button(bar, text="Add", command=self.add_watch)
        add.pack(side=tk.LEFT)
        ToolTip(add, "Add the selected register to the watch list")
        ttk.Button(bar, text="Remove", command=self.remove_watch).pack(side=tk.LEFT, padx=4)
        self._device_control(ttk.Button(bar, text="Read Now", command=self.read_watches)).pack(side=tk.LEFT)

        bar = ttk.Frame(frame)
        bar.pack(fill=tk.X, pady=(8, 0))
        self.watch_auto = tk.BooleanVar(value=False)
        self.watch_ms = tk.StringVar(value=DEFAULT_POLL_MS)
        ttk.Checkbutton(bar, text="Auto refresh every", variable=self.watch_auto,
                        command=lambda: self._schedule("watch")).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Entry(bar, textvariable=self.watch_ms, width=6).pack(side=tk.LEFT)
        ttk.Label(bar, text="ms").pack(side=tk.LEFT, padx=(2, 0))
        table = ttk.Frame(frame)
        table.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self.watch_tree = ttk.Treeview(
            table, columns=("name", "value"), show="headings", height=5, style="Xvf.Treeview",
        )
        self.watch_tree.heading("name", text="Register", anchor="w")
        self.watch_tree.heading("value", text="Value", anchor="e")
        self.watch_tree.column("name", width=280, stretch=True)
        self.watch_tree.column("value", width=70, stretch=False, anchor="e")
        scroll = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.watch_tree.yview)
        self.watch_tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.watch_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    def _build_console(self, frame: ttk.Frame) -> None:
        toolbar = ttk.Frame(frame)
        toolbar.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(toolbar, text="Device log", font=self.heading_font).pack(side=tk.LEFT)
        self._device_control(ttk.Button(toolbar, text="Run Script…", command=self.run_script)).pack(side=tk.RIGHT)

        entry_row = ttk.Frame(frame)
        entry_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        self.command_var = tk.StringVar()
        entry = self._device_control(ttk.Entry(entry_row, textvariable=self.command_var, width=1))
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        entry.bind("<Return>", lambda _event: self.send_command())
        ToolTip(entry, "g <register>  or  s <register> <value>\nA register can be a name or an ID such as 0x33")
        self._device_control(ttk.Button(entry_row, text="Send", command=self.send_command)).pack(side=tk.LEFT, padx=4)
        self.console = tk.Text(frame, width=1, height=8, wrap="word", state="disabled", font="TkFixedFont", padx=8, pady=6)
        scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.console.yview)
        self.console.configure(yscrollcommand=scroll.set)
        self.console.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.console.tag_configure("error", foreground=COLOURS["error"])
        self.console.tag_configure("warning", foreground="#b26a00")
        self.console.tag_configure("command", foreground="#1f5fbf")

    def _build_footer(self) -> None:
        footer = ttk.Frame(self.root)
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Separator(footer).pack(fill=tk.X)
        actions = ttk.Frame(footer, padding=(16, 8))
        actions.pack(fill=tk.X)
        ttk.Label(actions, text="Configuration", font=self.heading_font).pack(side=tk.LEFT, padx=(0, 12))
        buttons = (
            ("Save Settings File…", self.save_settings_file, "Read the writable registers and save them to a JSON file"),
            ("Apply Settings File…", self.apply_settings_file, "Write the values in a JSON settings file to the device"),
            ("Update Startup File…", self.update_startup_file,
             "Make the firmware's startup_control.xc boot with the device's current values"),
        )
        for label, command, tip in buttons:
            button = self._device_control(ttk.Button(actions, text=label, command=command))
            button.pack(side=tk.LEFT, padx=(0, 6))
            ToolTip(button, tip)

        ttk.Separator(footer).pack(fill=tk.X)
        status = ttk.Frame(footer, padding=(16, 5))
        status.pack(fill=tk.X)
        status.columnconfigure(1, weight=1)
        self.status_var = tk.StringVar()
        self.status_light = ttk.Label(status, text="●", foreground=COLOURS["idle"])
        self.status_light.grid(row=0, column=0, padx=(0, 6))
        ttk.Label(status, textvariable=self.status_var).grid(row=0, column=1, sticky="ew")
        self.progress_text = tk.StringVar()
        self.progress_count = ttk.Label(status, textvariable=self.progress_text, width=8, anchor="e")
        self.progress_count.grid(row=0, column=3)
        self.progress_var = tk.IntVar(value=0)
        self.progress = ttk.Progressbar(status, variable=self.progress_var, maximum=1, length=140)
        self.progress.grid(row=0, column=2, padx=(8, 0))

    # --------------------------------------------------------- general helpers

    def log(self, text: str, tag: str = "info") -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.console.configure(state="normal")
        self.console.insert(tk.END, f"[{stamp}] {text}\n", tag)
        excess = int(self.console.index("end-1c").split(".")[0]) - LOG_LIMIT
        if excess > 0:
            self.console.delete("1.0", f"{excess + 1}.0")
        self.console.configure(state="disabled")
        self.console.see(tk.END)

    def _set_status(self, text: str, state: str = "ok") -> None:
        self.status_var.set(text)
        self.status_light.configure(foreground=COLOURS[state])

    def _start_progress(self, total: int, text: str) -> None:
        self.progress.grid()
        self.progress_count.grid()
        self.progress.configure(maximum=max(1, total))
        self.progress_var.set(0)
        self.progress_text.set(f"0/{total}")
        self._set_status(text + "…", "busy")

    def _progress(self, done: int, total: int) -> None:
        self.progress_var.set(done)
        self.progress_text.set(f"{done}/{total}")

    def _end_progress(self) -> None:
        self.progress_var.set(0)
        self.progress_text.set("")
        self.progress.grid_remove()
        self.progress_count.grid_remove()

    def _require_device(self, title: str) -> Xvf3620Device | None:
        if self.device is None:
            self.dialogs.info(title, NOT_CONNECTED)
        return self.device

    def _matching_map(self) -> bool:
        """True if the device's lib_afenext major.minor matches the register map's.

        Patch releases do not change the register map, so they are accepted.
        """
        device = self.device
        expected = self.registers.source_version
        if device is None:
            return False
        if not expected:
            return True
        return device.info is not None and _major_minor(device.info.library_text) == _major_minor(expected)

    def _require_matching_map(self, title: str) -> bool:
        if self._matching_map():
            return True
        self.dialogs.error(title, "Writes are disabled: the device's lib_afenext version does not match this GUI's "
                                  f"register map (lib_afenext {self._map_series()}).")
        return False

    def _map_series(self) -> str:
        return ".".join(_major_minor(self.registers.source_version)) + ".x"

    def _submit(self, function: Callable[[JobContext], object], on_done: Callable[[object], None], *,
                progress: bool = False, **options) -> bool:
        """Submit a job; a job with ``progress`` drives the footer progress bar."""
        error_handler = options.pop("on_error", self._job_failed)

        def done(result: object) -> None:
            if progress:
                self._end_progress()
            on_done(result)

        def failed(error: Exception) -> None:
            if progress:
                self._end_progress()
            error_handler(error)

        options["on_error"] = failed
        if progress:
            options.setdefault("on_progress", self._progress)
        return self.worker.submit(function, on_done=done, **options)

    def _pump(self) -> None:
        """Deliver worker results on the GUI thread."""
        if self._closing:
            return
        if not self._draining:  # a modal dialog opened by a callback re-enters the event loop
            self._draining = True
            try:
                self.worker.drain()
            except Exception:  # a bug in a callback must not stop result delivery
                self.log("Internal error:\n" + traceback.format_exc(), "error")
            finally:
                self._draining = False
        self._timers["pump"] = self.root.after(PUMP_MS, self._pump)

    def _job_failed(self, error: Exception) -> None:
        if isinstance(error, ConnectionLost):
            self._connection_lost(error)
        elif isinstance(error, (ProtocolError, ValueError, OSError)):
            self.log(str(error), "error")
            self._set_status(str(error), "error")
        else:
            details = "".join(traceback.format_exception(type(error), error, error.__traceback__))
            self.log("Internal error:\n" + details, "error")
            self._set_status(f"Internal error: {error}", "error")

    # -------------------------------------------------------------- connection

    def _set_connected(self, device: Xvf3620Device | None) -> None:
        self.device = device
        enabled = device is not None
        for widget in self._device_controls:
            widget.state(["!disabled"] if enabled else ["disabled"])
        for menu, index in self._device_menu_items:
            menu.entryconfigure(index, state=tk.NORMAL if enabled else tk.DISABLED)
        if device is None:
            self.device_var.set("Not connected")
            self._end_progress()
        else:
            text = f"XVF3620 on {device.port}"
            if device.info is not None:
                text += f"   lib_afenext {device.info.library_text}, DSP {device.info.dsp_text}"
            self.device_var.set(text)
        self.values.clear()
        self._refresh_values()
        self._update_write_controls()

    def detect(self) -> None:
        self.disconnect()
        self._set_status("Looking for an XVF3620…", "busy")
        lister, opener = self.lister, self.opener
        self.worker.submit(
            lambda _ctx: detect_device(lister, opener),
            on_done=self._detected,
            on_error=self._connect_failed,
            on_discard=lambda device: device.close() if device else None,
        )

    def _detected(self, device: Xvf3620Device | None) -> None:
        if device is None:
            message = ("No XVF3620 found. Check that it is connected by USB and running firmware with control "
                       "enabled, or use Connect to Port….")
            self.log(message, "warning")
            self._set_status("No XVF3620 found", "error")
            return
        self._connected(device)

    def connect_port(self, port: str | None = None) -> None:
        if port is None:
            try:
                ports = self.lister()
            except OSError as error:
                self.dialogs.error("Connect to Port", f"Cannot list serial ports: {error}")
                return
            if not ports:
                self.dialogs.error("Connect to Port", "No serial ports found. Check that the XVF3620 is connected by USB.")
                return
            preferred = str(self.settings.get("last_port", ""))
            ports.sort(key=lambda candidate: candidate.device != preferred)
            port = self.dialogs.choose_port(ports)
            if not port:
                return
        self.disconnect()
        self._set_status(f"Connecting to {port}…", "busy")
        opener = self.opener
        self.worker.submit(
            lambda _ctx: opener(port),
            on_done=self._connected,
            on_error=lambda error: self._connect_failed(error, port),
            on_discard=lambda device: device.close(),
        )

    def _connect_failed(self, error: Exception, port: str | None = None) -> None:
        where = f" on {port}" if port else ""
        self.log(f"No XVF3620 answered{where}: {error}", "error")
        self._set_status(f"Could not connect{where}", "error")
        if port:
            self.dialogs.error("Connect to Port", f"No XVF3620 answered on {port}.\n\n{error}")

    def _connected(self, device: Xvf3620Device) -> None:
        self._set_connected(device)
        self.settings.set("last_port", device.port)
        self.log(f"Connected: {self.device_var.get()}")
        expected = self.registers.source_version
        if device.info is not None and expected and device.info.library_text != expected:
            if self._matching_map():
                self.log(f"This GUI's register map was generated from lib_afenext {expected} and the device runs "
                         f"{device.info.library_text}. Patch releases share a register map, so writes are enabled.",
                         "warning")
            else:
                self.log(f"This GUI's register map describes lib_afenext {self._map_series()} but the device runs "
                         f"{device.info.library_text}. Register writes and startup edits are disabled.", "warning")
        self.read_all()

    def disconnect(self) -> None:
        device = self.device
        self.worker.cancel_all()
        # A completed detection may already be waiting in the result queue.
        # Release its port before enqueuing another open of the same port.
        self.worker.drain()
        if device is None:
            return
        self._set_connected(None)
        self._set_status("Disconnected", "idle")
        # Closed on the worker so that it waits for any transaction in flight.
        self.worker.close_device(device.close)

    def _connection_lost(self, error: Exception) -> None:
        if self.device is None:
            return
        port = self.device.port
        self.disconnect()
        self.log(f"Lost connection to {port}: {error}", "error")
        self._set_status(f"Lost connection to {port}", "error")
        self.dialogs.error("Connection Lost", f"The XVF3620 on {port} stopped responding:\n\n{error}\n\n"
                                              "Check the USB connection, then use Device > Detect.")

    # ------------------------------------------------------- register display

    def _value_text(self, reg_id: int) -> str:
        value = self.values.get(reg_id)
        return "" if value is None else str(value)

    @staticmethod
    def _range_text(register: Register) -> str:
        if register.has_numeric_range:
            return register.range_text
        return register.unit

    def _sort_by(self, column: str) -> None:
        self._sort_descending = self._sort_column == column and not self._sort_descending
        self._sort_column = column
        self._update_sort_headings()
        self._sort_register_rows()

    def _update_sort_headings(self) -> None:
        arrow = "▼" if self._sort_descending else "▲"
        for column, heading in self._register_headings.items():
            text = f"{heading} {arrow}" if column == self._sort_column else heading
            self.tree.heading(column, text=text)

    def _sort_register_rows(self) -> None:
        sort_value = {
            "name": lambda register: register.name.casefold(),
            "id": lambda register: register.reg_id,
            "module": lambda register: register.module.casefold(),
            "access": lambda register: register.access.casefold(),
            "value": lambda register: self.values.get(register.reg_id),
            "range": lambda register: (register.low, register.high) if register.has_numeric_range else None,
        }[self._sort_column]

        sortable = []
        missing = []
        current_order = self.tree.get_children()
        for row in current_order:
            value = sort_value(self.registers.by_id[int(row, 16)])
            if value is None:
                missing.append(row)
            else:
                sortable.append((row, value))
        sortable.sort(key=lambda item: item[1], reverse=self._sort_descending)
        new_order = tuple(row for row, _ in sortable) + tuple(missing)
        if new_order != current_order:
            self.tree.set_children("", *new_order)

    def _populate_tree(self) -> None:
        query = self.filter_var.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        for register in self.registers:
            haystack = f"{register.name} {register.key} {register.module} {register.description}".lower()
            if query and query not in haystack:
                continue
            self.tree.insert("", tk.END, iid=register.key, values=(
                register.name, register.key, register.module, register.access,
                self._value_text(register.reg_id), self._range_text(register),
            ))
        self._sort_register_rows()
        if self.current is not None and self.tree.exists(self.current.key):
            self.tree.selection_set(self.current.key)
            self.tree.see(self.current.key)

    def _show_value(self, reg_id: int) -> None:
        register = self.registers.by_id.get(reg_id)
        if register is None:
            return
        text = self._value_text(reg_id)
        if self.tree.exists(register.key):
            self.tree.set(register.key, "value", text)
        if self.watch_tree.exists(register.key):
            self.watch_tree.set(register.key, "value", text)
        if register is self.current:
            self.current_var.set(text or "-")

    def _refresh_values(self) -> None:
        for register in self.registers:
            self._show_value(register.reg_id)
        if self._sort_column == "value":
            self._sort_register_rows()
        if self.current is None:
            self.current_var.set("-")

    def _store(self, values: dict[int, int]) -> None:
        self.values.update(values)
        for reg_id in values:
            self._show_value(reg_id)
        if self._sort_column == "value":
            self._sort_register_rows()

    def _on_select(self, _event: tk.Event | None = None) -> None:
        selection = self.tree.selection()
        self.current = self.registers.by_id.get(int(selection[0], 16)) if selection else None
        register = self.current
        if register is None:
            for variable in self.detail_vars.values():
                variable.set("—")
            self.detail_vars["Name"].set("Select a register")
            self._set_description(NO_SELECTION)
            self.current_var.set("-")
            self.write_var.set("")
        else:
            self.detail_vars["Name"].set(register.name)
            self.detail_vars["ID"].set(register.key)
            self.detail_vars["Access"].set(register.access)
            self.detail_vars["Range"].set(self._range_text(register) or "-")
            self.detail_vars["Default"].set("-" if register.default is None else str(register.default))
            text = register.description or "No description available."
            if register.notes:
                text += f"\n\nNote: {register.notes}"
            self._set_description(text)
            self.current_var.set(self._value_text(register.reg_id) or "-")
            self.write_spin.configure(from_=register.low, to=register.high)
            known = self.values.get(register.reg_id)
            self.write_var.set("" if known is None else str(known))
        self._update_write_controls()

    def _set_description(self, text: str) -> None:
        self.description.configure(state="normal")
        self.description.delete("1.0", tk.END)
        self.description.insert("1.0", text)
        self.description.configure(state="disabled")

    def _update_write_controls(self) -> None:
        register = self.current
        usable = self._matching_map() and register is not None and register.writable
        for widget in (self.write_spin, self.write_button):
            widget.state(["!disabled"] if usable else ["disabled"])
        self.default_button.state(["!disabled"] if usable and register.default is not None else ["disabled"])
        if register is None:
            self.write_note.set("")
        elif not register.writable:
            self.write_note.set("This register is read-only.")
        elif self.device is not None and not self._matching_map():
            self.write_note.set(f"Writes need lib_afenext {self._map_series()} firmware.")
        else:
            self.write_note.set(f"Valid values: {register.range_text}")

    def _use_default(self) -> None:
        if self.current is not None and self.current.default is not None:
            self.write_var.set(str(self.current.default))

    # ------------------------------------------------------------ reading

    @staticmethod
    def _read_registers(device: Xvf3620Device, registers: list[Register], ctx: JobContext
                        ) -> tuple[dict[int, int], list[str]]:
        """Worker side: read ``registers``, collecting failures other than a lost connection."""
        values: dict[int, int] = {}
        errors: list[str] = []
        for index, register in enumerate(registers, start=1):
            if ctx.cancelled:
                break
            try:
                values[register.reg_id] = device.read(register)
            except ConnectionLost:
                raise
            except ProtocolError as error:
                errors.append(f"{register.name}: {error}")
            ctx.progress(index, len(registers))
        return values, errors

    def read_all(self) -> None:
        device = self._require_device("Read All")
        if device is None:
            return
        registers = list(self.registers)
        self._start_progress(len(registers), "Reading all registers")
        self._submit(lambda ctx: self._read_registers(device, registers, ctx), self._read_all_done, progress=True)

    def _read_all_done(self, result: tuple[dict[int, int], list[str]]) -> None:
        values, errors = result
        self._store(values)
        for error in errors:
            self.log(error, "error")
        if errors:
            self._set_status(f"Read {len(values)} registers; {len(errors)} failed (see console)", "error")
        else:
            self._set_status(f"Read {len(values)} registers", "ok")

    def read_selected(self, background: bool = False) -> None:
        device, register = self.device, self.current
        if device is None or register is None:
            return
        if not background:
            self._set_status(f"Reading {register.name}…", "busy")
        self.worker.submit(
            lambda _ctx: device.read(register),
            on_done=lambda value: self._selected_read(register, value, background),
            on_error=self._poll_failed if background else self._job_failed,
            priority=POLL if background else USER,
            key="poll-selected" if background else None,
        )

    def _selected_read(self, register: Register, value: int, background: bool) -> None:
        self._store({register.reg_id: value})
        self._last_poll_error = None
        if not background:
            self.log(f"{register.name} = {value}")
        self._set_status(f"{register.name} = {value}", "ok")

    def _poll_failed(self, error: Exception) -> None:
        if isinstance(error, ConnectionLost):
            self._connection_lost(error)
            return
        message = f"Refresh failed: {error}"
        if message != self._last_poll_error:  # don't add a line every interval
            self.log(message, "error")
            self._last_poll_error = message
        self._set_status(message, "error")

    def _interval(self, variable: tk.StringVar) -> int:
        try:
            return min(2_147_483_647, max(MIN_POLL_MS, int(variable.get())))
        except ValueError:
            variable.set(DEFAULT_POLL_MS)
            return int(DEFAULT_POLL_MS)

    def _schedule(self, which: str) -> None:
        """(Re)start the auto-refresh timer ``which`` if its checkbox is ticked."""
        timer = self._timers.pop(which, None)
        if timer is not None:
            self.root.after_cancel(timer)
        enabled, interval = (self.auto_var, self.auto_ms) if which == "selected" else (self.watch_auto, self.watch_ms)
        if enabled.get():
            self._timers[which] = self.root.after(self._interval(interval), lambda: self._poll(which))

    def _poll(self, which: str) -> None:
        self._timers.pop(which, None)
        if which == "selected":
            self.read_selected(background=True)
        else:
            self.read_watches(background=True)
        self._schedule(which)

    # ---------------------------------------------------------- watch list

    def add_watch(self) -> None:
        register = self.current
        if register is None or register in self.watches:
            return
        self.watches.append(register)
        self.watch_tree.insert("", tk.END, iid=register.key, values=(register.name, self._value_text(register.reg_id)))
        self._set_status(f"Added {register.name} to Watch List", "idle")

    def remove_watch(self) -> None:
        for key in self.watch_tree.selection():
            self.watch_tree.delete(key)
        self.watches = [register for register in self.watches if self.watch_tree.exists(register.key)]

    def read_watches(self, background: bool = False) -> None:
        device, registers = self.device, list(self.watches)
        if device is None or not registers:
            return
        self.worker.submit(
            lambda ctx: self._read_registers(device, registers, ctx),
            on_done=lambda result: self._watches_read(result, background),
            on_error=self._poll_failed if background else self._job_failed,
            priority=POLL if background else USER,
            key="poll-watch" if background else None,
        )

    def _watches_read(self, result: tuple[dict[int, int], list[str]], background: bool) -> None:
        values, errors = result
        self._store(values)
        if errors:
            self._poll_failed(ProtocolError("; ".join(errors)))
        else:
            self._last_poll_error = None
            if not background:
                self._set_status(f"Read {len(values)} watched registers", "ok")

    # ------------------------------------------------------------- writing

    def write_selected(self) -> None:
        device, register = self.device, self.current
        if device is None or register is None:
            return
        if not self._require_matching_map("Write"):
            return
        try:
            value = parse_value(self.write_var.get())
            register.check(value)
        except ValueError as error:
            self.dialogs.error("Write", str(error))
            return
        self._set_status(f"Writing {register.name} = {value}…", "busy")
        self.worker.submit(lambda _ctx: device.write(register, value), on_done=self._written)

    def _written(self, result: WriteResult) -> None:
        name = result.register.name
        self._store({result.register.reg_id: result.readback})
        if result.applied:
            self.log(f"{name} = {result.readback} (confirmed by read-back)")
            self._set_status(f"{name} = {result.readback}", "ok")
            return
        message = (f"{name} was written as {result.requested}, but the device reads back {result.readback}. "
                   "The firmware did not apply the value.")
        self.log(message, "error")
        self._set_status(f"{name} not applied", "error")
        self.dialogs.warning("Write Not Applied", message)

    # ------------------------------------------------------- console/script

    @staticmethod
    def _execute(device: Xvf3620Device, command: Command) -> int:
        """Worker side: run a command and return the register's value afterwards."""
        if command.value is not None and command.register is not None:
            return device.write(command.register, command.value).readback
        return device.link.get(command.reg_id)

    def _report_command(self, command: Command, value: int) -> bool:
        """Log a command's outcome. Returns False if a write did not apply."""
        if command.register is not None:
            self._store({command.reg_id: value})
        if command.is_set and value != command.value:
            self.log(f"{command.label}: wrote {command.value} but reads back {value}; not applied", "error")
            return False
        self.log(f"{command.label} = {value}")
        return True

    def send_command(self) -> None:
        device = self.device
        text = self.command_var.get().strip()
        if device is None or not text:
            return
        self.log(f"> {text}", "command")
        try:
            command = parse_command(text, self.registers)
        except ValueError as error:
            self.log(str(error), "error")
            return
        if command.is_set and not self._require_matching_map("Send Command"):
            return
        self.command_var.set("")
        self.worker.submit(lambda _ctx: self._execute(device, command),
                           on_done=lambda value: self._report_command(command, value))

    def run_script(self) -> None:
        device = self._require_device("Run Script")
        if device is None:
            return
        path = self.dialogs.open_file(title="Run Script", initialdir=self.settings.directory("script_dir"),
                                      filetypes=[("Text files", "*.txt"), ("All files", "*")])
        if not path:
            return
        path = Path(path)
        self.settings.set("script_dir", str(path.parent))
        try:
            commands = parse_script(path.read_text(encoding="utf-8-sig"), self.registers)
        except (OSError, UnicodeDecodeError) as error:
            self.dialogs.error("Run Script", f"Cannot read {path.name}: {error}")
            return
        except ValueError as error:
            self.dialogs.error("Run Script", f"{path.name} was not run because it contains an error.\n\n{error}")
            return
        if not commands:
            self.dialogs.info("Run Script", f"{path.name} contains no commands.")
            return
        writes = sum(command.is_set for command in commands)
        if writes and not self._require_matching_map("Run Script"):
            return
        if writes and not self.dialogs.confirm(
                "Run Script", f"Run {len(commands)} commands from {path.name}, including {writes} register writes?"):
            return

        def job(ctx: JobContext) -> list[tuple[Command, int | None, Exception | None]]:
            results: list[tuple[Command, int | None, Exception | None]] = []
            for index, command in enumerate(commands, start=1):
                if ctx.cancelled:
                    break
                try:
                    value = self._execute(device, command)
                    results.append((command, value, None))
                except ConnectionLost:
                    raise
                except (ProtocolError, ValueError) as error:
                    results.append((command, None, error))
                    break  # later commands may depend on this one
                ctx.progress(index, len(commands))
                if command.is_set and command.value != value:
                    break
            return results

        self.log(f"Running {path.name}", "command")
        self._start_progress(len(commands), f"Running {path.name}")
        self._submit(job, lambda results: self._script_done(path.name, len(commands), results), progress=True)

    def _script_done(self, name: str, total: int, results: list) -> None:
        failed = 0
        for command, value, error in results:
            if error is not None:
                self.log(f"{command.label}: {error}", "error")
                failed += 1
            elif not self._report_command(command, value):
                failed += 1
        stopped = len(results) < total
        if failed or stopped:
            detail = f"; stopped after {len(results)} of {total} commands" if stopped else ""
            self._set_status(f"{name}: {failed} command(s) failed{detail}", "error")
        else:
            self._set_status(f"{name}: {total} commands run", "ok")

    # ------------------------------------------------------- settings files

    def save_settings_file(self) -> None:
        device = self._require_device("Save Settings File")
        if device is None:
            return
        path = self.dialogs.save_file(title="Save Settings File", initialdir=self.settings.directory("settings_dir"),
                                      initialfile="xvf3620_settings.json", defaultextension=".json",
                                      filetypes=[("JSON files", "*.json")])
        if not path:
            return
        if Path(path).resolve() == self.settings.path.resolve():
            self.dialogs.error("Save Settings File", "Choose a different file. This one holds the GUI's preferences.")
            return
        writable = [register for register in self.registers if register.writable]
        self._start_progress(len(writable), "Reading settings")
        self._submit(lambda ctx: self._read_registers(device, writable, ctx),
                     lambda result: self._save_settings_done(Path(path), device, result), progress=True)

    def _save_settings_done(self, path: Path, device: Xvf3620Device, result: tuple[dict[int, int], list[str]]) -> None:
        values, errors = result
        self._store(values)
        if errors:
            self.dialogs.error("Save Settings File", "Nothing was saved because some registers could not be read:\n\n"
                               + "\n".join(errors[:15]))
            self._set_status("Settings file not saved", "error")
            return
        firmware = f"lib_afenext {device.info.library_text}" if device.info else ""
        try:
            save_snapshot(path, self.registers, values, firmware)
        except SnapshotError as error:
            self.dialogs.error("Save Settings File", str(error))
            return
        self.settings.set("settings_dir", str(path.parent))
        self.log(f"Saved {len(values)} register settings to {path}")
        self._set_status(f"Saved {path.name}", "ok")

    def apply_settings_file(self) -> None:
        device = self._require_device("Apply Settings File")
        if device is None or not self._require_matching_map("Apply Settings File"):
            return
        path = self.dialogs.open_file(title="Apply Settings File", initialdir=self.settings.directory("settings_dir"),
                                      filetypes=[("JSON files", "*.json"), ("All files", "*")])
        if not path:
            return
        path = Path(path)
        self.settings.set("settings_dir", str(path.parent))
        try:
            loaded = load_snapshot(path, self.registers)
        except SnapshotError as error:
            self.dialogs.error("Apply Settings File", str(error))
            return
        if not loaded.values:
            self.dialogs.error("Apply Settings File", f"{path.name} contains no values that can be written.")
            return
        message = f"Write {len(loaded.values)} register values from {path.name} to the device?"
        if loaded.read_only:
            message += f"\n\n{loaded.read_only} read-only registers in the file will be ignored."
        if loaded.problems:
            message += "\n\nThese entries are invalid and will be skipped:\n" + "\n".join(loaded.problems[:12])
            if len(loaded.problems) > 12:
                message += f"\n…and {len(loaded.problems) - 12} more"
        if not self.dialogs.confirm("Apply Settings File", message):
            return
        items = [(self.registers.by_id[reg_id], value) for reg_id, value in sorted(loaded.values.items())]

        def job(ctx: JobContext) -> list[tuple[Register, int, WriteResult | None, Exception | None]]:
            results = []
            for index, (register, value) in enumerate(items, start=1):
                if ctx.cancelled:
                    break
                try:
                    results.append((register, value, device.write(register, value), None))
                except ConnectionLost:
                    raise
                except (ProtocolError, ValueError) as error:
                    results.append((register, value, None, error))
                ctx.progress(index, len(items))
            return results

        self._start_progress(len(items), f"Applying {path.name}")
        self._submit(job, lambda results: self._apply_done(path.name, results), progress=True)

    def _apply_done(self, name: str, results: list) -> None:
        problems = []
        for register, value, result, error in results:
            if error is not None:
                problems.append(f"{register.name}: {error}")
                continue
            self._store({register.reg_id: result.readback})
            if not result.applied:
                problems.append(f"{register.name}: wrote {value}, reads back {result.readback}")
        applied = len(results) - len(problems)
        for problem in problems:
            self.log(problem, "error")
        self.log(f"Applied {applied} of {len(results)} settings from {name}")
        if problems:
            self._set_status(f"{name}: {len(problems)} settings not applied", "error")
            self.dialogs.warning("Apply Settings File", f"Applied {applied} of {len(results)} settings. "
                                 "These were not applied:\n\n" + "\n".join(problems[:15]))
        else:
            self._set_status(f"Applied {applied} settings from {name}", "ok")

    # ---------------------------------------------------------- startup file

    def update_startup_file(self) -> None:
        device = self._require_device("Update Startup File")
        if device is None or not self._require_matching_map("Update Startup File"):
            return
        remembered = Path(str(self.settings.get("startup_file", "")))
        options = {"initialdir": self.settings.directory("startup_dir"), "initialfile": "startup_control.xc"}
        if remembered.is_file():
            options = {"initialdir": str(remembered.parent), "initialfile": remembered.name}
        path = self.dialogs.open_file(title="Choose startup_control.xc", **options,
                                      filetypes=[("XC source", "*.xc"), ("All files", "*")])
        if not path:
            return
        try:
            startup = read_startup_file(path)
        except StartupFileError as error:
            self.dialogs.error("Update Startup File", str(error))
            return
        self.settings.set("startup_file", str(startup.path))
        self.settings.set("startup_dir", str(startup.path.parent))
        writable = [register for register in self.registers if register.writable]
        self._start_progress(len(writable), "Reading current values")
        self._submit(lambda ctx: self._read_registers(device, writable, ctx),
                     lambda result: self._startup_values_read(startup, result), progress=True)

    def _startup_values_read(self, startup: StartupFile, result: tuple[dict[int, int], list[str]]) -> None:
        values, errors = result
        self._store(values)
        title = "Update Startup File"
        name = startup.path.name
        if errors:
            self.dialogs.error(title, f"{name} was not changed because some registers could not be read:\n\n"
                               + "\n".join(errors[:15]))
            self._set_status(f"{name} not changed", "error")
            return
        plan = plan_startup_changes(startup, self.registers, values)
        for reason in plan.skipped:
            self.log(f"{name}: {reason}", "warning")
        if not plan.changes:
            self.dialogs.info(title, f"{name} already starts the device with its current values."
                              + ("\n\nSome lines were left unchanged; see the console." if plan.skipped else ""))
            self._set_status(f"{name} already up to date", "ok")
            return
        chosen = self.dialogs.choose_changes(name, plan.changes)
        if not chosen:
            self._set_status(f"{name} not changed", "idle")
            return
        try:
            backup = write_startup_file(startup, apply_startup_changes(startup, self.registers, chosen))
        except (OSError, StartupFileError) as error:
            self.dialogs.error(title, str(error))
            self._set_status(f"{name} not changed", "error")
            return
        for change in chosen:
            self.log(f"{name}: {change.register.name} {change.before_text} -> {change.after_text}")
        self._set_status(f"Updated {len(chosen)} startup values in {name}", "ok")
        self.dialogs.info(title, f"Updated {len(chosen)} startup values in {name}.\n\nThe previous version was saved "
                          f"as {backup.name}. Rebuild and reflash the firmware for the new values to take effect.")

    # ----------------------------------------------------------------- misc

    def export_csv(self) -> None:
        if not self.values:
            self.dialogs.info("Export Values", "No values have been read yet.")
            return
        path = self.dialogs.save_file(title="Export Values as CSV", initialdir=self.settings.directory("export_dir"),
                                      initialfile="xvf3620_registers.csv", defaultextension=".csv",
                                      filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(("Register ID", "Command name", "Module", "Access", "Value", "Unit"))
                for register in self.registers:
                    writer.writerow((register.key, register.name, register.module, register.access,
                                     self._value_text(register.reg_id), register.unit))
        except OSError as error:
            self.dialogs.error("Export Values", f"Cannot write {path}: {error}")
            return
        self.settings.set("export_dir", str(Path(path).parent))
        self._set_status(f"Exported values to {Path(path).name}", "ok")

    def about(self) -> None:
        lines = [f"XVF3620 Control GUI {__version__}", "",
                 f"Register map: lib_afenext {self.registers.source_version or 'unknown'} ({len(self.registers)} registers)"]
        if self.device is not None and self.device.info is not None:
            lines.append(f"Device: lib_afenext {self.device.info.library_text}, DSP {self.device.info.dsp_text}")
        lines += ["", "Copyright XMOS Ltd. Licensed under the XMOS Public Licence: Version 1."]
        self.dialogs.info("About", "\n".join(lines))

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        for timer in self._timers.values():
            self.root.after_cancel(timer)
        if self.device is not None:
            self.worker.close_device(self.device.close)
        self.worker.stop(timeout=3.0)
        self.root.destroy()
