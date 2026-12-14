# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Regenerate host_xvf_gui/data/xvf3620_registers.csv from a lib_afenext checkout.

Three lib_afenext files are combined:

* ``lib_afenext/api/afenext_control.h`` gives each register's name and ID.
* ``lib_afenext/src/afenext_control.xc`` is the firmware's register dispatch.
  A register is listed as readable or writable only if ``handle_reg_read()``
  or ``handle_reg_write()`` actually has a case for it, so the map describes
  what the device does rather than what a document says it should do.
* ``doc/control_table/control_registers_autogen.csv`` gives the module,
  unit, range and default. The GUI uses its own short descriptions below.

Usage::

    python tools/update_register_map.py --lib-afenext ../lib_afenext
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from host_xvf_gui.csource import find_function, mask_comments_and_literals  # noqa: E402
from host_xvf_gui.registers import parse_register_map  # noqa: E402

DEFAULT_OUTPUT = REPO_ROOT / "host_xvf_gui" / "data" / "xvf3620_registers.csv"
COLUMNS = ("Register ID", "Command name", "Module", "Access", "Unit", "Min", "Max", "Default", "Description", "Notes")

_DEFINE_RE = re.compile(
    r"^[ \t]*#define[ \t]+(AFENEXT_\w+)[ \t]+\(?[ \t]*(0[xX][0-9a-fA-F]+|\d+)[ \t]*\)?[ \t]*(?://.*)?$",
    re.MULTILINE,
)
_CASE_RE = re.compile(r"\bcase\b[^:]*?\b(AFENEXT_\w+)")
_FALLBACK_MODULES = ((0xF0, "Version"), (0xD0, "States"))

DESCRIPTIONS = {
    "AFENEXT_AEC_ON_OFF": "Switch acoustic echo cancellation on or off.",
    "AFENEXT_HIGHPASS_CUTOFF": "Cutoff of the AEC high-pass filter, which stays active when AEC is off.",
    "AFENEXT_ES_ON_OFF": "Switch residual echo suppression on or off. Use this with AEC enabled.",
    "AFENEXT_ES_STRENGTH": "Trade off stronger echo suppression against speech quality.",
    "AFENEXT_AGC_ON_OFF": "Switch automatic gain control on or off.",
    "AFENEXT_AGC_INIT_GAIN_DB": "AGC gain set during DSP initialization. The control interface can read this value.",
    "AFENEXT_AGC_DESIRED_LEVEL_DB": "Target speech level below full scale; enter 20 for -20 dBFS.",
    "AFENEXT_AGC_MIN_GAIN_DB": "Lower limit on the gain applied by AGC.",
    "AFENEXT_AGC_MAX_GAIN_DB": "Upper limit on the gain applied by AGC.",
    "AFENEXT_AGC_ADAPTION_SPEED": "Rate at which AGC adjusts the gain.",
    "AFENEXT_AGC_CURRENT_GAIN_DB": "Gain currently applied by AGC.",
    "AFENEXT_LOSS_ON_OFF": "Switch microphone attenuation based on talk state on or off.",
    "AFENEXT_LOSS_STRENGTH": "Adjust how readily the loss controller suppresses near-end speech.",
    "AFENEXT_LOSS_NEAR_BLOCKS": "Number of blocks to hold the near-end speech state after detection.",
    "AFENEXT_LOSS_FAR_BLOCKS": "Number of blocks to hold the far-end speech state after detection.",
    "AFENEXT_LOSS_NEAR_DB": "Microphone attenuation during near-end speech only.",
    "AFENEXT_LOSS_FAR_DB": "Microphone attenuation during far-end speech only.",
    "AFENEXT_LOSS_SILENCE_DB": "Microphone attenuation while neither end is speaking.",
    "AFENEXT_LOSS_DOUBLE_TALK_DB": "Microphone attenuation when both ends are speaking.",
    "AFENEXT_CURR_NEAR_COUNTER": "Current near-end speech hold counter.",
    "AFENEXT_CURR_FAR_COUNTER": "Current far-end speech hold counter.",
    "AFENEXT_CURR_LOSS_GAIN_DB": "Current loss-control attenuation.",
    "AFENEXT_BEAMFORMER_ON_OFF": "Switch adaptive beamforming on or off.",
    "AFENEXT_AI_DENOISING_ON_OFF": "Switch neural-network denoising on or off.",
    "AFENEXT_AI_DENOISING_LEVEL": "Maximum denoising level. Values above 12 dB may distort speech.",
}
NOTES = {
    "AFENEXT_HIGHPASS_CUTOFF": "Some firmware may acknowledge the write without applying it. Check the readback.",
    "AFENEXT_AGC_DESIRED_LEVEL_DB": "The target may be unreachable if the maximum gain is too low.",
    "AFENEXT_LOSS_STRENGTH": "This setting also affects voice activity detection and AGC.",
}


def parse_header(text: str) -> dict[str, int]:
    """Return {register name: ID} from afenext_control.h."""
    return {name: int(number, 0) for name, number in _DEFINE_RE.findall(text)}


