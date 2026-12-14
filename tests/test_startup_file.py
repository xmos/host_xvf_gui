# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
import pytest

from host_xvf_gui.startup_file import (
    StartupFileError,
    apply_startup_changes,
    parse_startup_file,
    plan_startup_changes,
    read_startup_file,
    write_startup_file,
)

# Minimal fixture with the shape and tuning values of the reference application.
SW_XVF3620 = """\
#include "afenext_control.h"

void startup_control(client control_if_edb hci, client control_if_aec hci_aec)
{
    // these parameters have been tuned to the XMOS XK-VOICE-L71 development board
    handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30, hci, hci_aec);
    handle_reg_write(AFENEXT_AGC_MAX_GAIN_DB, 80, hci, hci_aec);
    handle_reg_write(AFENEXT_LOSS_STRENGTH, 10, hci, hci_aec);
    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);

}
"""

# Empty function with a commented-out example and no final newline.
EMPTY = """\
#include "afenext_control.h"

void startup_control(client control_if_edb hci, client control_if_aec hci_aec)
{

    // handle_reg_write(reg_number, write_data, hci, hci_aec); // My startup command
}"""


def defaults(registers):
    return {register.reg_id: register.default for register in registers if register.writable}


def plan_and_apply(text, registers, **changes):
    values = defaults(registers)
    values.update({registers.by_name[name].reg_id: value for name, value in changes.items()})
    startup = parse_startup_file(text)
    plan = plan_startup_changes(startup, registers, values)
    return plan, apply_startup_changes(startup, registers, plan.changes)


def test_existing_writes_are_found_and_comments_ignored():
    startup = parse_startup_file(SW_XVF3620)
    assert [(write.target, write.value) for write in startup.writes] == [
        ("AFENEXT_AGC_MIN_GAIN_DB", 30), ("AFENEXT_AGC_MAX_GAIN_DB", 80),
        ("AFENEXT_LOSS_STRENGTH", 10), ("AFENEXT_LOSS_FAR_BLOCKS", 4),
    ]


def test_file_matching_the_device_needs_no_changes(registers):
    plan, text = plan_and_apply(SW_XVF3620, registers, AFENEXT_AGC_MIN_GAIN_DB=30, AFENEXT_AGC_MAX_GAIN_DB=80,
                                AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=4)
    assert plan.changes == [] and plan.skipped == []
    assert text == SW_XVF3620


def test_change_remove_and_add(registers):
    plan, text = plan_and_apply(SW_XVF3620, registers, AFENEXT_AGC_MIN_GAIN_DB=35, AFENEXT_AGC_MAX_GAIN_DB=80,
                                AFENEXT_LOSS_STRENGTH=20, AFENEXT_LOSS_FAR_BLOCKS=4, AFENEXT_ES_STRENGTH=2)
    assert [(c.register.name, c.before, c.after) for c in plan.changes] == [
        ("AFENEXT_ES_STRENGTH", None, 2),
        ("AFENEXT_AGC_MIN_GAIN_DB", 30, 35),
        ("AFENEXT_LOSS_STRENGTH", 10, None),  # back to its default of 20: no write needed
    ]
    assert text == SW_XVF3620.replace(
        "MIN_GAIN_DB, 30,", "MIN_GAIN_DB, 35,"
    ).replace(
        "    handle_reg_write(AFENEXT_LOSS_STRENGTH, 10, hci, hci_aec);\n", ""
    ).replace(
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);\n",
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);\n"
        "    handle_reg_write(AFENEXT_ES_STRENGTH, 2, hci, hci_aec);\n",
    )


def test_only_chosen_changes_are_applied(registers):
    startup = parse_startup_file(SW_XVF3620)
    values = defaults(registers) | {0x33: 35, 0x34: 80, 0x41: 10, 0x43: 4, 0x11: 2}
    plan = plan_startup_changes(startup, registers, values)
    chosen = [change for change in plan.changes if change.register.reg_id == 0x33]
    text = apply_startup_changes(startup, registers, chosen)
    assert text == SW_XVF3620.replace("MIN_GAIN_DB, 30,", "MIN_GAIN_DB, 35,")


def test_addition_into_an_empty_function_keeps_missing_final_newline(registers):
    _plan, text = plan_and_apply(EMPTY, registers, AFENEXT_AEC_ON_OFF=0)
    assert text == EMPTY.replace(
        "startup command\n}", "startup command\n    handle_reg_write(AFENEXT_AEC_ON_OFF, 0, hci, hci_aec);\n}"
    )


