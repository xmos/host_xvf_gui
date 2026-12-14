# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import pytest
from fake_firmware import FakeXvf3620

from host_xvf_gui.device import PortInfo, Xvf3620Device, detect_device
from host_xvf_gui.protocol import DeviceTimeout, Xvf3620Link


def test_write_is_confirmed_by_read_back(device, registers, fake):
    result = device.write(registers.by_name["AFENEXT_AGC_MIN_GAIN_DB"], 35)
    assert result.applied and result.readback == 35
    assert fake.commands == ["s 0x33 35", "g 0x33"]


def test_write_the_firmware_ignores_is_reported(registers):
    fake = FakeXvf3620(registers, ignore_writes=(0x01,))
    device = Xvf3620Device(Xvf3620Link(fake, timeout=0.2))
    result = device.write(registers.by_name["AFENEXT_HIGHPASS_CUTOFF"], 100)
    assert not result.applied
    assert (result.requested, result.readback) == (100, 150)


def test_write_the_firmware_limits_is_reported(registers):
    fake = FakeXvf3620(registers, clamp={0x61: 40})
    result = Xvf3620Device(Xvf3620Link(fake, timeout=0.2)).write(registers.by_name["AFENEXT_AI_DENOISING_LEVEL"], 90)
    assert not result.applied and result.readback == 40


@pytest.mark.parametrize("name, value", [
    ("AFENEXT_AGC_MIN_GAIN_DB", 91),  # above the documented maximum of 90
    ("AFENEXT_HIGHPASS_CUTOFF", 0),  # below the documented minimum of 1
    ("AFENEXT_AGC_INIT_GAIN_DB", 10),  # the firmware has no write handler
    ("AFENEXT_AGC_CURRENT_GAIN_DB", 1),  # read-only status
])
def test_invalid_writes_are_refused_before_sending(device, registers, fake, name, value):
    with pytest.raises(ValueError):
        device.write(registers.by_name[name], value)
    assert fake.commands == []


def test_read_info(registers):
    fake = FakeXvf3620(registers, version=(1, 2, 3), dsp_version=(4, 5, 6))
    info = Xvf3620Device(Xvf3620Link(fake, timeout=0.2)).read_info()
    assert (info.library_text, info.dsp_text) == ("1.2.3", "4.5.6")


def test_port_identification():
    assert PortInfo("COM3", "USB Serial Device", 0x20B1, 0x4E02).is_xvf3620
    assert PortInfo("COM3", "", 0x20B1, 0x4E01).is_xvf3620
    assert not PortInfo("COM4", "XMOS XTAG-4", 0x20B1, 0xF7D5).is_xvf3620
    assert not PortInfo("/dev/ttyS0").is_xvf3620
    assert PortInfo("COM3", "USB Serial Device", 0x20B1, 0x4E02).label == "COM3 - USB Serial Device [XVF3620]"


def test_detection_only_opens_ports_with_xvf3620_usb_ids(device):
    ports = [
        PortInfo("/dev/ttyUSB0", "USB-to-Serial", 0x0403, 0x6001),
        PortInfo("/dev/cu.debug", "XMOS XTAG-4", 0x20B1, 0xF7D5),
        PortInfo("/dev/cu.usbmodem1", "XVF3620 (UAC2.0)", 0x20B1, 0x4E02),
    ]
    opened = []

    def opener(port):
        opened.append(port)
        return device

    assert detect_device(lambda: ports, opener) is device
    assert opened == ["/dev/cu.usbmodem1"]


def test_detection_skips_a_port_that_does_not_answer(device):
    ports = [PortInfo("A", "", 0x20B1, 0x4E01), PortInfo("B", "", 0x20B1, 0x4E02)]

    def opener(port):
        if port == "A":
            raise DeviceTimeout("no reply")
        return device

    assert detect_device(lambda: ports, opener) is device


def test_detection_finds_nothing():
    assert detect_device(lambda: [PortInfo("COM1")], lambda port: pytest.fail("must not open")) is None
