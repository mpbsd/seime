"""The "/" filter: plain words plus, in the attendance year grid, count
conditions such as ``faltas >= 3`` or ``presenças = 0``."""

from __future__ import annotations

import operator
import re
from dataclasses import dataclass

from .textutil import normalize_name

# Words (accent-free, upper case) -> key of the year totals.
COUNT_FIELDS = {
    "FALTA": "absent", "FALTAS": "absent", "ABSENT": "absent",
    "PRESENCA": "present", "PRESENCAS": "present", "PRESENT": "present",
    "JUSTIFICADA": "justified", "JUSTIFICADAS": "justified", "JUSTIFIED": "justified",
    "TARDIA": "late", "TARDIAS": "late", "LATE": "late",
}

OPERATORS = {
    "<=": operator.le, ">=": operator.ge, "!=": operator.ne, "==": operator.eq,
    "=": operator.eq, "<": operator.lt, ">": operator.gt,
}

_FIELD = "|".join(sorted(COUNT_FIELDS, key=len, reverse=True))
_OP = "<=|>=|!=|==|=|<|>"
_CONDITION = re.compile(rf"\b({_FIELD})\s*({_OP})\s*(\d+)\b")
# A condition still being typed at the end of the text ("faltas >", "faltas>=").
_PARTIAL = re.compile(rf"\b({_FIELD})\s*({_OP})\s*$")


@dataclass(frozen=True)
class Condition:
    field: str  # "absent", "present", "justified" or "late"
    op: str
    value: int

    def holds(self, totals: dict) -> bool:
        return OPERATORS[self.op](totals.get(self.field, 0), self.value)

    def __str__(self) -> str:
        names = {"absent": "faltas", "present": "presenças",
                 "justified": "justificadas", "late": "tardias"}
        return f"{names[self.field]} {'=' if self.op == '==' else self.op} {self.value}"


def parse(text: str) -> tuple[list[Condition], list[str]]:
    """Split a filter into count conditions and plain words (both normalized)."""
    norm = normalize_name(text)
    conditions = [Condition(COUNT_FIELDS[f], op, int(v)) for f, op, v in _CONDITION.findall(norm)]
    rest = _CONDITION.sub(" ", norm)
    rest = _PARTIAL.sub(" ", rest)
    words = [w for w in rest.split() if w not in OPERATORS]
    return conditions, words


def words_match(words: list[str], *fields) -> bool:
    """Every word appears in some field (accent and case insensitive)."""
    if not words:
        return True
    hay = " ".join(normalize_name(str(f)) for f in fields if f)
    return all(w in hay for w in words)