def test_additions_stay_inside_startup_control(registers):
    source = EMPTY + "\n\nvoid another(void)\n{\n    do_something();\n}\n"
    _plan, text = plan_and_apply(source, registers, AFENEXT_AEC_ON_OFF=0)
    function = text[text.index("void startup_control"):text.index("void another")]
    assert "handle_reg_write(AFENEXT_AEC_ON_OFF, 0, hci, hci_aec);" in function
    assert text.endswith("void another(void)\n{\n    do_something();\n}\n")


def test_writes_outside_startup_control_are_not_touched(registers):
    source = "void other(void)\n{\n    handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30, hci, hci_aec);\n}\n" + SW_XVF3620
    plan, text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=40, AFENEXT_AGC_MAX_GAIN_DB=80,
                                AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=4)
    assert [(c.before, c.after) for c in plan.changes] == [(30, 40)]
    assert text.startswith("void other(void)\n{\n    handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30,")
    assert "handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 40, hci, hci_aec);" in text


def test_values_are_compared_as_numbers(registers):
    source = SW_XVF3620.replace("MIN_GAIN_DB, 30,", "MIN_GAIN_DB, 0x1E,")
    plan, _text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=30, AFENEXT_AGC_MAX_GAIN_DB=80,
                                 AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=4)
    assert plan.changes == []


def test_numeric_register_ids_and_trailing_comments(registers):
    source = SW_XVF3620.replace("handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30, hci, hci_aec);",
                                "handle_reg_write(0x33, 30, hci, hci_aec); // tuned")
    _plan, text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=45, AFENEXT_AGC_MAX_GAIN_DB=80,
                                 AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=4)
    assert "    handle_reg_write(0x33, 45, hci, hci_aec); // tuned\n" in text


@pytest.mark.parametrize("target", ["65", "065", "53"])
def test_register_ids_must_be_names_or_hex(registers, target):
    # XC reads 065 as octal (0x35) while 65 is decimal (0x41), so any numeric
    # register ID other than 0x.. is too easy to misread and is left alone.
    source = SW_XVF3620.replace("handle_reg_write(AFENEXT_AGC_MIN_GAIN_DB, 30,",
                                f"handle_reg_write({target}, 30,")
    values = defaults(registers) | {0x33: 30, 0x34: 80, 0x35: 9, 0x41: 10, 0x43: 4}
    startup = parse_startup_file(source)
    plan = plan_startup_changes(startup, registers, values)
    assert any(f"'{target}'" in reason for reason in plan.skipped)
    assert [change.register.name for change in plan.changes] == ["AFENEXT_AGC_MIN_GAIN_DB", "AFENEXT_AGC_ADAPTION_SPEED"]
    text = apply_startup_changes(startup, registers, plan.changes)
    assert f"    handle_reg_write({target}, 30, hci, hci_aec);\n" in text


def test_lines_the_tool_cannot_interpret_are_left_alone(registers):
    source = SW_XVF3620.replace(
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);\n",
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, MY_BLOCKS, hci, hci_aec);\n"
        "    handle_reg_write(MY_REGISTER, 1, hci, hci_aec);\n"
        "    handle_reg_write(AFENEXT_AGC_INIT_GAIN_DB, 40, hci, hci_aec);\n",
    )
    plan, text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=30, AFENEXT_AGC_MAX_GAIN_DB=80,
                                AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=9)
    assert plan.changes == []
    assert len(plan.skipped) == 3
    assert any("MY_BLOCKS" in reason for reason in plan.skipped)
    assert any("MY_REGISTER" in reason for reason in plan.skipped)
    assert any("cannot be written by the firmware" in reason for reason in plan.skipped)
    assert text == source


def test_duplicate_writes_last_one_wins_and_removal_removes_all(registers):
    source = SW_XVF3620.replace(
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);\n",
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 4, hci, hci_aec);\n"
        "    handle_reg_write(AFENEXT_LOSS_FAR_BLOCKS, 8, hci, hci_aec);\n",
    )
    plan, text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=30, AFENEXT_AGC_MAX_GAIN_DB=80,
                                AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=16)
    assert [(c.before, c.after) for c in plan.changes] == [(8, None)]
    assert "LOSS_FAR_BLOCKS" not in text


