"""Small text helpers shared by the parsers and the database layer."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

_DATE_BR = re.compile(r"^\s*(\d{2})/(\d{2})/(\d{4})\s*$")


def normalize_name(name: str) -> str:
    """Accent-free, upper-case, single-spaced form used to match people.

    >>> normalize_name("  Geci José  Pereira da Silva ")
    'GECI JOSE PEREIRA DA SILVA'
    """
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(ascii_.upper().split())


def squash(text: str | None) -> str:
    """Join a wrapped table cell into one line."""
    return " ".join((text or "").split())


def br_to_iso(value: str | None) -> str | None:
    """Convert ``dd/mm/yyyy`` to ISO ``yyyy-mm-dd``; ``None`` if empty/invalid."""
    if not value:
        return None
    m = _DATE_BR.match(value)
    if not m:
        return None
    d, mth, y = (int(g) for g in m.groups())
    try:
        return date(y, mth, d).isoformat()
    except ValueError:
        return None


def iso_to_br(value: str | None) -> str:
    """Convert ISO ``yyyy-mm-dd`` (optionally with a time) to ``dd/mm/yyyy``."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime("%d/%m/%Y")
    except ValueError:
        return value


def parse_any_date(value: str | None) -> str | None:
    """Accept ``dd/mm/yyyy`` or ISO and return ISO (used when reading edits)."""
    value = (value or "").strip()
    if not value:
        return None
    iso = br_to_iso(value)
    if iso:
        return iso
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError(f"invalid date: {value!r} (use dd/mm/yyyy)") from exc
