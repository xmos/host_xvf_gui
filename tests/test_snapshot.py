# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import json

import pytest

from host_xvf_gui.snapshot import SnapshotError, load_snapshot, parse_snapshot, save_snapshot


def test_round_trip(tmp_path, registers):
    values = {register.reg_id: register.default for register in registers if register.writable}
    values[0x33] = 42
    path = tmp_path / "settings.json"
    save_snapshot(path, registers, values, "lib_afenext 1.0.0")
    data = json.loads(path.read_text())
    assert data["registers"]["AFENEXT_AGC_MIN_GAIN_DB"] == {"id": "0x33", "access": "Read/Write", "value": 42}
    loaded = load_snapshot(path, registers)
    assert loaded.values == values
    assert (loaded.read_only, loaded.problems) == (0, [])


def test_file_from_the_previous_tool_loads(registers):
    # The format written by XVF_control_GUI: string values, "key" for the ID.
    legacy = {
        "format": "Unified XVF register snapshot",
        "device": "XVF3620",
        "registers": {
            "AFENEXT_AGC_MIN_GAIN_DB": {"key": "0x33", "access": "Read/Write", "count": 1, "type": "", "value": "30"},
            "AFENEXT_AGC_INIT_GAIN_DB": {"key": "0x31", "access": "Read/Write", "count": 1, "type": "", "value": "55"},
            "AFENEXT_AGC_CURRENT_GAIN_DB": {"key": "0x36", "access": "Read", "count": 1, "type": "", "value": "56"},
        },
    }
    loaded = parse_snapshot(legacy, registers)
    assert loaded.values == {0x33: 30}
    assert loaded.read_only == 2  # INIT_GAIN cannot be written by the firmware


def test_invalid_entries_are_reported_not_applied(registers):
    data = {"format": "XVF3620 register snapshot", "registers": {
        "AFENEXT_ES_STRENGTH": {"value": 9},
        "AFENEXT_AEC_ON_OFF": {"value": "on"},
        "AFENEXT_UNKNOWN": {"value": 1},
        "AFENEXT_LOSS_STRENGTH": {"value": "0x14"},
    }}
    loaded = parse_snapshot(data, registers)
    assert loaded.values == {0x41: 20}
    assert len(loaded.problems) == 3


def test_registers_are_matched_by_name_not_stored_id(registers):
    # IDs moved between lib_afenext releases: 0x10 was ES_ON_OFF in 1.0.0 but
    # LOSS_STRENGTH in 0.9.0. An unknown name must not fall back to its ID.
    data = {"format": "XVF3620 register snapshot", "registers": {
        "AFENEXT_OLD_NAME": {"id": "0x41", "value": 18},
        "0x33": {"id": "0x33", "value": 40},
        "AFENEXT_LOSS_STRENGTH": {"id": "0x10", "value": 12},
    }}
    loaded = parse_snapshot(data, registers)
    assert loaded.values == {0x41: 12}
    assert len(loaded.problems) == 2


@pytest.mark.parametrize("data, message", [
    ([], "not an XVF3620"),
    ({"format": "XVF3620 register snapshot", "format_version": 2, "registers": {}}, "format version 2"),
    ({"format": "XVF3620 register snapshot", "format_version": "1", "registers": {}}, "invalid format_version"),
    ({"format": "XVF3620 register snapshot", "format_version": 0, "registers": {}}, "invalid format_version"),
    ({"format": "something else"}, "not an XVF3620"),
    ({"format": "Unified XVF register snapshot", "device": "XVF3800", "registers": {}}, "XVF3800"),
    ({"format": "XVF3620 register snapshot"}, "no register values"),
])
def test_wrong_files_are_rejected(registers, data, message):
    with pytest.raises(SnapshotError, match=message):
        parse_snapshot(data, registers)


def test_unreadable_files(tmp_path, registers):
    with pytest.raises(SnapshotError, match="Cannot read"):
        load_snapshot(tmp_path / "missing.json", registers)
    (tmp_path / "bad.json").write_text("{")
    with pytest.raises(SnapshotError, match="not a JSON"):
        load_snapshot(tmp_path / "bad.json", registers)
