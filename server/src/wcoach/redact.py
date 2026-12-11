"""Swap configured real names for placeholders before text leaves the house, and back."""
from __future__ import annotations

import re


def _pattern(name: str) -> re.Pattern[str]:
    # Word boundaries on both sides so "Ali" never matches inside "Alice" or "Australia".
    return re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.IGNORECASE)


def redact(text: str, names: dict[str, str]) -> tuple[str, dict[str, str]]:
    """Return the redacted text and a placeholder -> original mapping for restore().
    Longer names go first so "Sample Primary School" wins over a shorter overlapping name."""
    mapping: dict[str, str] = {}
    out = text
    for name in sorted(names, key=len, reverse=True):
        placeholder = names[name]
        pat = _pattern(name)

        def swap(m: re.Match[str], placeholder: str = placeholder) -> str:
            mapping.setdefault(placeholder, m.group(0))
            return placeholder

        out = pat.sub(swap, out)
    return out, mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    for placeholder, original in mapping.items():
        text = text.replace(placeholder, original)
    return text


def restore_obj(obj: object, mapping: dict[str, str]) -> object:
    """restore() applied to every string inside a decoded JSON value."""
    if not mapping:
        return obj
    if isinstance(obj, str):
        return restore(obj, mapping)
    if isinstance(obj, list):
        return [restore_obj(v, mapping) for v in obj]
    if isinstance(obj, dict):
        return {k: restore_obj(v, mapping) for k, v in obj.items()}
    return obj
