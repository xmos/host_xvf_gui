# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Editing the register writes in an XVF3620 ``startup_control.xc``.

The firmware calls ``startup_control()`` once at boot. Each line of the form ::

    handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30, hci, hci_aec);

inside that function sets a register's power-on value. This module changes,
adds and removes those lines, and leaves everything else in the file alone.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .csource import find_function, mask_comments_and_literals
from .registers import Register, RegisterMap, parse_value

FUNCTION_NAME = "startup_control"
BACKUP_SUFFIX = ".bak"
_BOM = b"\xef\xbb\xbf"

# One whole statement on a line. Matched against comment-free text, so
# commented-out examples are never treated as live writes.
_WRITE_RE = re.compile(
    r"^(?P<indent>[ \t]*)handle_reg_write[ \t]*\([ \t]*(?P<target>[^,()]+?)[ \t]*,"
    r"[ \t]*(?P<value>[^,]+?)[ \t]*,[ \t]*(?P<arg1>\w+)[ \t]*,[ \t]*(?P<arg2>\w+)[ \t]*\)[ \t]*;[ \t]*$"
)
_WRITE_TOKEN = re.compile(r"\bhandle_reg_write\b")
_HEX_ID_RE = re.compile(r"0[xX][0-9a-fA-F]+")


class StartupFileError(Exception):
    """The startup file cannot be read, understood or written."""


@dataclass(frozen=True)
class StartupWrite:
    """One ``handle_reg_write`` statement found in ``startup_control()``."""

    line: int  # index into StartupFile.lines
    target: str  # register macro name or numeric ID, as written
    value_text: str
    value_span: tuple[int, int]  # columns of value_text within the line

    @property
    def value(self) -> int | None:
        """The written value, or None if it is not a plain number."""
        try:
            if re.fullmatch(r"0[0-7]+", self.value_text):
                return int(self.value_text, 8)
            return parse_value(self.value_text)
        except ValueError:
            return None


@dataclass
class StartupFile:
    """A parsed startup file."""

    lines: list[str]  # with line endings
    writes: list[StartupWrite]
    closing_line: int  # line holding the function's closing brace
    indent: str = "    "
    newline: str = "\n"
    args: tuple[str, str] = ("hci", "hci_aec")
    bom: bool = False
    path: Path | None = None

    @property
    def text(self) -> str:
        return "".join(self.lines)

    @property
    def original_bytes(self) -> bytes:
        return (_BOM if self.bom else b"") + self.text.encode("utf-8")


@dataclass(frozen=True)
class StartupChange:
    """A proposed edit: ``after`` of None removes the register's write."""

    register: Register
    before: int | None
    after: int | None

    @property
    def before_text(self) -> str:
        return "(not set)" if self.before is None else str(self.before)

    @property
    def after_text(self) -> str:
        return "(remove: default)" if self.after is None else str(self.after)


@dataclass
class StartupPlan:
    changes: list[StartupChange] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # human-readable reasons


def _parameter_names(masked_params: str) -> tuple[str, str] | None:
    names = []
    for parameter in masked_params.split(","):
        words = re.findall(r"\w+", parameter)
        if not words:
            return None
        names.append(words[-1])
    return (names[0], names[1]) if len(names) == 2 else None


def parse_startup_file(text: str) -> StartupFile:
    """Find ``startup_control()`` and the register writes inside it."""
    masked = mask_comments_and_literals(text)
    found = find_function(masked, FUNCTION_NAME)
    if found is None:
        raise StartupFileError(
            f"This file does not define {FUNCTION_NAME}(). Choose the startup_control.xc of an XVF3620 application."
        )
    params_start, params_end, body_start, body_end = found
    lines = text.splitlines(keepends=True)
    masked_lines = masked.splitlines(keepends=True)
    first_line = masked.count("\n", 0, body_start)
    closing_line = masked.count("\n", 0, body_end)
    if closing_line == first_line or masked_lines[closing_line].strip() != "}":
        raise StartupFileError(
            f"The closing brace of {FUNCTION_NAME}() must be on a line of its own for this tool to edit the file."
        )
    if masked[body_start + 1:].split("\n", 1)[0].strip():
        raise StartupFileError(f"The opening brace of {FUNCTION_NAME}() must end its line.")

    writes = []
    indent = None
    args = _parameter_names(masked[params_start + 1:params_end])
    if args is None:
        raise StartupFileError(f"Expected two control interfaces in {FUNCTION_NAME}().")
    depth = 0
    conditionals = 0
    for index in range(first_line + 1, closing_line):
        line = masked_lines[index].rstrip("\r\n")
        if re.match(r"^\s*#\s*(if|ifdef|ifndef)\b", line):
            conditionals += 1
        elif re.match(r"^\s*#\s*endif\b", line):
            conditionals -= 1
        match = _WRITE_RE.fullmatch(line)
        if _WRITE_TOKEN.search(line) and (
            match is None or depth or conditionals or (match["arg1"], match["arg2"]) != args
        ):
            raise StartupFileError(
                f"Line {index + 1}: only standalone register writes using the startup control interfaces can be edited."
            )
        depth += line.count("{") - line.count("}")
        if match is None:
            continue
        # A preceding single-statement if/loop has no braces to count.
        previous = next((line.strip() for line in reversed(masked_lines[first_line:index]) if line.strip()), "")
        if not previous.endswith(("{", "}", ";")):
            raise StartupFileError(f"Line {index + 1}: this register write may be conditional.")
        writes.append(StartupWrite(index, match.group("target"), match.group("value"), match.span("value")))
        indent = match.group("indent")
    if indent is None:
        body_lines = [line for line in lines[first_line + 1:closing_line] if line.strip()]
        indent = re.match(r"[ \t]*", body_lines[0]).group(0) if body_lines else "    "

    return StartupFile(
        lines=lines,
        writes=writes,
        closing_line=closing_line,
        indent=indent or "    ",
        newline="\r\n" if text.count("\r\n") > text.count("\n") / 2 else "\n",
        args=args,
    )


