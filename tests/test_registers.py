# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import pytest

from host_xvf_gui.registers import RegisterMapError, parse_register_map, parse_value

HEADER = "Register ID,Command name,Module,Access,Unit,Min,Max,Default,Description,Notes\n"


def test_shipped_map(registers):
    assert registers.source_version == "1.0.0"
    assert len(registers) == 43
    assert sum(register.writable for register in registers) == 20
    assert registers.by_name["AFENEXT_AGC_MIN_GAIN_DB"].key == "0x33"
    # Documented as writable, but lib_afenext 1.0.0 has no write handler.
    assert not registers.by_name["AFENEXT_AGC_INIT_GAIN_DB"].writable
    for register in registers:
        if register.writable:
            assert register.default is not None, register.name
            register.check(register.default)
    assert all(reg_id in registers.by_id for reg_id in range(0xF0, 0xF6))


@pytest.mark.parametrize("text, value", [("0", 0), ("30", 30), (" 255 ", 255), ("0x1E", 30), ("0X1e", 30)])
def test_parse_value(text, value):
    assert parse_value(text) == value


@pytest.mark.parametrize("text", ["", "abc", "-5", "1e2", "1.5", "0x", "12 dB", "+3"])
def test_parse_value_rejects(text):
    with pytest.raises(ValueError):
        parse_value(text)


def test_check(registers):
    register = registers.by_name["AFENEXT_ES_STRENGTH"]
    register.check(0)
    register.check(3)
    with pytest.raises(ValueError, match="0 to 3"):
        register.check(4)
    with pytest.raises(ValueError, match="read-only"):
        registers.by_name["AFENEXT_STATE_VAD_E"].check(0)


def test_unbounded_writable_register_is_limited_to_a_byte():
    registers = parse_register_map(HEADER + "0x05,REG,,Read/Write,,,,,,\n")
    registers.by_id[5].check(255)
    with pytest.raises(ValueError):
        registers.by_id[5].check(256)


def test_lookup(registers):
    assert registers.lookup("afenext_agc_min_gain_db").reg_id == 0x33
    assert registers.lookup("0x33").name == "AFENEXT_AGC_MIN_GAIN_DB"
    assert registers.lookup("51").reg_id == 0x33
    assert registers.lookup("0x99") is None
    assert registers.lookup("NOPE") is None


def test_metadata_lines():
    registers = parse_register_map("# lib_afenext version: 9.8.7\n" + HEADER + "0x00,A,,Read,,,,,,\n")
    assert registers.source_version == "9.8.7"


@pytest.mark.parametrize("rows, message", [
    ("0x00,A,,Write,,,,,,\n", "Access"),
    ("0x00,A,,Read,,,,,,\n0x00,B,,Read,,,,,,\n", "duplicated register ID"),
    ("0x00,A,,Read,,,,,,\n0x01,A,,Read,,,,,,\n", "duplicated register name"),
    ("0x00,A,,Read/Write,,5,1,,,\n", "Min is greater"),
    ("0x00,A,,Read/Write,,0,3,9,,\n", "Default"),
    ("0x100,A,,Read,,,,,,\n", "8-bit"),
    (",A,,Read,,,,,,\n", "required"),
    ("", "no registers"),
])
def test_malformed_maps_are_rejected(rows, message):
    with pytest.raises(RegisterMapError, match=message):
        parse_register_map(HEADER + rows)
