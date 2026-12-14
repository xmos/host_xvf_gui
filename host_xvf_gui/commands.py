# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Text commands for the console box and for script files.

The syntax follows the device's own: ``g <reg>`` and ``s <reg> <value>``
(``get``/``set`` also work), except that a register may also be given by name.
Commands are checked here so that nothing malformed is sent to the device.
"""

from __future__ import annotations

from dataclasses import dataclass

from .registers import VALUE_MAX, VALUE_MIN, Register, RegisterMap, parse_value

COMMENT_PREFIXES = ("#", ";", "//")


@dataclass(frozen=True)
class Command:
    """A validated get or set."""

    reg_id: int
    value: int | None = None  # None for a get
    register: Register | None = None  # None if the ID is not in the register map

    @property
    def is_set(self) -> bool:
        return self.value is not None

    @property
    def label(self) -> str:
        return self.register.name if self.register else f"0x{self.reg_id:02X}"


def parse_command(text: str, registers: RegisterMap) -> Command:
    """Parse one command line. Raises ValueError with a user-facing message."""
    parts = text.split()
    if not parts:
        raise ValueError("Empty command")
    verb = parts[0].lower()
    if verb not in ("g", "get", "s", "set"):
        raise ValueError(f"Unknown command '{parts[0]}': use 'g <register>' or 's <register> <value>'")
    is_set = verb in ("s", "set")
    if len(parts) != (3 if is_set else 2):
        raise ValueError("Usage: 's <register> <value>'" if is_set else "Usage: 'g <register>'")

    register = registers.lookup(parts[1])
    if register is not None:
        reg_id = register.reg_id
    else:
        try:
            reg_id = parse_value(parts[1])
        except ValueError:
            raise ValueError(f"'{parts[1]}' is neither a register name nor a register ID") from None
        if not VALUE_MIN <= reg_id <= VALUE_MAX:
            raise ValueError(f"Register ID {parts[1]} is outside 0x00 to 0xFF")
    if not is_set:
        return Command(reg_id, None, register)

    if register is None:
        raise ValueError(f"Register 0x{reg_id:02X} is not in the register map; writes are disabled")
    value = parse_value(parts[2])
    register.check(value)
    return Command(reg_id, value, register)


def parse_script(text: str, registers: RegisterMap) -> list[Command]:
    """Parse a script: one command per line; blank lines and comments ignored.

    The whole script is validated before anything runs, so a typo on line 40
    cannot leave the device half configured.
    """
    commands = []
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith(COMMENT_PREFIXES):
            continue
        try:
            commands.append(parse_command(line, registers))
        except ValueError as error:
            raise ValueError(f"Line {number}: {error}") from None
    return commands
