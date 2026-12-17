"""SQLite storage."""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

from .parsers import RIGHT_VOICE, RIGHT_VOTE, AttendanceList, EmployeeReport
from .textutil import iso_to_br, normalize_name

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- People: employees from the staff report and "external" signers
-- (students, people from other units) who have no matrícula.
CREATE TABLE IF NOT EXISTS employees (
    id              INTEGER PRIMARY KEY,
    matricula       TEXT UNIQUE,
    name            TEXT NOT NULL,
    name_norm       TEXT NOT NULL,
    birth_date      TEXT,
    admission_date  TEXT,
    separation_date TEXT,
    cargo           TEXT DEFAULT '',
    categoria       TEXT DEFAULT '',
    escolaridade    TEXT DEFAULT '',
    localizacao     TEXT DEFAULT '',
    regime          TEXT DEFAULT '',
    situacao        TEXT DEFAULT '',
    unit            TEXT DEFAULT '',
    member          INTEGER NOT NULL DEFAULT 1,   -- expected at meetings
    active          INTEGER NOT NULL DEFAULT 1,   -- present in the latest report
    inactive_since  TEXT,
    notes           TEXT DEFAULT '',
    updated_at      TEXT,
    alias_norm      TEXT          -- other name used for matching (e.g. civil name)
);
CREATE INDEX IF NOT EXISTS employees_name_norm ON employees(name_norm);