def test_custom_interface_names_are_reused(registers):
    source = EMPTY.replace("client control_if_edb hci, client control_if_aec hci_aec",
                           "client control_if_edb i_edb, client control_if_aec i_aec")
    _plan, text = plan_and_apply(source, registers, AFENEXT_AEC_ON_OFF=0)
    assert "handle_reg_write(AFENEXT_AEC_ON_OFF, 0, i_edb, i_aec);" in text


def test_crlf_line_endings_are_kept(registers):
    source = SW_XVF3620.replace("\n", "\r\n")
    _plan, text = plan_and_apply(source, registers, AFENEXT_AGC_MIN_GAIN_DB=30, AFENEXT_AGC_MAX_GAIN_DB=80,
                                 AFENEXT_LOSS_STRENGTH=10, AFENEXT_LOSS_FAR_BLOCKS=4, AFENEXT_ES_STRENGTH=1)
    assert "\n" not in text.replace("\r\n", "")
    assert "    handle_reg_write(AFENEXT_ES_STRENGTH, 1, hci, hci_aec);\r\n" in text


@pytest.mark.parametrize("source, message", [
    ("void other(void)\n{\n}\n", "does not define"),
    ("void startup_control(client control_if_edb hci, client control_if_aec hci_aec);\n", "does not define"),
    ("void startup_control(client control_if_edb hci, client control_if_aec hci_aec)\n{ }\n", "closing brace"),
    ("void startup_control(client control_if_edb hci, client control_if_aec hci_aec)\n{\n"
     "    handle_reg_write(AFENEXT_AEC_ON_OFF, 1, hci, hci_aec); }\n", "closing brace"),
])
def test_files_that_cannot_be_edited_safely_are_rejected(source, message):
    with pytest.raises(StartupFileError, match=message):
        parse_startup_file(source)


def test_braces_in_comments_and_strings_do_not_confuse_the_parser(registers):
    source = SW_XVF3620.replace("// these parameters", '// a } brace\n    /* { */ printf("}");\n    // these parameters')
    startup = parse_startup_file(source)
    assert len(startup.writes) == 4


def test_write_keeps_a_backup_and_byte_order_mark(tmp_path, registers):
    path = tmp_path / "startup_control.xc"
    original = b"\xef\xbb\xbf" + SW_XVF3620.encode()
    path.write_bytes(original)
    startup = read_startup_file(path)
    values = defaults(registers) | {0x33: 35, 0x34: 80, 0x41: 10, 0x43: 4}
    plan = plan_startup_changes(startup, registers, values)
    backup = write_startup_file(startup, apply_startup_changes(startup, registers, plan.changes))
    assert backup.read_bytes() == original
    assert path.read_bytes() == b"\xef\xbb\xbf" + SW_XVF3620.replace("GAIN_DB, 30,", "GAIN_DB, 35,").encode()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["startup_control.xc", "startup_control.xc.bak"]


def test_write_refuses_to_break_the_file(tmp_path):
    path = tmp_path / "startup_control.xc"
    path.write_text(SW_XVF3620)
    startup = read_startup_file(path)
    with pytest.raises(StartupFileError, match="Refusing"):
        write_startup_file(startup, "garbage")
    assert path.read_text() == SW_XVF3620


def test_write_keeps_an_external_edit_made_after_preview(tmp_path):
    path = tmp_path / "startup_control.xc"
    path.write_text(EMPTY)
    startup = read_startup_file(path)
    edited_elsewhere = EMPTY + "\n// A separate edit.\n"
    path.write_text(edited_elsewhere)
    with pytest.raises(StartupFileError, match="changed on disk"):
        write_startup_file(startup, SW_XVF3620)
    assert path.read_text() == edited_elsewhere
    assert list(tmp_path.iterdir()) == [path]


def test_unbraced_conditional_write_cannot_be_edited():
    source = SW_XVF3620.replace("    handle_reg_write", "    if (enabled)\n        handle_reg_write", 1)
    with pytest.raises(StartupFileError, match="conditional"):
        parse_startup_file(source)


def test_unreadable_files(tmp_path):
    with pytest.raises(StartupFileError, match="Cannot read"):
        read_startup_file(tmp_path / "missing.xc")
    binary = tmp_path / "binary.xc"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(StartupFileError, match="UTF-8"):
        read_startup_file(binary)
