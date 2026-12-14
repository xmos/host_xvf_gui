# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import update_register_map  # noqa: E402

from host_xvf_gui.registers import load_register_map  # noqa: E402

HEADER = """
#define AFENEXT_AEC_ON_OFF      (0x00) // enable acoustic echo canceller
#define AFENEXT_INIT_GAIN       (0x31) // initial gain
#define AFENEXT_STATUS          (0xD4)
#define AFENEXT_UNUSED          (0xD0)
#define AFENEXT_VERSION_MAJOR   (0xF0)      // library version
"""

DISPATCH = """
void handle_reg_write(int regnum, uint8_t data, client control_if_edb hci, client control_if_aec hci_aec)
{
    switch (regnum)
    {
        case ((uint8_t)AFENEXT_AEC_ON_OFF):
            hci_aec.set_aec_enable(data);
            break;
        // case ((uint8_t)AFENEXT_INIT_GAIN):  commented out, so not writable
        default:
            break;
    }
}

uint8_t handle_reg_read(int regnum, client control_if_edb hci, client control_if_aec hci_aec)
{
    switch (regnum)
    {
        case ((uint8_t)AFENEXT_AEC_ON_OFF): data = 1; break;
        case ((uint8_t)AFENEXT_INIT_GAIN): data = 2; break;
        case ((uint8_t)AFENEXT_STATUS): data = 3; break;
        case ((uint8_t)AFENEXT_VERSION_MAJOR): data = 4; break;
    }
}
"""

# Hard-wrapped like the real document.
DOCUMENTATION = '''"Register
ID",Command name,Module,Description,Read/Write,"Param
unit","Param
min
value","Param
max
value","Defau
lt
value","Dependencies and
side-effects"
0x00,AFENEXT_AEC_ON_OFF,AEC,"Enables or disables
echo cancellation.",Read/Write,-,0,1,1,
0x31,AFENEXT_INIT_GAIN,AGC,Initial gain.,Read/Write,dB,0,90,0,"Set at
initialisation."
0xD4,AFENEXT_STATUS,States,Undocumented,Read,-,,,-,
'''


@pytest.fixture
def lib_afenext(tmp_path):
    files = {
        "lib_afenext/api/afenext_control.h": HEADER,
        "lib_afenext/src/afenext_control.xc": DISPATCH,
        "doc/control_table/control_registers_autogen.csv": DOCUMENTATION,
        "lib_afenext/lib_build_info.cmake": "set(LIB_NAME lib_afenext)\nset(LIB_VERSION 2.3.4)\n",
    }
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return tmp_path


def test_generated_map_reflects_the_firmware(lib_afenext, tmp_path, capsys):
    output = tmp_path / "out.csv"
    assert update_register_map.main(["--lib-afenext", str(lib_afenext), "--output", str(output)]) == 0
    registers = load_register_map(output)
    assert registers.source_version == "2.3.4"
    assert [register.key for register in registers] == ["0x00", "0x31", "0xD4", "0xF0"]

    aec = registers.by_id[0x00]
    assert (aec.writable, aec.minimum, aec.maximum, aec.default, aec.unit) == (True, 0, 1, 1, "")
    assert aec.description == "Switch acoustic echo cancellation on or off."

    init_gain = registers.by_id[0x31]
    assert not init_gain.writable and init_gain.default is None
    assert "Cannot be written" in init_gain.notes

    assert registers.by_id[0xD4].description == "Status"
    assert registers.by_id[0xF0].module == "Version"
    assert registers.by_id[0xF0].description == "Version major"

    out = capsys.readouterr().out
    assert "AFENEXT_INIT_GAIN (0x31) is documented Read/Write" in out
    assert "omitted AFENEXT_UNUSED" in out


def test_not_a_checkout(tmp_path):
    with pytest.raises(SystemExit):
        update_register_map.main(["--lib-afenext", str(tmp_path), "--output", str(tmp_path / "out.csv")])


@pytest.mark.skipif(not os.environ.get("LIB_AFENEXT_PATH"), reason="set LIB_AFENEXT_PATH to a lib_afenext checkout")
def test_shipped_map_is_up_to_date(tmp_path):
    output = tmp_path / "out.csv"
    update_register_map.main(["--lib-afenext", os.environ["LIB_AFENEXT_PATH"], "--output", str(output)])
    shipped = REPO_ROOT / "host_xvf_gui" / "data" / "xvf3620_registers.csv"
    assert output.read_text() == shipped.read_text()
