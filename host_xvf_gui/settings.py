# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Per-user GUI preferences. Nothing here touches the disk at import time."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_DIR = "host_xvf_gui"


def default_settings_path() -> Path:
    """The conventional per-user configuration file for this platform."""
    home = Path.home()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming") / "XMOS"
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support" / "XMOS"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "xmos"
    return base / APP_DIR / "settings.json"


class Settings:
    """A small persistent key/value store. Failing to save is never fatal."""

    def __init__(self, path: Path | None = None):
        self.path = path or default_settings_path()
        self.values: dict[str, object] = {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.values = loaded
        except (OSError, ValueError):
            pass

    def get(self, key: str, default: object = None) -> object:
        return self.values.get(key, default)

    def set(self, key: str, value: object) -> None:
        self.values[key] = value
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.values, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    def directory(self, key: str) -> str:
        """A remembered directory, falling back to the current one."""
        remembered = Path(str(self.values.get(key, "")))
        return str(remembered) if self.values.get(key) and remembered.is_dir() else str(Path.cwd())