-- A meeting is identified by its SEI process first; the session number is
-- not unique (documents sometimes repeat a number by mistake).
CREATE TABLE IF NOT EXISTS meetings (
    id             INTEGER PRIMARY KEY,
    council        TEXT NOT NULL DEFAULT '',
    number         INTEGER,
    year           INTEGER NOT NULL,
    session_type   TEXT DEFAULT '',
    date           TEXT,
    process        TEXT,
    track_absences INTEGER NOT NULL DEFAULT 1,
    notes          TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS meetings_key ON meetings(council, year, number);
CREATE INDEX IF NOT EXISTS meetings_process ON meetings(process);

CREATE TABLE IF NOT EXISTS documents (
    sei          TEXT PRIMARY KEY,
    meeting_id   INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    right_kind   TEXT NOT NULL,
    path         TEXT,
    signatures   INTEGER,
    imported_at  TEXT,
    process      TEXT,
    stated_number INTEGER
);

-- Every signature exactly as printed in the documents (audit trail).
CREATE TABLE IF NOT EXISTS signatures (
    id          INTEGER PRIMARY KEY,
    sei         TEXT NOT NULL REFERENCES documents(sei) ON DELETE CASCADE,
    meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    employee_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
    name        TEXT NOT NULL,
    role        TEXT DEFAULT '',
    signed_at   TEXT,
    right_kind  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS signatures_meeting ON signatures(meeting_id);

CREATE TABLE IF NOT EXISTS attendance (
    meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    right_kind  TEXT NOT NULL,
    role        TEXT DEFAULT '',
    signed_at   TEXT,
    sei         TEXT,
    PRIMARY KEY (meeting_id, employee_id)
);

CREATE TABLE IF NOT EXISTS codes (
    code        TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT ''
);

-- Decisions about late signatures (signed on a day after the meeting).
-- No row: the signature counts as the late code (TAR). decision is 'P'
-- (accept as present), 'F' (count as absent) or a justification code.
-- Kept apart from `attendance` so re-importing a PDF keeps the decisions.
CREATE TABLE IF NOT EXISTS reviews (
    meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    decision    TEXT NOT NULL,
    note        TEXT DEFAULT '',
    PRIMARY KEY (meeting_id, employee_id)
);

CREATE TABLE IF NOT EXISTS justifications (
    meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    code        TEXT NOT NULL REFERENCES codes(code) ON UPDATE CASCADE,
    note        TEXT DEFAULT '',
    PRIMARY KEY (meeting_id, employee_id)
);
"""

LATE_CODE = "TAR"
DEFAULT_GRACE_HOURS = 0  # on time = signed on the day of the meeting


def parse_grace(text: str) -> int:
    """Grace period in hours from '0', '12h', '1d', '1d12h', '36' (hours)."""
    t = text.strip().lower().replace(" ", "")
    if not t:
        return DEFAULT_GRACE_HOURS
    if t.isdigit():
        return int(t)
    m = re.fullmatch(r"(?:(\d+)d)?(?:(\d+)h)?", t)
    if not m or not any(m.groups()):
        raise ValueError(f"invalid grace period {text!r} (examples: 0, 12h, 1d, 1d12h)")
    return int(m.group(1) or 0) * 24 + int(m.group(2) or 0)


DEFAULT_QUORUM = "50%+1"


def quorum_required(rule: str, base: int) -> int:
    """Signatures needed for *base* members under *rule*.

    Rules: "50%+1" (half, rounded down, plus one: a majority), "60%"
    (rounded up), "2/3" (rounded up), or a fixed number such as "40".
    """
    import math

    r = rule.strip().replace(" ", "")
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)%(?:\+(\d+))?", r)
    if m:
        pct = float(m.group(1).replace(",", "."))
        if m.group(2) is not None:
            return math.floor(base * pct / 100) + int(m.group(2))
        return math.ceil(base * pct / 100)
    m = re.fullmatch(r"(\d+)/(\d+)", r)
    if m and int(m.group(2)):
        return math.ceil(base * int(m.group(1)) / int(m.group(2)))
    if r.isdigit():
        return int(r)
    raise ValueError(f"invalid quorum rule {rule!r} (examples: 50%+1, 60%, 2/3, 40)")


def format_grace(hours: int) -> str:
    if hours == 0:
        return "0"
    d, h = divmod(hours, 24)
    return (f"{d}d" if d else "") + (f"{h}h" if h else "")
LATE_DESCRIPTION = "Assinatura tardia (lista assinada depois do dia da reunião)"

DEFAULT_CODES = [
    ("FER", "Férias"),
    ("LIC", "Licença (saúde, maternidade, paternidade, etc.)"),
    ("AFA", "Afastamento (capacitação, pós-graduação, pós-doutorado)"),
    ("SER", "Em serviço / representação institucional"),
    ("AUL", "Aula ou atividade acadêmica no horário"),
    ("BAN", "Banca, congresso ou evento científico"),
    ("OUT", "Outro motivo (ver observação)"),
]

EMPLOYEE_FIELDS = [
    "matricula", "name", "birth_date", "admission_date", "separation_date",
    "cargo", "categoria", "escolaridade", "localizacao", "regime", "situacao",
    "unit", "member", "active", "inactive_since", "notes",
]

# Attendance status symbols
PRESENT = "P"        # signed the "voz e voto" list
PRESENT_VOICE = "V"  # signed the "apenas voz" list
ABSENT = "F"         # falta (absent, not justified)
NOT_EXPECTED = ""    # not a member at that date


def default_db_path() -> Path:
    env = os.environ.get("SEIME_DB")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(Path.home(), ".local", "share")
    return Path(base) / "seime" / "seime.db"


@dataclass
class ImportResult:
    added: int = 0
    updated: int = 0
    deactivated: int = 0
    merged_external: int = 0
    linked: int = 0
    external: int = 0
    late: int = 0
    meeting: str = ""
    warnings: list[str] | None = None

    def summary(self) -> str:
        parts = []
        if self.meeting:
            parts.append(self.meeting)
        for label, n in (("added", self.added), ("updated", self.updated),
                         ("deactivated", self.deactivated),
                         ("external merged", self.merged_external),
                         ("present", self.linked), ("external signers", self.external),
                         ("signed on another day", self.late)):
            if n:
                parts.append(f"{n} {label}")
        return ", ".join(parts) or "nothing to do"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self._migrate()
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            if not self.conn.execute("SELECT 1 FROM codes LIMIT 1").fetchone():
                self.conn.executemany("INSERT INTO codes VALUES (?, ?)", DEFAULT_CODES)
            # The late-signature code always exists (it can be renamed, not removed).
            self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('late_code', ?)",
                              (LATE_CODE,))
            self.conn.execute("INSERT OR IGNORE INTO codes VALUES (?, ?)",
                              (self.late_code, LATE_DESCRIPTION))

    def close(self) -> None:
        self.conn.close()

    @property
    def grace_hours(self) -> int:
        """How long after the end of the meeting day a signature is still on time."""
        row = self.conn.execute("SELECT value FROM meta WHERE key='grace_hours'").fetchone()
        return int(row[0]) if row else DEFAULT_GRACE_HOURS

    def set_grace_hours(self, hours: int) -> None:
        if hours < 0:
            raise ValueError("the grace period cannot be negative")
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('grace_hours', ?)", (str(hours),))

    @property
    def quorum_rule(self) -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key='quorum'").fetchone()
        return row[0] if row else DEFAULT_QUORUM

    def set_quorum_rule(self, rule: str) -> None:
        rule = rule.strip().replace(" ", "") or DEFAULT_QUORUM
        quorum_required(rule, 10)  # validate
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('quorum', ?)", (rule,))

    def quorum(self, meeting_id: int) -> dict | None:
        """Quorum of a meeting, or None if absences are not counted for it.

        base: employees expected at the meeting (members on that date);
        signed: those of them who signed the voz e voto list on time (late
        signatures never count, even if accepted); others: on-time voz e voto
        signatures that do not count (externals, non-members).
        """
        m = self.meeting(meeting_id)
        if m is None or not m["track_absences"]:
            return None
        base_ids = {e["id"] for e in self.conn.execute("SELECT * FROM employees")
                    if self._expected(e, m)}
        signed = others = 0
        for a in self.conn.execute(
                "SELECT employee_id, signed_at FROM attendance WHERE meeting_id=? AND right_kind=?",
                (meeting_id, RIGHT_VOTE)):
            if self.is_late(a["signed_at"], m["date"]):
                continue
            if a["employee_id"] in base_ids:
                signed += 1
            else:
                others += 1
        required = quorum_required(self.quorum_rule, len(base_ids))
        return dict(base=len(base_ids), required=required, signed=signed, others=others,
                    ok=signed >= required, rule=self.quorum_rule)

    def deadline(self, meeting_date: str) -> datetime:
        """Last moment a signature counts as on time."""
        return (datetime.fromisoformat(meeting_date) + timedelta(days=1, hours=self.grace_hours)
                - timedelta(minutes=1))

    @property
    def late_code(self) -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key='late_code'").fetchone()
        return row[0] if row else LATE_CODE

    def _migrate(self) -> None:
        """Upgrade databases created by older versions."""
        c = self.conn
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone():
            return  # new database
        cols = {r[1] for r in c.execute("PRAGMA table_info(meetings)")}
        if "track_absences" not in cols:
            # v1 -> v2: drop UNIQUE(council, number, year), number may be NULL.
            c.execute("PRAGMA foreign_keys = OFF")
            # SQLite's recommended procedure: build the new table, copy, drop the
            # old one and rename the new one, so foreign keys in other tables keep
            # pointing at "meetings".
            with c:
                c.execute("DROP TABLE IF EXISTS meetings_v2")
                c.execute("""CREATE TABLE meetings_v2 (
                    id INTEGER PRIMARY KEY, council TEXT NOT NULL DEFAULT '', number INTEGER,
                    year INTEGER NOT NULL, session_type TEXT DEFAULT '', date TEXT,
                    process TEXT, track_absences INTEGER NOT NULL DEFAULT 1,
                    notes TEXT DEFAULT '')""")
                c.execute("""INSERT INTO meetings_v2 (id, council, number, year, session_type,
                             date, process, notes)
                             SELECT id, council, number, year, session_type, date, process, notes
                             FROM meetings""")
                c.execute("DROP TABLE meetings")
                c.execute("ALTER TABLE meetings_v2 RENAME TO meetings")
                bad = c.execute("PRAGMA foreign_key_check").fetchall()
                if bad:
                    raise RuntimeError(f"database upgrade failed: {bad[:3]}")
        ecols = {r[1] for r in c.execute("PRAGMA table_info(employees)")}
        if ecols and "alias_norm" not in ecols:
            with c:
                c.execute("ALTER TABLE employees ADD COLUMN alias_norm TEXT")
        dcols = {r[1] for r in c.execute("PRAGMA table_info(documents)")}
        with c:
            if "process" not in dcols:
                c.execute("ALTER TABLE documents ADD COLUMN process TEXT")
            if "stated_number" not in dcols:
                c.execute("ALTER TABLE documents ADD COLUMN stated_number INTEGER")

    # ------------------------------------------------------------------ people

    def employees(self, include_external: bool = True, include_inactive: bool = True,
                  search: str = "") -> list[sqlite3.Row]:
        sql = "SELECT * FROM employees WHERE 1=1"
        args: list = []
        if not include_external:
            sql += " AND matricula IS NOT NULL"
        if not include_inactive:
            sql += " AND active = 1"
        if search:
            sql += " AND (name_norm LIKE ? OR matricula LIKE ? OR cargo LIKE ? OR categoria LIKE ?)"
            s = f"%{normalize_name(search)}%"
            args += [s, f"%{search}%", f"%{search}%", f"%{search}%"]
        sql += " ORDER BY name_norm"
        return self.conn.execute(sql, args).fetchall()

    def employee(self, emp_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM employees WHERE id=?", (emp_id,)).fetchone()

    def save_employee(self, data: dict, emp_id: int | None = None) -> int:
        data = {k: v for k, v in data.items() if k in EMPLOYEE_FIELDS}
        if "name" in data:
            data["name_norm"] = normalize_name(data["name"])
        if data.get("matricula") == "":
            data["matricula"] = None
        data["updated_at"] = _now()
        with self.conn:
            if emp_id is None:
                cols = ", ".join(data)
                qs = ", ".join("?" * len(data))
                cur = self.conn.execute(f"INSERT INTO employees ({cols}) VALUES ({qs})",
                                        list(data.values()))
                return int(cur.lastrowid)
            sets = ", ".join(f"{k}=?" for k in data)
            self.conn.execute(f"UPDATE employees SET {sets} WHERE id=?",
                              [*data.values(), emp_id])
            return emp_id

    def delete_employee(self, emp_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM employees WHERE id=?", (emp_id,))

    def toggle_member(self, emp_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE employees SET member = 1 - member WHERE id=?", (emp_id,))

    def find_person(self, name: str, other_name: str = "") -> sqlite3.Row | None:
        """Find a person by name (accent/case insensitive). Employees first.

        *other_name* (e.g. the civil name of someone signing with a social
        name) is tried too, against both the name and the stored alias.
        """
        keys = [normalize_name(n) for n in (name, other_name) if n]
        for key in keys:
            row = self.conn.execute(
                "SELECT * FROM employees WHERE name_norm=? OR alias_norm=? "
                "ORDER BY matricula IS NULL, name_norm=? DESC LIMIT 1",
                (key, key, key)).fetchone()
            if row:
                return row
        return None

    def import_employees(self, report: EmployeeReport, deactivate_missing: bool = True) -> ImportResult:
        res = ImportResult(warnings=list(report.warnings))
        seen: set[str] = set()
        with self.conn:
            for rec in report.employees:
                seen.add(rec.matricula)
                fields = {k: getattr(rec, k) for k in (
                    "matricula", "name", "birth_date", "admission_date", "separation_date",
                    "cargo", "categoria", "escolaridade", "localizacao", "regime",
                    "situacao", "unit")}
                fields["name_norm"] = normalize_name(rec.name)
                fields["active"] = 1
                fields["inactive_since"] = None
                fields["updated_at"] = _now()
                row = self.conn.execute("SELECT id FROM employees WHERE matricula=?",
                                        (rec.matricula,)).fetchone()
                if row is None:
                    # An external signer with the same name becomes this employee.
                    row = self.conn.execute(
                        "SELECT id FROM employees WHERE matricula IS NULL "
                        "AND (name_norm=? OR alias_norm=?)",
                        (fields["name_norm"], fields["name_norm"])).fetchone()
                    if row is not None:
                        res.merged_external += 1
                if row is None:
                    # Temporary contracts (substitutos) are not council members
                    # by default; toggle with "m" in the TUI.
                    fields["member"] = 0 if "TEMPOR" in normalize_name(rec.regime) else 1
                    cols = ", ".join(fields)
                    self.conn.execute(
                        f"INSERT INTO employees ({cols}) VALUES ({', '.join('?' * len(fields))})",
                        list(fields.values()))
                    res.added += 1
                else:
                    current = self.conn.execute("SELECT name, alias_norm FROM employees WHERE id=?",
                                                (row["id"],)).fetchone()
                    if current["alias_norm"] and current["alias_norm"] == fields["name_norm"]:
                        # The report has the civil name; keep showing the social name.
                        fields.pop("name")
                        fields.pop("name_norm")
                    sets = ", ".join(f"{k}=?" for k in fields)
                    self.conn.execute(f"UPDATE employees SET {sets} WHERE id=?",
                                      [*fields.values(), row["id"]])
                    res.updated += 1
            if deactivate_missing and report.unit:
                when = report.issued or _now()[:10]
                params = [when, report.unit, *seen]
                marks = ", ".join("?" * len(seen)) or "''"
                cur = self.conn.execute(
                    f"UPDATE employees SET active=0, inactive_since=? "
                    f"WHERE unit=? AND active=1 AND matricula IS NOT NULL "
                    f"AND matricula NOT IN ({marks})", params)
                res.deactivated = cur.rowcount
        return res

    # ---------------------------------------------------------------- meetings

    def meetings(self, year: int | None = None, council: str | None = None) -> list[sqlite3.Row]:
        """Meetings, most recent first."""
        sql = """
            SELECT m.*,
              (SELECT COUNT(*) FROM attendance a WHERE a.meeting_id=m.id) AS present,
              (SELECT COUNT(*) FROM justifications j WHERE j.meeting_id=m.id) AS justified
            FROM meetings m WHERE 1=1"""
        args: list = []
        if year is not None:
            sql += " AND m.year=?"
            args.append(year)
        if council is not None:
            sql += " AND m.council=?"
            args.append(council)
        sql += " ORDER BY m.year DESC, COALESCE(m.date, '') DESC, m.number DESC"
        return self.conn.execute(sql, args).fetchall()

    def councils(self, year: int) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT council FROM meetings WHERE year=? GROUP BY council "
            "ORDER BY MIN(track_absences) DESC, council", (year,))]

    def signatures(self, meeting_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM signatures WHERE meeting_id=? ORDER BY signed_at", (meeting_id,)).fetchall()

    def years(self) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT year FROM meetings ORDER BY year DESC")]

    def meeting(self, meeting_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()

    def save_meeting(self, meeting_id: int, data: dict) -> None:
        allowed = {"council", "number", "year", "session_type", "date", "process", "notes",
                   "track_absences"}
        data = {k: v for k, v in data.items() if k in allowed}
        with self.conn:
            sets = ", ".join(f"{k}=?" for k in data)
            self.conn.execute(f"UPDATE meetings SET {sets} WHERE id=?", [*data.values(), meeting_id])

    def delete_meeting(self, meeting_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))

    def documents(self, meeting_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM documents WHERE meeting_id=? ORDER BY right_kind DESC",
                                 (meeting_id,)).fetchall()

    def _find_meeting(self, lst: AttendanceList, res: ImportResult) -> int | None:
        """The meeting a list belongs to, or None if it needs a new one.

        1. A meeting with the same SEI process is the same meeting (the voz e
           voto and apenas voz lists of a session share their process).
        2. Otherwise a meeting of the same council with the same number/year,
           unless it clearly is another meeting: a different process, or dates
           more than 3 days apart. Documents sometimes repeat a session number
           by mistake; then the list becomes a separate meeting and a warning
           asks the user to check the number.
        3. Lists without a session number match by council and date.
        """
        c = self.conn
        if lst.process:
            row = c.execute("SELECT * FROM meetings WHERE process=? AND council=?",
                            (lst.process, lst.council)).fetchone()
            if row:
                return row["id"]
        if lst.number is None:
            if not lst.date:
                return None
            row = c.execute("SELECT * FROM meetings WHERE council=? AND number IS NULL AND date=?",
                            (lst.council, lst.date)).fetchone()
            return row["id"] if row else None
        candidates = c.execute("SELECT * FROM meetings WHERE council=? AND number=? AND year=?",
                               (lst.council, lst.number, lst.year)).fetchall()
        for m in candidates:
            if lst.process and m["process"] and lst.process != m["process"]:
                continue
            if lst.date and m["date"] and abs(
                    (date.fromisoformat(lst.date) - date.fromisoformat(m["date"])).days) > 3:
                continue
            return m["id"]
        for m in candidates:
            res.warnings.append(
                f"meeting {lst.number}/{lst.year} already exists (process {m['process'] or '?'}, "
                f"{iso_to_br(m['date'])}) but this document has process {lst.process or '?'} "
                f"and was signed on {iso_to_br(lst.date)}: imported as a SEPARATE meeting — "
                f"check its number (press e on it)")
        return None

    def import_attendance(self, lst: AttendanceList, path: str | None = None) -> ImportResult:
        res = ImportResult(warnings=list(lst.warnings))
        sei = lst.sei or f"{lst.process or lst.council}-{lst.number}-{lst.year}-{lst.right}"
        with self.conn:
            # Re-importing a document replaces what it contributed before.
            old = self.conn.execute("SELECT meeting_id FROM documents WHERE sei=?", (sei,)).fetchone()
            self.conn.execute("DELETE FROM attendance WHERE sei=?", (sei,))
            self.conn.execute("DELETE FROM signatures WHERE sei=?", (sei,))
            self.conn.execute("DELETE FROM documents WHERE sei=?", (sei,))

            meeting_id = self._find_meeting(lst, res)
            if meeting_id is None:
                cur = self.conn.execute(
                    "INSERT INTO meetings (council, number, year, session_type, date, process,"
                    " track_absences) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (lst.council, lst.number, lst.year or int((lst.date or _now())[:4]),
                     lst.session_type, lst.date, lst.process, int(lst.track_absences)))
                meeting_id = int(cur.lastrowid)
            else:
                m = self.meeting(meeting_id)
                updates = {}
                # The voz e voto list (the one with signatures) sets the date.
                if lst.date and (not m["date"] or (lst.right == RIGHT_VOTE and lst.signatures)):
                    updates["date"] = lst.date
                if lst.process and not m["process"]:
                    updates["process"] = lst.process
                if lst.session_type and lst.session_type != m["session_type"]:
                    if lst.right == RIGHT_VOTE or not m["session_type"]:
                        updates["session_type"] = lst.session_type
                    res.warnings.append(
                        f"session type differs between lists ({m['session_type']!r} vs "
                        f"{lst.session_type!r}); kept {updates.get('session_type', m['session_type'])!r}")
                if updates:
                    sets = ", ".join(f"{k}=?" for k in updates)
                    self.conn.execute(f"UPDATE meetings SET {sets} WHERE id=?",
                                      [*updates.values(), meeting_id])
            label = f"{lst.number}/{lst.year}" if lst.number else f"{lst.council} {iso_to_br(lst.date)}"
            res.meeting = (f"Meeting {label} ({'voz e voto' if lst.right == RIGHT_VOTE else 'apenas voz'})")

            self.conn.execute(
                "INSERT INTO documents (sei, meeting_id, right_kind, path, signatures, imported_at,"
                " process, stated_number) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (sei, meeting_id, lst.right, path, len(lst.signatures), _now(), lst.process,
                 lst.number))

            for sig in lst.signatures:
                person = self.find_person(sig.name, sig.civil_name)
                alias = normalize_name(sig.civil_name) if sig.civil_name else None
                if person is None:
                    cur = self.conn.execute(
                        "INSERT INTO employees (matricula, name, name_norm, categoria, cargo, member,"
                        " updated_at, alias_norm) VALUES (NULL, ?, ?, 'Externo', ?, 1, ?, ?)",
                        (sig.name, normalize_name(sig.name), sig.role, _now(), alias))
                    pid = int(cur.lastrowid)
                    res.external += 1
                else:
                    pid = person["id"]
                    if alias and person["name_norm"] == alias:
                        # Matched by civil name: show the social name from now on.
                        self.conn.execute(
                            "UPDATE employees SET name=?, name_norm=?, alias_norm=? WHERE id=?",
                            (sig.name, normalize_name(sig.name), alias, pid))
                    elif alias and not person["alias_norm"]:
                        self.conn.execute("UPDATE employees SET alias_norm=? WHERE id=?",
                                          (alias, pid))
                    if person["matricula"] is None:
                        res.external += 1
                    else:
                        res.linked += 1
                self.conn.execute(
                    "INSERT INTO signatures (sei, meeting_id, employee_id, name, role, signed_at,"
                    " right_kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (sei, meeting_id, pid, sig.name, sig.role, sig.signed_at, lst.right))
                existing = self.conn.execute(
                    "SELECT right_kind FROM attendance WHERE meeting_id=? AND employee_id=?",
                    (meeting_id, pid)).fetchone()
                if existing and existing["right_kind"] == RIGHT_VOTE and lst.right == RIGHT_VOICE:
                    continue  # voz e voto wins; the voz signature stays in `signatures`
                self.conn.execute(
                    "INSERT OR REPLACE INTO attendance VALUES (?, ?, ?, ?, ?, ?)",
                    (meeting_id, pid, lst.right, sig.role, sig.signed_at, sei))
                # Present people need no justification.
                self.conn.execute("DELETE FROM justifications WHERE meeting_id=? AND employee_id=?",
                                  (meeting_id, pid))
            # The document moved to another meeting: drop the old one if nothing
            # else refers to it (other lists, justifications, reviews).
            if old and old["meeting_id"] != meeting_id:
                self.conn.execute(
                    "DELETE FROM meetings WHERE id=? "
                    "AND id NOT IN (SELECT meeting_id FROM documents) "
                    "AND id NOT IN (SELECT meeting_id FROM justifications) "
                    "AND id NOT IN (SELECT meeting_id FROM reviews)", (old["meeting_id"],))
            mdate = self.meeting(meeting_id)["date"]
            for sg in lst.signatures:
                if self.is_late(sg.signed_at, mdate):
                    res.late += 1
                    res.warnings.append(
                        f"{sg.name} signed late ({sg.signed_at.replace('T', ' ')}); "
                        f"meeting date {iso_to_br(mdate)}, grace period "
                        f"{format_grace(self.grace_hours)}")
        return res

    # ----------------------------------------------------------- justification

    def codes(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM codes ORDER BY code").fetchall()

    def replace_codes(self, codes: Iterable[tuple[str, str]]) -> None:
        """Replace the code table. Codes in use cannot be removed."""
        codes = list(codes)
        new = {c for c, _ in codes}
        if self.late_code not in new:
            raise ValueError(f"{self.late_code} (late signature) cannot be removed; "
                             f"rename it with {self.late_code}>NEW if you like")
        used = {r[0] for r in self.conn.execute(
            "SELECT code FROM justifications UNION SELECT decision FROM reviews")}
        missing = used - new - {"P", "F"}
        if missing:
            raise ValueError("codes in use cannot be removed: " + ", ".join(sorted(missing)))
        if new & {"P", "V", "F"}:
            raise ValueError("P, V and F are reserved")
        with self.conn:
            for code, desc in codes:
                self.conn.execute(
                    "INSERT INTO codes VALUES (?, ?) ON CONFLICT(code) DO UPDATE SET description=excluded.description",
                    (code, desc))
            marks = ", ".join("?" * len(new)) or "''"
            self.conn.execute(f"DELETE FROM codes WHERE code NOT IN ({marks})", list(new))

    def rename_code(self, old: str, new: str) -> None:
        if new in {"P", "V", "F"}:
            raise ValueError("P, V and F are reserved")
        with self.conn:
            self.conn.execute("UPDATE codes SET code=? WHERE code=?", (new, old))
            self.conn.execute("UPDATE reviews SET decision=? WHERE decision=?", (new, old))
            if old == self.late_code:
                self.conn.execute("UPDATE meta SET value=? WHERE key='late_code'", (new,))

    def justification(self, meeting_id: int, emp_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM justifications WHERE meeting_id=? AND employee_id=?",
            (meeting_id, emp_id)).fetchone()

    def set_justification(self, meeting_id: int, emp_id: int, code: str | None, note: str = "") -> None:
        with self.conn:
            if not code:
                self.conn.execute("DELETE FROM justifications WHERE meeting_id=? AND employee_id=?",
                                  (meeting_id, emp_id))
                return
            if not self.conn.execute("SELECT 1 FROM codes WHERE code=?", (code,)).fetchone():
                raise ValueError(f"unknown justification code {code!r}")
            if code == self.late_code:
                raise ValueError(f"{code} is set automatically for late signatures")
            if self.conn.execute("SELECT 1 FROM attendance WHERE meeting_id=? AND employee_id=?",
                                 (meeting_id, emp_id)).fetchone():
                raise ValueError("this person was present at the meeting")
            self.conn.execute("INSERT OR REPLACE INTO justifications VALUES (?, ?, ?, ?)",
                              (meeting_id, emp_id, code, note))

    def attendance_row(self, meeting_id: int, emp_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM attendance WHERE meeting_id=? AND employee_id=?",
                                 (meeting_id, emp_id)).fetchone()

    def review(self, meeting_id: int, emp_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM reviews WHERE meeting_id=? AND employee_id=?",
                                 (meeting_id, emp_id)).fetchone()

    def set_review(self, meeting_id: int, emp_id: int, decision: str, note: str = "") -> None:
        """Decide how a late signature counts.

        *decision*: the late code (or empty) keeps it as a late signature,
        'P' accepts it as presence, 'F' counts it as an absence, and any other
        code counts it as a justified absence.
        """
        decision = (decision or "").upper()
        with self.conn:
            if decision in ("", self.late_code):
                if note:
                    self.conn.execute("INSERT OR REPLACE INTO reviews VALUES (?, ?, ?, ?)",
                                      (meeting_id, emp_id, self.late_code, note))
                else:
                    self.conn.execute("DELETE FROM reviews WHERE meeting_id=? AND employee_id=?",
                                      (meeting_id, emp_id))
                return
            if decision not in ("P", "F") and not self.conn.execute(
                    "SELECT 1 FROM codes WHERE code=?", (decision,)).fetchone():
                raise ValueError(f"unknown code {decision!r}")
            self.conn.execute("INSERT OR REPLACE INTO reviews VALUES (?, ?, ?, ?)",
                              (meeting_id, emp_id, decision, note))

    def is_late(self, signed_at: str | None, meeting_date: str | None) -> bool:
        """Signed after the meeting day plus the grace period."""
        if not (signed_at and meeting_date):
            return False
        return datetime.fromisoformat(signed_at) > self.deadline(meeting_date)

    # --------------------------------------------------------------- reports

    def _expected(self, emp: sqlite3.Row, meeting: sqlite3.Row) -> bool:
        if not meeting["track_absences"] or not emp["member"] or emp["matricula"] is None:
            return False  # externals only count when they show up
        d = meeting["date"]
        if not d:
            return bool(emp["active"])
        if emp["admission_date"] and emp["admission_date"] > d:
            return False
        if emp["separation_date"] and emp["separation_date"] <= d:
            return False
        if not emp["active"] and emp["inactive_since"] and emp["inactive_since"] <= d:
            return False
        return True

    def status(self, meeting_id: int) -> list[dict]:
        """Roster of one meeting: everyone present, justified or expected."""
        meeting = self.meeting(meeting_id)
        if meeting is None:
            return []
        att = {r["employee_id"]: r for r in self.conn.execute(
            "SELECT * FROM attendance WHERE meeting_id=?", (meeting_id,))}
        jus = {r["employee_id"]: r for r in self.conn.execute(
            "SELECT * FROM justifications WHERE meeting_id=?", (meeting_id,))}
        rev = {r["employee_id"]: r for r in self.conn.execute(
            "SELECT * FROM reviews WHERE meeting_id=?", (meeting_id,))}
        late_code = self.late_code
        rows = []
        for emp in self.conn.execute("SELECT * FROM employees ORDER BY name_norm"):
            eid = emp["id"]
            if eid in att:
                a = att[eid]
                st = PRESENT if a["right_kind"] == RIGHT_VOTE else PRESENT_VOICE
                late = self.is_late(a["signed_at"], meeting["date"])
                code = note = ""
                review = None
                if late:
                    r = rev.get(eid)
                    review = r["decision"] if r else None
                    note = r["note"] if r else ""
                    if review is None or review == late_code:
                        st = code = late_code
                    elif review == "F":
                        st = ABSENT
                    elif review != "P":
                        st = code = review  # justified absence
                rows.append(dict(employee=emp, status=st, role=a["role"],
                                 signed_at=a["signed_at"], late=late, review=review,
                                 code=code, note=note))
            elif eid in jus:
                j = jus[eid]
                rows.append(dict(employee=emp, status=j["code"], role="", signed_at="",
                                 late=False, review=None, code=j["code"], note=j["note"]))
            elif self._expected(emp, meeting):
                rows.append(dict(employee=emp, status=ABSENT, role="", signed_at="",
                                 late=False, review=None, code="", note=""))
        return rows

    def year_matrix(self, year: int, council: str | None = None) -> tuple[list[sqlite3.Row], list[dict]]:
        """Return (meetings, rows) for one year (and council).

        Each row has 'employee', 'cells' (status symbols), 'details' (the
        status dicts, with signature times) and the totals.
        """
        meetings = list(self.meetings(year, council))
        meetings.sort(key=lambda m: (m["date"] or "9999", m["number"] or 0))
        by_emp: dict[int, dict] = {}
        for idx, m in enumerate(meetings):
            for r in self.status(m["id"]):
                emp = r["employee"]
                row = by_emp.setdefault(emp["id"], dict(
                    employee=emp, cells=[NOT_EXPECTED] * len(meetings),
                    details=[None] * len(meetings)))
                row["cells"][idx] = r["status"]
                row["details"][idx] = r
        rows = sorted(by_emp.values(), key=lambda r: r["employee"]["name_norm"])
        late = self.late_code
        for row in rows:
            cells = row["cells"]
            row["present"] = sum(c in (PRESENT, PRESENT_VOICE) for c in cells)
            row["late"] = sum(c == late for c in cells)
            row["absent"] = sum(c == ABSENT for c in cells)
            row["justified"] = sum(c not in (PRESENT, PRESENT_VOICE, ABSENT, NOT_EXPECTED, late)
                                   for c in cells)
        return meetings, rows

    def link_person(self, external_id: int, employee_id: int) -> None:
        """Merge an external signer into an existing employee."""
        if external_id == employee_id:
            return
        with self.conn:
            self.conn.execute("UPDATE signatures SET employee_id=? WHERE employee_id=?",
                              (employee_id, external_id))
            for table in ("attendance", "justifications", "reviews"):
                self.conn.execute(
                    f"UPDATE OR IGNORE {table} SET employee_id=? WHERE employee_id=?",
                    (employee_id, external_id))
                self.conn.execute(f"DELETE FROM {table} WHERE employee_id=?", (external_id,))
            self.conn.execute("DELETE FROM employees WHERE id=?", (external_id,))
