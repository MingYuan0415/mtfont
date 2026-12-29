"""Parse and format Unicode code point range strings."""

import re
from collections.abc import Iterable

_MAX_CODEPOINT = 0x10FFFF
_SURROGATE_START = 0xD800
_SURROGATE_END = 0xDFFF
_CODEPOINT_RE = re.compile(r"(?:[Uu]\+)?([0-9A-Fa-f]{1,6})")


def _parse_bound(text: str) -> int:
    match = _CODEPOINT_RE.fullmatch(text.strip())
    if match is None:
        raise ValueError(f"invalid code point: {text!r}")
    return int(match.group(1), 16)


def _validate_interval(start: int, end: int) -> None:
    if start > end:
        raise ValueError(f"inverted range: {start:X}-{end:X}")
    if start < 0 or start > _MAX_CODEPOINT or end > _MAX_CODEPOINT:
        raise ValueError("code point out of range")
    if start <= _SURROGATE_END and end >= _SURROGATE_START:
        raise ValueError("surrogate code point in range")


def _parse_token(token: str) -> tuple[int, int]:
    text = token.strip()
    if not text:
        raise ValueError("empty range token")
    if text.count("-") > 1:
        raise ValueError(f"invalid range: {token!r}")
    if "-" in text:
        left, right = text.split("-", 1)
        start = _parse_bound(left)
        end = _parse_bound(right)
    else:
        start = end = _parse_bound(text)
    _validate_interval(start, end)
    return start, end


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    intervals.sort()
    merged: list[tuple[int, int]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 1:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def parse_ranges(value: str) -> set[int]:
    """Parse a comma-separated code point list or range string."""
    intervals = [_parse_token(token) for token in value.split(",")]
    result: set[int] = set()
    for start, end in _merge_intervals(intervals):
        result.update(range(start, end + 1))
    return result


def _validate_codepoint(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"invalid code point: {value!r}")
    _validate_interval(value, value)
    return value


def _format_codepoint(value: int) -> str:
    return f"U+{value:04X}"


def format_ranges(values: Iterable[int]) -> str:
    """Format code points as sorted, deduplicated, merged U+ ranges."""
    points = sorted({_validate_codepoint(value) for value in values})
    if not points:
        return ""

    parts: list[str] = []
    start = previous = points[0]
    for point in points[1:]:
        if point == previous + 1:
            previous = point
            continue
        if start == previous:
            parts.append(_format_codepoint(start))
        else:
            parts.append(f"{_format_codepoint(start)}-{_format_codepoint(previous)}")
        start = previous = point
    if start == previous:
        parts.append(_format_codepoint(start))
    else:
        parts.append(f"{_format_codepoint(start)}-{_format_codepoint(previous)}")
    return ",".join(parts)
