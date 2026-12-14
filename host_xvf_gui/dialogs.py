# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Every modal interaction the application needs, behind one object.

The application only talks to :class:`Dialogs`, so tests can substitute a
scripted stand-in and never block on a real window.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .device import PortInfo
from .startup_file import StartupChange


class ToolTip:
    """A short hint shown while the pointer rests on a widget."""

    def __init__(self, widget: tk.Widget, text: str):
        self.widget = widget
        self.text = text
        self.window: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _show(self, _event: tk.Event | None = None) -> None:
        if self.window is not None or not self.text:
            return
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.window.wm_geometry(f"+{x}+{y}")
        tk.Label(self.window, text=self.text, justify="left", relief="solid", borderwidth=1,
                 background="#ffffe0", foreground="#000000", padx=6, pady=4).pack()

    def _hide(self, _event: tk.Event | None = None) -> None:
        if self.window is not None:
            self.window.destroy()
            self.window = None


class _Modal(tk.Toplevel):
    """A dialog that blocks its parent until closed and yields ``self.result``."""

    def __init__(self, parent: tk.Misc, title: str):
        super().__init__(parent)
        self.title(title)
        self.result = None
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _event: self.destroy())

    def run(self):
        self.grab_set()
        self.wait_window()
        return self.result

    def finish(self, result) -> None:
        self.result = result
        self.destroy()


class PortChooser(_Modal):
    """Pick a serial port. XVF3620 candidates are listed first and marked."""

    def __init__(self, parent: tk.Misc, ports: list[PortInfo]):
        super().__init__(parent, "Connect to XVF3620")
        self.ports = ports
        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Serial port of the XVF3620 control interface:").pack(anchor="w")
        self.listbox = tk.Listbox(frame, width=70, height=min(10, max(4, len(ports))), exportselection=False)
        for port in ports:
            self.listbox.insert(tk.END, port.label)
        self.listbox.pack(fill=tk.BOTH, expand=True, pady=8)
        self.listbox.selection_set(0)
        self.listbox.bind("<Double-Button-1>", lambda _event: self._accept())
        self.bind("<Return>", lambda _event: self._accept())
        buttons = ttk.Frame(frame)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Connect", command=self._accept).pack(side=tk.RIGHT, padx=6)

    def _accept(self) -> None:
        selection = self.listbox.curselection()
        if selection:
            self.finish(self.ports[selection[0]].device)


class ChangePreview(_Modal):
    """Show proposed startup-file edits and let the user untick any of them."""

    def __init__(self, parent: tk.Misc, file_name: str, changes: list[StartupChange]):
        super().__init__(parent, "Preview Startup File Changes")
        self.changes = changes
        self.enabled = set(range(len(changes)))
        self.geometry("820x420")
        ttk.Label(self, padding=(10, 10, 10, 0), text=(
            f"Proposed changes to {file_name}. Double-click a row (or press Space) to include or exclude it."
        )).pack(anchor="w")
        columns = (("use", "Apply?", 70), ("name", "Register", 300), ("before", "In file now", 130), ("after", "New value", 150))
        self.tree = ttk.Treeview(self, columns=[column for column, _, _ in columns], show="headings", selectmode="browse")
        for column, heading, width in columns:
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, stretch=column == "name")
        for index, change in enumerate(changes):
            self.tree.insert("", tk.END, iid=str(index),
                             values=("Yes", change.register.name, change.before_text, change.after_text))
        self.tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        self.tree.bind("<Double-Button-1>", self._toggle)
        self.tree.bind("<space>", self._toggle)
        buttons = ttk.Frame(self, padding=(10, 0, 10, 10))
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Apply Selected Changes", command=self._accept).pack(side=tk.RIGHT, padx=6)

    def _toggle(self, _event: tk.Event | None = None) -> None:
        for iid in self.tree.selection():
            index = int(iid)
            self.enabled.symmetric_difference_update({index})
            self.tree.set(iid, "use", "Yes" if index in self.enabled else "No")

    def _accept(self) -> None:
        self.finish([change for index, change in enumerate(self.changes) if index in self.enabled])


class Dialogs:
    """The real, interactive implementation."""

    def __init__(self, parent: tk.Misc):
        self.parent = parent

    def info(self, title: str, message: str) -> None:
        messagebox.showinfo(title, message, parent=self.parent)

    def warning(self, title: str, message: str) -> None:
        messagebox.showwarning(title, message, parent=self.parent)

    def error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message, parent=self.parent)

    def confirm(self, title: str, message: str) -> bool:
        return bool(messagebox.askyesno(title, message, parent=self.parent))

    def open_file(self, **options) -> str:
        return filedialog.askopenfilename(parent=self.parent, **options) or ""

    def save_file(self, **options) -> str:
        return filedialog.asksaveasfilename(parent=self.parent, **options) or ""

    def choose_port(self, ports: list[PortInfo]) -> str | None:
        return PortChooser(self.parent, ports).run()

    def choose_changes(self, file_name: str, changes: list[StartupChange]) -> list[StartupChange] | None:
        """Return the changes to apply, or None if the user cancelled."""
        return ChangePreview(self.parent, file_name, changes).run()
