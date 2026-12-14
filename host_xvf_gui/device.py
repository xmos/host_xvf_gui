# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""An XVF3620 device: the register map applied to a control link, plus
serial port discovery."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .protocol import ConnectionLost, ProtocolError, Xvf3620Link
from .registers import Register

BAUD_RATE = 115200  # Nominal: the port is USB CDC, so the rate has no effect.

XMOS_VENDOR_ID = 0x20B1
XVF3620_PRODUCT_IDS = (0x4E01, 0x4E02)  # UAC1.0 and UAC2.0 builds of sw_xvf3620

REG_LIBRARY_VERSION = (0xF0, 0xF1, 0xF2)
REG_DSP_VERSION = (0xF3, 0xF4, 0xF5)


@dataclass(frozen=True)
class DeviceInfo:
    """Firmware versions reported by the device."""

    library_version: tuple[int, int, int]
    dsp_version: tuple[int, int, int]

    @property
    def library_text(self) -> str:
        return ".".join(str(part) for part in self.library_version)

    @property
    def dsp_text(self) -> str:
        return ".".join(str(part) for part in self.dsp_version)


@dataclass(frozen=True)
class WriteResult:
    """The outcome of a register write, confirmed by reading the register back."""

    register: Register
    requested: int
    readback: int

    @property
    def applied(self) -> bool:
        return self.requested == self.readback


@dataclass(frozen=True)
class PortInfo:
    """A serial port present on this computer."""

    device: str
    description: str = ""
    vid: int | None = None
    pid: int | None = None

    @property
    def is_xvf3620(self) -> bool:
        """True if the USB IDs are those of the standard XVF3620 firmware."""
        return self.vid == XMOS_VENDOR_ID and self.pid in XVF3620_PRODUCT_IDS

    @property
    def label(self) -> str:
        text = self.device
        if self.description and self.description != self.device:
            text += f" - {self.description}"
        if self.is_xvf3620:
            text += " [XVF3620]"
        return text


class Xvf3620Device:
    """Validated register access to one connected XVF3620."""

    def __init__(self, link: Xvf3620Link, port: str = "", info: DeviceInfo | None = None):
        self.link = link
        self.port = port
        self.info = info

    def read(self, register: Register) -> int:
        return self.link.get(register.reg_id)

    def write(self, register: Register, value: int) -> WriteResult:
        """Range-check and write ``value``, then read back what the device holds."""
        register.check(value)
        self.link.set(register.reg_id, value)
        return WriteResult(register, value, self.link.get(register.reg_id))

    def read_info(self) -> DeviceInfo:
        """Read the firmware versions. Doubles as the check that this is an XVF3620."""
        self.info = DeviceInfo(
            library_version=tuple(self.link.get(reg) for reg in REG_LIBRARY_VERSION),
            dsp_version=tuple(self.link.get(reg) for reg in REG_DSP_VERSION),
        )
        return self.info

    def close(self) -> None:
        self.link.close()


def list_ports() -> list[PortInfo]:
    """List serial ports, XVF3620 candidates first."""
    from serial.tools import list_ports as serial_list_ports

    ports = [
        PortInfo(port.device, port.description or "", port.vid, port.pid)
        for port in serial_list_ports.comports()
    ]
    return sorted(ports, key=lambda port: (not port.is_xvf3620, port.device))


def open_port(port: str) -> Xvf3620Device:
    """Open ``port`` and confirm that an XVF3620 answers on it.

    Raises ProtocolError (including ConnectionLost if the port cannot be
    opened) and leaves nothing open on failure.
    """
    import serial

    try:
        transport = serial.Serial(port, baudrate=BAUD_RATE, timeout=0.05, write_timeout=1.0)
    except (OSError, ValueError) as error:
        raise ConnectionLost(f"Cannot open {port}: {error}") from error
    device = Xvf3620Device(Xvf3620Link(transport), port)
    try:
        device.read_info()
    except BaseException:
        device.close()
        raise
    return device


def detect_device(
    lister: Callable[[], list[PortInfo]] = list_ports,
    opener: Callable[[str], Xvf3620Device] = open_port,
) -> Xvf3620Device | None:
    """Connect to the first port with XVF3620 USB IDs that answers correctly.

    Only ports whose USB vendor and product IDs match the XVF3620 are opened,
    so nothing is ever sent to an unrelated serial device.
    """
    for port in lister():
        if not port.is_xvf3620:
            continue
        try:
            return opener(port.device)
        except ProtocolError:
            continue
    return None
