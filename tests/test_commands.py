# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import pytest

from host_xvf_gui.commands import parse_command, parse_script


@pytest.mark.parametrize("text, reg_id, value", [
    ("g 0x33", 0x33, None),
    ("GET afenext_agc_min_gain_db", 0x33, None),
    ("s 0x33 40", 0x33, 40),
    ("set AFENEXT_AGC_MIN_GAIN_DB 0x28", 0x33, 40),
    ("g 0x99", 0x99, None),  # not in the map, but still a valid ID to query
])
def test_valid_commands(registers, text, reg_id, value):
    command = parse_command(text, registers)
    assert (command.reg_id, command.value) == (reg_id, value)


@pytest.mark.parametrize("text, message", [
    ("", "Empty"),
    ("read 0x33", "Unknown command"),
    ("g", "Usage"),
    ("s 0x33", "Usage"),
    ("s 0x33 1 2", "Usage"),
    ("g NOT_A_REGISTER", "neither"),
    ("g 0x100", "outside"),
    ("s 0x33 91", "outside the valid range"),
    ("s 0x99 1", "not in the register map"),
    ("s AFENEXT_STATE_VAD_E 1", "read-only"),
    ("s 0x33 abc", "not a whole number"),
])
def test_invalid_commands(registers, text, message):
    with pytest.raises(ValueError, match=message):
        parse_command(text, registers)


def test_script(registers):
    script = """
        # comment
        ; another comment
        // and another
        s 0x33 30
        g AFENEXT_AGC_MIN_GAIN_DB
    """
    assert [(c.reg_id, c.value) for c in parse_script(script, registers)] == [(0x33, 30), (0x33, None)]


def test_script_errors_name_the_line(registers):
    with pytest.raises(ValueError, match="Line 3: "):
        parse_script("g 0x00\n\ns 0x33 999\n", registers)
