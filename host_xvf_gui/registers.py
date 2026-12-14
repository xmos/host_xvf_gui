# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""The XVF3620 control register map.

Every XVF3620 control register holds one unsigned 8-bit value. The map shipped
in ``data/xvf3620_registers.csv`` is generated from lib_afenext by
``tools/update_register_map.py``.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Iterator

VALUE_MIN = 0
VALUE_MAX = 255

_NUMBER_RE = re.compile(r"^(0[xX][0-9a-fA-F]+|[0-9]+)$")


class RegisterMapError(Exception):
    """The register map file is missing or malformed."""


def parse_value(text: str) -> int:
    """Convert user text to an integer, accepting decimal or ``0x`` hex.

    Raises ValueError with a message suitable for showing to the user.
    """
    stripped = str(text).strip()
    if not _NUMBER_RE.match(stripped):
        raise ValueError(f"'{stripped}' is not a whole number (use decimal such as 30 or hex such as 0x1E)")
    return int(stripped, 16 if stripped.lower().startswith("0x") else 10)


@dataclass(frozen=True)
class Register:
    """One control register."""

    reg_id: int
    name: str
    module: str = ""
    writable: bool = False
    unit: str = ""
    minimum: int | None = None
    maximum: int | None = None
    default: int | None = None
    description: str = ""
    notes: str = ""

    @property
    def key(self) -> str:
        """The register ID as shown to users and used as a stable identifier."""
        return f"0x{self.reg_id:02X}"

    @property
    def access(self) -> str:
        return "Read/Write" if self.writable else "Read"

    @property
    def low(self) -> int:
        return VALUE_MIN if self.minimum is None else self.minimum

    @property
    def high(self) -> int:
        return VALUE_MAX if self.maximum is None else self.maximum

    @property
    def has_numeric_range(self) -> bool:
        return self.writable or self.minimum is not None or self.maximum is not None

    @property
    def range_text(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        return f"{self.low} to {self.high}{unit}"

    def check(self, value: int) -> None:
        """Raise ValueError if ``value`` cannot be written to this register."""
        if not self.writable:
            raise ValueError(f"{self.name} is read-only")
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{self.name} requires a whole number")
        if not self.low <= value <= self.high:
            raise ValueError(f"{value} is outside the valid range for {self.name} ({self.range_text})")


class RegisterMap:
    """An ordered collection of registers with lookup by ID or name."""

    def __init__(self, registers: list[Register], metadata: dict[str, str] | None = None):
        self.registers = tuple(sorted(registers, key=lambda register: register.reg_id))
        self.metadata = dict(metadata or {})
        self.by_id = {register.reg_id: register for register in self.registers}
        self.by_name = {register.name.upper(): register for register in self.registers}
        if len(self.by_id) != len(self.registers):
            raise RegisterMapError("Register map contains a duplicated register ID")
        if len(self.by_name) != len(self.registers):
            raise RegisterMapError("Register map contains a duplicated register name")

    def __iter__(self) -> Iterator[Register]:
        return iter(self.registers)

    def __len__(self) -> int:
        return len(self.registers)

    @property
    def source_version(self) -> str:
        """The lib_afenext version the map was generated from, if recorded."""
        return self.metadata.get("lib_afenext version", "")

    def lookup(self, token: str) -> Register | None:
        """Find a register by name (case-insensitive) or by numeric ID."""
        token = str(token).strip()
        found = self.by_name.get(token.upper())
        if found is not None:
            return found
        try:
            return self.by_id.get(parse_value(token))
        except ValueError:
            return None


def _optional_int(cell: str, what: str) -> int | None:
    cell = cell.strip()
    if not cell:
        return None
    try:
        value = parse_value(cell)
    except ValueError as error:
        raise ValueError(f"{what}: {error}") from None
    if not VALUE_MIN <= value <= VALUE_MAX:
        raise ValueError(f"{what} {value} is not an 8-bit value")
    return value


def _register_from_row(row: dict[str, str]) -> Register:
    def cell(column: str) -> str:
        return (row.get(column) or "").strip()

    reg_id = _optional_int(cell("Register ID"), "Register ID")
    name = cell("Command name")
    if reg_id is None or not name:
        raise ValueError("Register ID and Command name are required")
    access = cell("Access").lower()
    if access not in ("read", "read/write"):
        raise ValueError(f"Access must be 'Read' or 'Read/Write', not '{cell('Access')}'")
    register = Register(
        reg_id=reg_id,
        name=name,
        module=cell("Module"),
        writable=access == "read/write",
        unit=cell("Unit"),
        minimum=_optional_int(cell("Min"), "Min"),
        maximum=_optional_int(cell("Max"), "Max"),
        default=_optional_int(cell("Default"), "Default"),
        description=cell("Description"),
        notes=cell("Notes"),
    )
    if register.low > register.high:
        raise ValueError("Min is greater than Max")
    if register.writable and register.default is not None and not register.low <= register.default <= register.high:
        raise ValueError("Default is outside Min..Max")
    return register


def parse_register_map(text: str, origin: str = "register map") -> RegisterMap:
    """Parse register map CSV text. Lines starting with ``#`` carry metadata."""
    metadata: dict[str, str] = {}
    data_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("#"):
            key, separator, value = line[1:].partition(":")
            if separator:
                metadata[key.strip()] = value.strip()
        else:
            data_lines.append(line)
    registers = []
    reader = csv.DictReader(data_lines)
    for row in reader:
        if None in row:
            raise RegisterMapError(f"{origin}, line {reader.line_num} of the table: too many columns")
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            registers.append(_register_from_row(row))
        except ValueError as error:
            raise RegisterMapError(f"{origin}, line {reader.line_num} of the table: {error}") from None
    if not registers:
        raise RegisterMapError(f"{origin} contains no registers")
    try:
        return RegisterMap(registers, metadata)
    except RegisterMapError as error:
        raise RegisterMapError(f"{origin}: {error}") from None


def load_register_map(path: str | Path | None = None) -> RegisterMap:
    """Load a register map from ``path``, or the one shipped with this package."""
    try:
        if path is None:
            source = resources.files(__package__).joinpath("data", "xvf3620_registers.csv")
            return parse_register_map(source.read_text(encoding="utf-8"), "built-in register map")
        return parse_register_map(Path(path).read_text(encoding="utf-8-sig"), str(path))
    except (OSError, UnicodeError) as error:
        raise RegisterMapError(f"Cannot read register map: {error}") from None
