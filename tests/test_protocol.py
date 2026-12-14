# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import time

import pytest
from fake_firmware import FakeXvf3620

from host_xvf_gui.protocol import (
    CommandRejected,
    ConnectionLost,
    DeviceTimeout,
    UnexpectedReply,
    Xvf3620Link,
)


def test_get_returns_register_value(fake, link):
    fake.values[0x33] = 30
    assert link.get(0x33) == 30
    assert fake.commands == ["g 0x33"]


def test_set_is_acknowledged(fake, link):
    link.set(0x33, 40)
    assert fake.values[0x33] == 40
    assert fake.commands == ["s 0x33 40"]


def test_commands_end_with_a_single_newline(fake, link):
    # "\r\n" would be two terminators to the firmware: the empty second command
    # produces help text that would be mistaken for the next reply.
    link.get(0x00)
    link.get(0x01)
    assert fake.commands == ["g 0x00", "g 0x01"]


@pytest.mark.parametrize("value", [-1, 256, 300, 1.5, "7", True])
def test_out_of_range_values_are_never_sent(fake, link, value):
    with pytest.raises(ValueError):
        link.set(0x33, value)
    assert fake.commands == []


@pytest.mark.parametrize("reg_id", [-1, 256])
def test_out_of_range_register_ids_are_never_sent(fake, link, reg_id):
    with pytest.raises(ValueError):
        link.get(reg_id)
    assert fake.commands == []


def test_help_text_is_an_error_not_a_value(fake, link):
    fake.swallow = 5
    with pytest.raises(CommandRejected):
        link.get(0x33)


def test_command_lost_to_boot_help_is_retried(fake, link):
    # About two seconds after enumeration the firmware prints its help text
    # and discards pending input: the first command after that is lost.
    fake.values[0x33] = 12
    fake.swallow = 1
    assert link.get(0x33) == 12
    assert fake.commands == ["g 0x33", "g 0x33"]


def test_late_reply_to_an_earlier_command_is_ignored(fake, link):
    fake.values[0x33] = 30
    link.transport.reset_input_buffer = lambda: None  # let the stale reply survive
    fake.inject(b"GET 0x0 1\n\rSET 0x33 99\n\r")
    assert link.get(0x33) == 30


def test_reply_split_across_reads_is_reassembled(registers):
    fake = FakeXvf3620(registers, chunk=3)
    fake.values[0x61] = 200
    assert Xvf3620Link(fake, timeout=0.2).get(0x61) == 200


def test_silent_device_times_out(fake):
    fake.mute = True
    link = Xvf3620Link(fake, timeout=0.05, retries=0)
    started = time.monotonic()
    with pytest.raises(DeviceTimeout):
        link.get(0x33)
    assert time.monotonic() - started < 1.0


def test_acknowledgement_with_a_different_value_is_an_error(fake, link):
    fake._execute = lambda line: fake.output.extend(b"SET 0x33 7\n\r")
    with pytest.raises(UnexpectedReply):
        link.set(0x33, 40)


def test_serial_failure_means_connection_lost(fake, link):
    fake.unplug()
    with pytest.raises(ConnectionLost):
        link.get(0x33)


def test_closed_link_refuses_commands(fake, link):
    link.close()
    assert fake.closed
    with pytest.raises(ConnectionLost):
        link.get(0x33)
    link.close()  # closing twice is harmless
