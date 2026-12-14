# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""A stand-in for an XVF3620's USB CDC control port.

It reproduces the behaviour of lib_afenext 1.0.0 (``cdc_control.xc``,
``string_parse.c`` and ``afenext_control.xc``) closely enough to exercise the
host side, including the awkward parts:

* commands end at either ``\\r`` or ``\\n``, so ``\\r\\n`` yields a second,
  empty command that is answered with the help text;
* anything unparseable (including values above 255) gets the help text;
* every SET is acknowledged, even for registers the firmware cannot write;
* reads of unknown registers return 0;
* replies end ``\\n`` followed by a separate ``\\r``.
"""

from __future__ import annotations

import re

from host_xvf_gui.registers import RegisterMap

HELP = (b"AFEnext control. Syntax as follows (values are hex or decimal eg. 0x10 or 123):\n\r"
        b"s <reg> <val>\n\rg <reg>\n\r")
CMD_BUF_LEN = 64
_STRTOUL_RE = re.compile(r"^(0[xX][0-9a-fA-F]+|[1-9][0-9]*|0[0-7]*)$")


def _strtoul(token: str) -> int | None:
    """``strtoul(token, &end, 0)`` restricted to 0..255, as parse_number() does."""
    if not _STRTOUL_RE.match(token):
        return None
    value = int(token, 16) if token[:2].lower() == "0x" else int(token, 8) if token.startswith("0") else int(token)
    return value if value <= 255 else None


class FakeXvf3620:
    """Implements the transport interface used by ``Xvf3620Link``."""

    def __init__(self, registers: RegisterMap, *, ignore_writes: tuple[int, ...] = (), clamp: dict[int, int] | None = None,
                 version: tuple[int, int, int] = (1, 0, 0), dsp_version: tuple[int, int, int] = (1, 0, 0),
                 chunk: int | None = None):
        self.values = {register.reg_id: register.default or 0 for register in registers}
        self.values.update(dict(zip((0xF0, 0xF1, 0xF2), version)))
        self.values.update(dict(zip((0xF3, 0xF4, 0xF5), dsp_version)))
        self.writable = {register.reg_id for register in registers if register.writable}
        self.ignore_writes = set(ignore_writes)  # acknowledged but not applied
        self.clamp = dict(clamp or {})  # register -> highest value it really takes
        self.chunk = chunk  # deliver output in pieces of this many bytes
        self.output = bytearray()
        self.buffer = bytearray()
        self.commands: list[str] = []  # every command line the device processed
        self.swallow = 0  # commands to answer with the boot-time help text instead
        self.mute = False  # never answer
        self.connected = True
        self.closed = False

    # ---- transport interface

    def write(self, data: bytes) -> int:
        self._check()
        for byte in data:
            if byte == 0:
                continue
            self.buffer.append(byte)
            if len(self.buffer) == CMD_BUF_LEN:
                self.buffer.clear()
                self._emit(b"\r\n")
            if byte in (0x0A, 0x0D):
                line = self.buffer.decode("ascii", errors="replace")
                self.buffer.clear()
                self._execute(line)
        return len(data)

    def readline(self) -> bytes:
        self._check()
        if not self.output:
            return b""
        end = self.output.find(b"\n")
        size = len(self.output) if end < 0 else end + 1
        if self.chunk is not None:
            size = min(size, self.chunk)
        data = bytes(self.output[:size])
        del self.output[:size]
        return data

    def reset_input_buffer(self) -> None:
        self._check()
        self.output.clear()

    def flush(self) -> None:
        self._check()

    def close(self) -> None:
        self.closed = True

    # ---- test helpers

    def inject(self, text: bytes) -> None:
        """Queue unsolicited output, as if sent before the next command."""
        self.output += text

    def unplug(self) -> None:
        self.connected = False

    # ---- firmware behaviour

    def _check(self) -> None:
        if not self.connected:
            raise OSError("device reports readiness to read but returned no data (device disconnected?)")
        if self.closed:
            raise OSError("Attempting to use a port that is not open")

    def _emit(self, data: bytes) -> None:
        if not self.mute:
            self.output += data

    def _execute(self, line: str) -> None:
        self.commands.append(line.strip())
        if self.swallow:
            self.swallow -= 1
            self._emit(HELP)
            return
        tokens = line.split()
        verb = tokens[0].lower() if tokens else ""
        numbers = [_strtoul(token) for token in tokens[1:]]
        if verb in ("g", "get") and len(numbers) == 1 and None not in numbers:
            reg = numbers[0]
            self._emit(b"GET 0x%x %d\n" % (reg, self.values.get(reg, 0)))
        elif verb in ("s", "set") and len(numbers) == 2 and None not in numbers:
            reg, value = numbers
            if reg in self.writable and reg not in self.ignore_writes:
                self.values[reg] = min(value, self.clamp.get(reg, 255))
            self._emit(b"SET 0x%x %d\n" % (reg, value))
        else:
            self._emit(HELP)
        self._emit(b"\r")