def dispatched_registers(source: str, function: str) -> set[str]:
    """Return the register names that ``function`` has a ``case`` for."""
    masked = mask_comments_and_literals(source)
    found = find_function(masked, function)
    if found is None:
        raise SystemExit(f"error: {function}() not found in the register dispatch source")
    return set(_CASE_RE.findall(masked[found[2]:found[3]]))


def parse_documentation(text: str) -> dict[str, dict[str, str]]:
    """Return {register name: row} from the documentation CSV.

    That CSV is hard-wrapped for PDF layout, so whitespace is collapsed in the
    headings and in every cell.
    """
    rows = {}
    for row in csv.DictReader(io.StringIO(text)):
        tidy = {"".join(key.lower().split()): " ".join((value or "").split()) for key, value in row.items() if key}
        if tidy.get("commandname"):
            rows[tidy["commandname"]] = tidy
    return rows


def _plain(cell: str) -> str:
    """The documentation uses '-' to mean 'none'."""
    return "" if cell.strip() in ("-", "") else cell.strip()


def build_rows(header: dict[str, int], readable: set[str], writable: set[str],
               documentation: dict[str, dict[str, str]], version: str) -> tuple[list[dict[str, str]], list[str]]:
    rows = []
    notices = []
    for name, reg_id in sorted(header.items(), key=lambda item: item[1]):
        if name not in readable and name not in writable:
            notices.append(f"omitted {name} (0x{reg_id:02X}): the firmware neither reads nor writes it")
            continue
        if name not in readable:
            notices.append(f"omitted {name} (0x{reg_id:02X}): write-only registers are not supported")
            continue
        doc = documentation.get(name, {})
        is_writable = name in writable
        description = DESCRIPTIONS.get(name, name.removeprefix("AFENEXT_").replace("_", " ").capitalize())
        notes = NOTES.get(name, "")
        if "write" in doc.get("read/write", "").lower() and not is_writable:
            notices.append(f"{name} (0x{reg_id:02X}) is documented Read/Write but the firmware has no write handler: listed as Read")
            notes = (notes + " " if notes else "") + f"Cannot be written through the control interface in lib_afenext {version}."
        module = doc.get("module", "") or next((label for start, label in _FALLBACK_MODULES if reg_id >= start), "")
        rows.append({
            "Register ID": f"0x{reg_id:02X}",
            "Command name": name,
            "Module": module,
            "Access": "Read/Write" if is_writable else "Read",
            "Unit": _plain(doc.get("paramunit", "")),
            "Min": _plain(doc.get("paramminvalue", "")),
            "Max": _plain(doc.get("parammaxvalue", "")),
            "Default": _plain(doc.get("defaultvalue", "")) if is_writable else "",
            "Description": description,
            "Notes": notes,
        })
    for name in sorted(set(documentation) - set(header)):
        notices.append(f"{name} is documented but not defined in afenext_control.h")
    return rows, notices


def render(rows: list[dict[str, str]], version: str) -> str:
    out = io.StringIO()
    out.write("# XVF3620 control register map for host_xvf_gui\n")
    out.write("# Generated by: tools/update_register_map.py - do not edit by hand\n")
    out.write(f"# lib_afenext version: {version}\n")
    writer = csv.DictWriter(out, COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lib-afenext", required=True, type=Path, help="root of a lib_afenext checkout")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="CSV to write (default: %(default)s)")
    args = parser.parse_args(argv)

    root = args.lib_afenext
    sources = {
        "header": root / "lib_afenext" / "api" / "afenext_control.h",
        "dispatch": root / "lib_afenext" / "src" / "afenext_control.xc",
        "documentation": root / "doc" / "control_table" / "control_registers_autogen.csv",
        "build info": root / "lib_afenext" / "lib_build_info.cmake",
    }
    missing = [str(path) for path in sources.values() if not path.is_file()]
    if missing:
        parser.error("not a lib_afenext checkout; missing:\n  " + "\n  ".join(missing))
    def read(key: str) -> str:
        return sources[key].read_text(encoding="utf-8-sig")

    version_match = re.search(r"set\(\s*LIB_VERSION\s+\"?([0-9][\w.\-]*)", read("build info"))
    if version_match is None:
        parser.error(f"cannot find LIB_VERSION in {sources['build info']}")
    version = version_match.group(1)

    dispatch = read("dispatch")
    rows, notices = build_rows(
        parse_header(read("header")),
        dispatched_registers(dispatch, "handle_reg_read"),
        dispatched_registers(dispatch, "handle_reg_write"),
        parse_documentation(read("documentation")),
        version,
    )
    text = render(rows, version)
    parse_register_map(text, "generated register map")  # fail here, not in the GUI
    args.output.write_text(text, encoding="utf-8")

    for notice in notices:
        print(f"note: {notice}")
    writable = sum(row["Access"] == "Read/Write" for row in rows)
    print(f"Wrote {len(rows)} registers ({writable} writable) from lib_afenext {version} to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