def read_startup_file(path: str | Path) -> StartupFile:
    """Read and parse a startup file from disk."""
    path = Path(path).resolve()
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise StartupFileError(f"Cannot read {path}: {error}") from None
    bom = raw.startswith(_BOM)
    try:
        text = raw[len(_BOM):].decode("utf-8") if bom else raw.decode("utf-8")
    except UnicodeDecodeError:
        raise StartupFileError(f"{path} is not a UTF-8 text file") from None
    startup = parse_startup_file(text)
    startup.bom = bom
    startup.path = path
    return startup


def _register_for(target: str, registers: RegisterMap) -> Register | None:
    """The register a write targets: an ``AFENEXT_...`` name or a ``0x`` hex ID.

    Decimal IDs are not accepted: C reads a leading zero as octal, so a number
    such as ``065`` would be easy to misinterpret. Such lines are left alone.
    """
    if _HEX_ID_RE.fullmatch(target):
        return registers.by_id.get(int(target, 16))
    register = registers.by_name.get(target.upper())
    return register if register is not None and register.name == target else None


def _writes_by_register(startup: StartupFile, registers: RegisterMap) -> tuple[dict[int, list[StartupWrite]], list[str]]:
    grouped: dict[int, list[StartupWrite]] = {}
    unknown = []
    for write in startup.writes:
        register = _register_for(write.target, registers)
        if register is None:
            unknown.append(f"Line {write.line + 1}: '{write.target}' is not a register name or a 0x register ID "
                           "in the register map; left unchanged")
        else:
            grouped.setdefault(register.reg_id, []).append(write)
    return grouped, unknown


def plan_startup_changes(startup: StartupFile, registers: RegisterMap, values: dict[int, int]) -> StartupPlan:
    """Work out the edits that make the file's power-on values match ``values``.

    ``values`` maps register ID to the value to boot with. A register whose
    value equals its documented default needs no write, so an existing write
    for it is proposed for removal. Registers absent from ``values`` and
    read-only registers are never touched.
    """
    grouped, unknown = _writes_by_register(startup, registers)
    plan = StartupPlan(skipped=unknown)
    for register in registers:
        existing = grouped.get(register.reg_id, [])
        if not register.writable:
            if existing:
                plan.skipped.append(
                    f"Line {existing[-1].line + 1}: {register.name} cannot be written by the firmware; left unchanged"
                )
            continue
        if register.reg_id not in values:
            continue
        value = values[register.reg_id]
        try:
            register.check(value)
        except ValueError as error:
            plan.skipped.append(f"{register.name}: {error}; left unchanged")
            continue
        required = None if register.default is not None and value == register.default else value
        before = None
        if existing:
            before = existing[-1].value  # the last write to a register wins on the device
            if before is None:
                plan.skipped.append(
                    f"Line {existing[-1].line + 1}: {register.name} is set to '{existing[-1].value_text}', "
                    "which is not a plain number; left unchanged"
                )
                continue
        if before != required:
            plan.changes.append(StartupChange(register, before, required))
    return plan


def apply_startup_changes(startup: StartupFile, registers: RegisterMap, changes: list[StartupChange]) -> str:
    """Return the file text with ``changes`` applied."""
    grouped, _unknown = _writes_by_register(startup, registers)
    lines = list(startup.lines)
    removed: set[int] = set()
    additions: list[str] = []

    def statement(register: Register, value: int) -> str:
        return f"handle_reg_write({register.name}, {value}, {startup.args[0]}, {startup.args[1]});"

    for change in changes:
        existing = grouped.get(change.register.reg_id, [])
        if change.after is None:
            removed.update(write.line for write in existing)
        elif existing:
            # Rewrite only the value so the indentation, the way the register
            # is spelled and any trailing comment all survive.
            last = existing[-1]
            start, end = last.value_span
            lines[last.line] = lines[last.line][:start] + str(change.after) + lines[last.line][end:]
        else:
            additions.append(startup.indent + statement(change.register, change.after) + startup.newline)

    # New writes go after the last surviving write, else just before the closing brace.
    insert_at = max((write.line + 1 for write in startup.writes if write.line not in removed), default=startup.closing_line)
    result = []
    for index, line in enumerate(lines):
        if index == insert_at:
            result.extend(additions)
        if index not in removed:
            result.append(line)
    return "".join(result)


def write_startup_file(startup: StartupFile, new_text: str) -> Path:
    """Replace the file on disk with ``new_text``, keeping a backup.

    Returns the path of the backup, which holds the file as it was before.
    """
    if startup.path is None:
        raise StartupFileError("This startup file was not read from disk")
    try:
        parse_startup_file(new_text)
    except StartupFileError as error:
        raise StartupFileError(f"Refusing to write: the edited file would no longer be valid ({error})") from None
    path = startup.path
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    data = (_BOM if startup.bom else b"") + new_text.encode("utf-8")
    staged = []
    try:
        for contents in (startup.original_bytes, data):
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
                temporary = Path(stream.name)
                staged.append(temporary)
                stream.write(contents)
            shutil.copymode(path, temporary)
        if path.read_bytes() != startup.original_bytes:
            raise StartupFileError(f"{path.name} changed on disk. Open it again to make a new preview.")
        os.replace(staged[0], backup)
        os.replace(staged[1], path)
    except OSError as error:
        raise StartupFileError(f"Cannot write {path}: {error}") from None
    finally:
        for temporary in staged:
            temporary.unlink(missing_ok=True)
    return backup
