# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""The XVF3620 USB CDC (virtual COM port) control protocol.

The device accepts one ASCII command per line, terminated by a single
newline::

    g <reg>          ->  GET 0x<reg> <value>
    s <reg> <value>  ->  SET 0x<reg> <value>

Registers and values are 8-bit. Anything the device cannot parse makes it print
a three-line help text instead of a reply. It also prints that help text once,
about two seconds after it enumerates, and discards any input pending at that
moment. The device acknowledges a SET even when the register is read-only or
does not exist, so a SET reply does not prove that the value was applied:
callers must read the register back.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Protocol

from .registers import VALUE_MAX, VALUE_MIN

REPLY_RE = re.compile(r"^(GET|SET) 0x([0-9a-fA-F]{1,2}) ([0-9]{1,3})$")
HELP_PREFIX = "AFEnext control."

DEFAULT_TIMEOUT_S = 1.0
DEFAULT_RETRIES = 1


class ProtocolError(Exception):
    """Base class for control protocol failures."""


class DeviceTimeout(ProtocolError):
    """The device did not reply in time."""


class CommandRejected(ProtocolError):
    """The device answered with its help text instead of a reply."""


class UnexpectedReply(ProtocolError):
    """The device replied, but not with what was asked for."""


class ConnectionLost(ProtocolError):
    """The serial port failed; the device has probably been unplugged."""


class Transport(Protocol):
    """The subset of ``serial.Serial`` the link uses."""

    def write(self, data: bytes) -> object: ...
    def readline(self) -> bytes: ...
    def reset_input_buffer(self) -> None: ...
    def close(self) -> None: ...


def _check_byte(value: int, what: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not VALUE_MIN <= value <= VALUE_MAX:
        raise ValueError(f"{what} must be a whole number from {VALUE_MIN} to {VALUE_MAX}, not {value!r}")


class Xvf3620Link:
    """Thread-safe register get/set over an open transport."""

    def __init__(self, transport: Transport, timeout: float = DEFAULT_TIMEOUT_S, retries: int = DEFAULT_RETRIES):
        self.transport = transport
        self.timeout = timeout
        self.retries = retries
        self._lock = threading.Lock()
        self._closed = False

    def get(self, reg_id: int) -> int:
        """Read one register."""
        _check_byte(reg_id, "Register ID")
        return self._transact("GET", reg_id, f"g 0x{reg_id:02x}", None)

    def set(self, reg_id: int, value: int) -> None:
        """Send a register write. Read the register back to confirm it applied."""
        _check_byte(reg_id, "Register ID")
        _check_byte(value, "Value")
        self._transact("SET", reg_id, f"s 0x{reg_id:02x} {value}", value)

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                try:
                    self.transport.close()
                except OSError:
                    pass

    def _transact(self, kind: str, reg_id: int, command: str, sent_value: int | None) -> int:
        with self._lock:
            if self._closed:
                raise ConnectionLost("The connection is closed")
            last_error: ProtocolError | None = None
            for _attempt in range(self.retries + 1):
                try:
                    return self._attempt(kind, reg_id, command, sent_value)
                except (DeviceTimeout, CommandRejected) as error:
                    # The boot-time help text discards pending input, so one
                    # lost or "rejected" command is expected and worth a retry.
                    last_error = error
                except OSError as error:
                    raise ConnectionLost(f"Serial port error: {error}") from error
            assert last_error is not None
            raise last_error

    def _attempt(self, kind: str, reg_id: int, command: str, sent_value: int | None) -> int:
        transport = self.transport
        transport.reset_input_buffer()
        transport.write((command + "\n").encode("ascii"))
        deadline = time.monotonic() + self.timeout
        pending = b""
        ignored: list[str] = []
        while time.monotonic() < deadline:
            chunk = transport.readline()
            if not chunk:
                time.sleep(0.002)
                continue
            pending += chunk
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                line = raw.decode("ascii", errors="replace").strip()
                if not line:
                    continue
                match = REPLY_RE.match(line)
                if match is None:
                    if line.startswith(HELP_PREFIX):
                        raise CommandRejected(f"The device did not accept '{command}'")
                    ignored.append(line)
                    continue
                if match.group(1) != kind or int(match.group(2), 16) != reg_id:
                    ignored.append(line)  # a late reply to an earlier command
                    continue
                value = int(match.group(3))
                if value > VALUE_MAX:
                    raise UnexpectedReply(f"Reply to '{command}' carries an impossible value: '{line}'")
                if sent_value is not None and value != sent_value:
                    raise UnexpectedReply(f"The device acknowledged '{command}' with a different value: '{line}'")
                return value
        detail = f" (received: {' | '.join(ignored[-3:])})" if ignored else ""
        raise DeviceTimeout(f"No reply to '{command}' within {self.timeout:g} s{detail}")
