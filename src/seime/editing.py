"""Editing records in $SEIME_EDITOR / $VISUAL / $EDITOR / vim.

Records are written to a temporary file as ``key: value`` lines (``#`` starts a
comment), the editor is run, and the file is parsed back.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from typing import Iterable

from .textutil import iso_to_br, parse_any_date


class EditError(ValueError):
    pass


def editor_command() -> list[str]:
    """$SEIME_EDITOR, else $VISUAL, else $EDITOR, else vim (vi, nano)."""
    for var in ("SEIME_EDITOR", "VISUAL", "EDITOR"):
        value = os.environ.get(var)
        if value:
            return shlex.split(value)
    for candidate in ("vim", "nvim", "vi", "nano"):
        if shutil.which(candidate):
            return [candidate]
    raise EditError("no editor found: set $SEIME_EDITOR, $VISUAL or $EDITOR")


def run_editor(text: str, suffix: str = ".txt") -> str:
    """Open *text* in the user's editor and return the edited text."""
    fd, path = tempfile.mkstemp(prefix="seime-", suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        subprocess.run([*editor_command(), path], check=False)
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    finally:
        os.unlink(path)


def parse_kv(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise EditError(f"line {n}: expected 'key: value', got {raw!r}")
        key, value = line.split(":", 1)
        out[key.strip().lower()] = value.strip()
    return out


def _yes(value: str) -> int:
    v = value.strip().lower()
    if v in {"1", "y", "yes", "s", "sim", "true", "x"}:
        return 1
    if v in {"0", "n", "no", "nao", "não", "false", ""}:
        return 0
    raise EditError(f"expected yes/no, got {value!r}")


# ------------------------------------------------------------------ employees

EMPLOYEE_TEMPLATE = [
    ("matricula", "Matrícula (empty for people outside the staff report)"),
    ("name", "Nome"),
    ("birth_date", "Data de nascimento (dd/mm/aaaa)"),
    ("admission_date", "Data de admissão (dd/mm/aaaa)"),
    ("separation_date", "Data de desligamento (dd/mm/aaaa)"),
    ("cargo", None),
    ("categoria", None),
    ("escolaridade", None),
    ("localizacao", None),
    ("regime", "Regime jurídico"),
    ("situacao", None),
    ("unit", "Unidade"),
    ("member", "Member of the council — counted as absent when missing (yes/no)"),
    ("active", "Listed in the latest staff report (yes/no)"),
    ("notes", None),
]
_DATES = {"birth_date", "admission_date", "separation_date", "inactive_since"}
_BOOLS = {"member", "active"}


def render_employee(emp: dict | None) -> str:
    emp = dict(emp or {})
    lines = ["# Edit the employee and save. Lines starting with # are ignored.",
             "# Empty the 'name' line to cancel.", ""]
    for key, help_ in EMPLOYEE_TEMPLATE:
        value = emp.get(key)
        if key in _DATES:
            value = iso_to_br(value)
        elif key in _BOOLS:
            value = "yes" if (value if value is not None else 1) else "no"
        if help_:
            lines.append(f"# {help_}")
        lines.append(f"{key}: {'' if value is None else value}")
    return "\n".join(lines) + "\n"


def parse_employee(text: str) -> dict | None:
    """Return the edited fields, or ``None`` if the user cancelled."""
    kv = parse_kv(text)
    if not kv.get("name"):
        return None
    known = {k for k, _ in EMPLOYEE_TEMPLATE}
    unknown = set(kv) - known
    if unknown:
        raise EditError("unknown field(s): " + ", ".join(sorted(unknown)))
    out: dict = {}
    for key, value in kv.items():
        if key in _DATES:
            try:
                out[key] = parse_any_date(value)
            except ValueError as exc:
                raise EditError(f"{key}: {exc}") from exc
        elif key in _BOOLS:
            out[key] = _yes(value)
        else:
            out[key] = value
    if out.get("matricula") == "":
        out["matricula"] = None
    return out


# ---------------------------------------------------------------- meetings

def render_meeting(m: dict) -> str:
    return (
        "# Edit the meeting and save. Lines starting with # are ignored.\n"
        f"council: {m.get('council') or ''}\n"
        "# session number (empty if none)\n"
        f"number: {m.get('number') or ''}\n"
        f"year: {m.get('year') or ''}\n"
        "# ordinária / extraordinária\n"
        f"session_type: {m.get('session_type') or ''}\n"
        "# dd/mm/aaaa\n"
        f"date: {iso_to_br(m.get('date'))}\n"
        f"process: {m.get('process') or ''}\n"
        "# yes: members who did not sign are counted as absent\n"
        f"count_absences: {'yes' if m.get('track_absences', 1) else 'no'}\n"
        f"notes: {m.get('notes') or ''}\n"
    )


def parse_meeting(text: str) -> dict:
    kv = parse_kv(text)
    out: dict = {}
    for key, value in kv.items():
        if key == "count_absences":
            out["track_absences"] = _yes(value)
        elif key == "number" and not value:
            out[key] = None  # a meeting without a session number
        elif key in {"number", "year"}:
            try:
                out[key] = int(value)
            except ValueError as exc:
                raise EditError(f"{key} must be a number") from exc
        elif key == "date":
            try:
                out[key] = parse_any_date(value)
            except ValueError as exc:
                raise EditError(str(exc)) from exc
        elif key in {"council", "session_type", "process", "notes"}:
            out[key] = value
        else:
            raise EditError(f"unknown field {key!r}")
    return out


# --------------------------------------------------------------- justification

def render_justification(person: str, meeting: str, codes: Iterable[tuple[str, str]],
                         code: str = "", note: str = "") -> str:
    lines = [f"# Justification for {person}", f"# {meeting}",
             "# Leave 'code' empty to remove the justification.", "#",
             "# Codes:"]
    lines += [f"#   {c:<6} {d}" for c, d in codes]
    lines += ["", f"code: {code}", f"note: {note}", ""]
    return "\n".join(lines)


def parse_justification(text: str) -> tuple[str, str]:
    kv = parse_kv(text)
    return kv.get("code", "").upper(), kv.get("note", "")


# ---------------------------------------------------------- late signatures

def render_review(person: str, meeting: str, signed: str, late_code: str,
                  codes: Iterable[tuple[str, str]], decision: str = "", note: str = "") -> str:
    lines = [f"# Late signature of {person}", f"# {meeting}", f"# Signed on {signed}", "#",
             f"#   {late_code:<6} keep as late signature (counted apart)",
             "#   P      accept as present",
             "#   F      count as absent",
             "#   or a justification code (counts as justified absence):"]
    lines += [f"#   {c:<6} {d}" for c, d in codes if c != late_code]
    lines += ["", f"code: {decision or late_code}", f"note: {note}", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- settings

def render_settings(grace: str, quorum: str = "50%+1") -> str:
    return (
        "# SEIME settings (stored in this database)\n"
        "#\n"
        "# Grace period for signatures: how long after the END of the meeting day a\n"
        "# signature still counts as on time. Later ones get the late code (TAR).\n"
        "#   0      only signatures made on the day of the meeting (default)\n"
        "#   12h    until noon of the next day\n"
        "#   1d     until the end of the next day (also: 36h, 1d12h, ...)\n"
        f"grace: {grace}\n"
        "\n"
        "# Quorum: signatures needed for a meeting to be valid, counted over the\n"
        "# members expected at the meeting; only on-time 'voz e voto' signatures of\n"
        "# those members count.\n"
        "#   50%+1  half of the members (rounded down) plus one (default)\n"
        "#   60%    60% of the members, rounded up;  2/3  two thirds, rounded up\n"
        "#   40     a fixed number of signatures\n"
        f"quorum: {quorum}\n"
    )


def parse_settings(text: str) -> dict:
    from .db import parse_grace

    kv = parse_kv(text)
    from .db import DEFAULT_QUORUM, quorum_required

    unknown = set(kv) - {"grace", "quorum"}
    if unknown:
        raise EditError("unknown setting(s): " + ", ".join(sorted(unknown)))
    quorum = kv.get("quorum", "").replace(" ", "") or DEFAULT_QUORUM
    try:
        quorum_required(quorum, 10)
        return {"grace_hours": parse_grace(kv.get("grace", "0")), "quorum": quorum}
    except ValueError as exc:
        raise EditError(str(exc)) from exc


# ---------------------------------------------------------------- codes

def render_codes(codes: Iterable[tuple[str, str]]) -> str:
    lines = [
        "# Justification codes: one per line, CODE followed by its description.",
        "# To rename a code that is already in use, write OLD>NEW description.",
        "# Codes in use cannot be deleted.",
        "",
    ]
    lines += [f"{c:<8}{d}" for c, d in codes]
    return "\n".join(lines) + "\n"


def parse_codes(text: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return (codes, renames)."""
    codes: list[tuple[str, str]] = []
    renames: list[tuple[str, str]] = []
    seen: set[str] = set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        head, _, desc = line.partition(" ")
        head = head.strip()
        if ">" in head:
            old, new = (s.strip().upper() for s in head.split(">", 1))
            renames.append((old, new))
            head = new
        code = head.upper()
        if not code.replace("_", "").replace("-", "").isalnum():
            raise EditError(f"line {n}: invalid code {head!r}")
        if code in seen:
            raise EditError(f"line {n}: code {code} repeated")
        seen.add(code)
        codes.append((code, desc.strip()))
    return codes, renames
