# Copyright 2026 XMOS LIMITED.
# This Software is subject to the terms of the XMOS Public Licence: Version 1.
"""Just enough C/XC source handling to find a function body reliably.

This is not a parser. It blanks out comments and literals so that braces and
calls inside them are never mistaken for code, then matches brackets.
"""

from __future__ import annotations

import re


def mask_comments_and_literals(text: str) -> str:
    """Return ``text`` with comments and string/char literals replaced by spaces.

    The result has the same length and the same line breaks as ``text``, so an
    offset or line number found in the masked text applies to the original.
    """
    out = list(text)
    i = 0
    length = len(text)

    def blank(start: int, end: int) -> None:
        for index in range(start, min(end, length)):
            if text[index] not in "\r\n":
                out[index] = " "

    while i < length:
        pair = text[i:i + 2]
        char = text[i]
        if pair == "//":
            end = i
            while end < length and text[end] not in "\r\n":
                end += 1
            blank(i, end)
            i = end
        elif pair == "/*":
            end = text.find("*/", i + 2)
            end = length if end < 0 else end + 2
            blank(i, end)
            i = end
        elif char in "\"'":
            end = i + 1
            while end < length and text[end] != char and text[end] not in "\r\n":
                end += 2 if text[end] == "\\" else 1
            end = min(end + 1, length)
            blank(i, end)
            i = end
        else:
            i += 1
    return "".join(out)


def _matching(masked: str, start: int, opener: str, closer: str) -> int:
    """Return the offset of the bracket closing the one at ``start``, or -1."""
    depth = 0
    for index in range(start, len(masked)):
        if masked[index] == opener:
            depth += 1
        elif masked[index] == closer:
            depth -= 1
            if depth == 0:
                return index
    return -1


def find_function(masked: str, name: str) -> tuple[int, int, int, int] | None:
    """Locate the definition of function ``name`` in masked source.

    Returns ``(params_start, params_end, body_start, body_end)`` where the
    params offsets are those of the parentheses and the body offsets are those
    of the braces. Declarations and calls (no body) are skipped.
    """
    for match in re.finditer(rf"\b{re.escape(name)}\s*\(", masked):
        params_start = match.end() - 1
        params_end = _matching(masked, params_start, "(", ")")
        if params_end < 0:
            continue
        body_start = params_end + 1
        while body_start < len(masked) and masked[body_start].isspace():
            body_start += 1
        if body_start >= len(masked) or masked[body_start] != "{":
            continue
        body_end = _matching(masked, body_start, "{", "}")
        if body_end < 0:
            continue
        return params_start, params_end, body_start, body_end
    return None
