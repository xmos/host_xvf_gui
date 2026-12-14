# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Saving and loading register values as JSON snapshots."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .registers import RegisterMap, parse_value

FORMAT = "XVF3620 register snapshot"
FORMAT_VERSION = 1
# Written by the tool this one replaces; still accepted when loading.
LEGACY_FORMAT = "Unified XVF register snapshot"


class SnapshotError(Exception):
    """The snapshot file cannot be read or is not a snapshot."""


@dataclass
class LoadedSnapshot:
    """Snapshot contents checked against the register map."""

    values: dict[int, int] = field(default_factory=dict)  # writable registers only
    read_only: int = 0  # entries ignored because the register cannot be written
    problems: list[str] = field(default_factory=list)  # entries that were rejected


def build_snapshot(registers: RegisterMap, values: dict[int, int], firmware: str = "") -> dict:
    """Describe ``values`` (register ID to value) as a JSON-ready dict."""
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "device": "XVF3620",
        "firmware": firmware,
        "saved_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "registers": {
            register.name: {"id": register.key, "access": register.access, "value": values[register.reg_id]}
            for register in registers
            if register.reg_id in values
        },
    }


def save_snapshot(path: str | Path, registers: RegisterMap, values: dict[int, int], firmware: str = "") -> None:
    try:
        Path(path).write_text(json.dumps(build_snapshot(registers, values, firmware), indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        raise SnapshotError(f"Cannot write {path}: {error}") from None


def parse_snapshot(data: object, registers: RegisterMap) -> LoadedSnapshot:
    """Validate decoded snapshot JSON against the register map."""
    if not isinstance(data, dict) or data.get("format") not in (FORMAT, LEGACY_FORMAT):
        raise SnapshotError("This file is not an XVF3620 register snapshot")
    if str(data.get("device", "XVF3620")).upper() != "XVF3620":
        raise SnapshotError(f"This snapshot is for a {data.get('device')}, not an XVF3620")
    version = data.get("format_version", 1)  # files from the previous tool have none
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SnapshotError(f"The snapshot has an invalid format_version: {version!r}")
    if version > FORMAT_VERSION:
        raise SnapshotError(f"This snapshot uses format version {version}, but this GUI reads up to version "
                            f"{FORMAT_VERSION}. Use a newer host_xvf_gui.")
    entries = data.get("registers")
    if not isinstance(entries, dict):
        raise SnapshotError("The snapshot has no register values")

    loaded = LoadedSnapshot()
    for name, entry in entries.items():
        raw = entry.get("value") if isinstance(entry, dict) else entry
        # Match by name only. Register IDs changed between lib_afenext releases,
        # so a stored ID is not a safe way to identify a register.
        register = registers.by_name.get(str(name).upper())
        if register is None:
            loaded.problems.append(f"{name}: not a known register")
            continue
        if not register.writable:
            loaded.read_only += 1
            continue
        try:
            value = raw if isinstance(raw, int) and not isinstance(raw, bool) else parse_value(str(raw))
            register.check(value)
        except ValueError as error:
            loaded.problems.append(f"{register.name}: {error}")
            continue
        loaded.values[register.reg_id] = value
    return loaded


def load_snapshot(path: str | Path, registers: RegisterMap) -> LoadedSnapshot:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise SnapshotError(f"Cannot read {path}: {error}") from None
    except ValueError:
        raise SnapshotError(f"{path} is not a JSON file") from None
    return parse_snapshot(data, registers)
