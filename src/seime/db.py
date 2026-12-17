"""SQLite storage."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .parsers import RIGHT_VOICE, RIGHT_VOTE, AttendanceList, EmployeeReport
from .textutil import normalize_name

SCHEMA_VERSION = 1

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
    updated_at      TEXT
);
CREATE INDEX IF NOT EXISTS employees_name_norm ON employees(name_norm);

CREATE TABLE IF NOT EXISTS meetings (
    id           INTEGER PRIMARY KEY,
    council      TEXT NOT NULL DEFAULT '',
    number       INTEGER NOT NULL,
    year         INTEGER NOT NULL,
    session_type TEXT DEFAULT '',
    date         TEXT,
    process      TEXT,
    notes        TEXT DEFAULT '',
    UNIQUE (council, number, year)
);

CREATE TABLE IF NOT EXISTS documents (
    sei          TEXT PRIMARY KEY,
    meeting_id   INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    right_kind   TEXT NOT NULL,
    path         TEXT,
    signatures   INTEGER,
    imported_at  TEXT
);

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

CREATE TABLE IF NOT EXISTS justifications (
    meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    employee_id INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    code        TEXT NOT NULL REFERENCES codes(code) ON UPDATE CASCADE,
    note        TEXT DEFAULT '',
    PRIMARY KEY (meeting_id, employee_id)
);
"""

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
    meeting: str = ""
    warnings: list[str] | None = None

    def summary(self) -> str:
        parts = []
        if self.meeting:
            parts.append(self.meeting)
        for label, n in (("added", self.added), ("updated", self.updated),
                         ("deactivated", self.deactivated),
                         ("external merged", self.merged_external),
                         ("present", self.linked), ("external signers", self.external)):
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
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            if not self.conn.execute("SELECT 1 FROM codes LIMIT 1").fetchone():
                self.conn.executemany("INSERT INTO codes VALUES (?, ?)", DEFAULT_CODES)

    def close(self) -> None:
        self.conn.close()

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

    def find_person(self, name: str) -> sqlite3.Row | None:
        """Find a person by name (accent/case insensitive). Employees first."""
        return self.conn.execute(
            "SELECT * FROM employees WHERE name_norm=? ORDER BY matricula IS NULL LIMIT 1",
            (normalize_name(name),),
        ).fetchone()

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
                        "SELECT id FROM employees WHERE matricula IS NULL AND name_norm=?",
                        (fields["name_norm"],)).fetchone()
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

    def meetings(self, year: int | None = None) -> list[sqlite3.Row]:
        sql = """
            SELECT m.*,
              (SELECT COUNT(*) FROM attendance a WHERE a.meeting_id=m.id) AS present,
              (SELECT COUNT(*) FROM justifications j WHERE j.meeting_id=m.id) AS justified
            FROM meetings m"""
        args: list = []
        if year is not None:
            sql += " WHERE m.year=?"
            args.append(year)
        sql += " ORDER BY m.year DESC, COALESCE(m.date, '') , m.number"
        return self.conn.execute(sql, args).fetchall()

    def years(self) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT year FROM meetings ORDER BY year DESC")]

    def meeting(self, meeting_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()

    def save_meeting(self, meeting_id: int, data: dict) -> None:
        allowed = {"council", "number", "year", "session_type", "date", "process", "notes"}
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

    def import_attendance(self, lst: AttendanceList, path: str | None = None) -> ImportResult:
        res = ImportResult(warnings=list(lst.warnings))
        with self.conn:
            m = self.conn.execute(
                "SELECT * FROM meetings WHERE council=? AND number=? AND year=?",
                (lst.council, lst.number, lst.year)).fetchone()
            if m is None:
                cur = self.conn.execute(
                    "INSERT INTO meetings (council, number, year, session_type, date, process)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (lst.council, lst.number, lst.year, lst.session_type, lst.date, lst.process))
                meeting_id = int(cur.lastrowid)
            else:
                meeting_id = m["id"]
                updates = {}
                if lst.date and (not m["date"] or lst.date < m["date"]):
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
            res.meeting = f"Meeting {lst.number}/{lst.year} ({'voz e voto' if lst.right == RIGHT_VOTE else 'apenas voz'})"

            sei = lst.sei or f"{lst.number}-{lst.year}-{lst.right}"
            # Re-importing a document replaces what it contributed before.
            self.conn.execute("DELETE FROM attendance WHERE sei=?", (sei,))
            self.conn.execute(
                "INSERT OR REPLACE INTO documents VALUES (?, ?, ?, ?, ?, ?)",
                (sei, meeting_id, lst.right, path, len(lst.signatures), _now()))

            for sig in lst.signatures:
                person = self.find_person(sig.name)
                if person is None:
                    cur = self.conn.execute(
                        "INSERT INTO employees (matricula, name, name_norm, categoria, cargo, member, updated_at)"
                        " VALUES (NULL, ?, ?, 'Externo', ?, 1, ?)",
                        (sig.name, normalize_name(sig.name), sig.role, _now()))
                    pid = int(cur.lastrowid)
                    res.external += 1
                else:
                    pid = person["id"]
                    if person["matricula"] is None:
                        res.external += 1
                    else:
                        res.linked += 1
                existing = self.conn.execute(
                    "SELECT right_kind FROM attendance WHERE meeting_id=? AND employee_id=?",
                    (meeting_id, pid)).fetchone()
                if existing and existing["right_kind"] == RIGHT_VOTE and lst.right == RIGHT_VOICE:
                    continue  # voz e voto wins
                self.conn.execute(
                    "INSERT OR REPLACE INTO attendance VALUES (?, ?, ?, ?, ?, ?)",
                    (meeting_id, pid, lst.right, sig.role, sig.signed_at, sei))
                # Present people need no justification.
                self.conn.execute("DELETE FROM justifications WHERE meeting_id=? AND employee_id=?",
                                  (meeting_id, pid))
        return res

    # ----------------------------------------------------------- justification

    def codes(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM codes ORDER BY code").fetchall()

    def replace_codes(self, codes: Iterable[tuple[str, str]]) -> None:
        """Replace the code table. Codes in use cannot be removed."""
        codes = list(codes)
        new = {c for c, _ in codes}
        used = {r[0] for r in self.conn.execute("SELECT DISTINCT code FROM justifications")}
        missing = used - new
        if missing:
            raise ValueError("codes in use cannot be removed: " + ", ".join(sorted(missing)))
        with self.conn:
            for code, desc in codes:
                self.conn.execute(
                    "INSERT INTO codes VALUES (?, ?) ON CONFLICT(code) DO UPDATE SET description=excluded.description",
                    (code, desc))
            marks = ", ".join("?" * len(new)) or "''"
            self.conn.execute(f"DELETE FROM codes WHERE code NOT IN ({marks})", list(new))

    def rename_code(self, old: str, new: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE codes SET code=? WHERE code=?", (new, old))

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
            if self.conn.execute("SELECT 1 FROM attendance WHERE meeting_id=? AND employee_id=?",
                                 (meeting_id, emp_id)).fetchone():
                raise ValueError("this person was present at the meeting")
            self.conn.execute("INSERT OR REPLACE INTO justifications VALUES (?, ?, ?, ?)",
                              (meeting_id, emp_id, code, note))

    # --------------------------------------------------------------- reports

    def _expected(self, emp: sqlite3.Row, meeting: sqlite3.Row) -> bool:
        if not emp["member"] or emp["matricula"] is None:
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
        rows = []
        for emp in self.conn.execute("SELECT * FROM employees ORDER BY name_norm"):
            eid = emp["id"]
            if eid in att:
                a = att[eid]
                st = PRESENT if a["right_kind"] == RIGHT_VOTE else PRESENT_VOICE
                rows.append(dict(employee=emp, status=st, role=a["role"],
                                 signed_at=a["signed_at"], code="", note=""))
            elif eid in jus:
                j = jus[eid]
                rows.append(dict(employee=emp, status=j["code"], role="", signed_at="",
                                 code=j["code"], note=j["note"]))
            elif self._expected(emp, meeting):
                rows.append(dict(employee=emp, status=ABSENT, role="", signed_at="",
                                 code="", note=""))
        return rows

    def year_matrix(self, year: int) -> tuple[list[sqlite3.Row], list[dict]]:
        """Return (meetings, rows) where each row has 'employee', 'cells' and totals."""
        meetings = list(reversed(self.meetings(year)))
        meetings.sort(key=lambda m: (m["date"] or "9999", m["number"]))
        by_emp: dict[int, dict] = {}
        for idx, m in enumerate(meetings):
            for r in self.status(m["id"]):
                emp = r["employee"]
                row = by_emp.setdefault(emp["id"], dict(employee=emp, cells=[NOT_EXPECTED] * len(meetings)))
                row["cells"][idx] = r["status"]
        rows = sorted(by_emp.values(), key=lambda r: r["employee"]["name_norm"])
        for row in rows:
            cells = row["cells"]
            row["present"] = sum(c in (PRESENT, PRESENT_VOICE) for c in cells)
            row["absent"] = sum(c == ABSENT for c in cells)
            row["justified"] = sum(c not in (PRESENT, PRESENT_VOICE, ABSENT, NOT_EXPECTED) for c in cells)
        return meetings, rows

    def link_person(self, external_id: int, employee_id: int) -> None:
        """Merge an external signer into an existing employee."""
        if external_id == employee_id:
            return
        with self.conn:
            for table in ("attendance", "justifications"):
                self.conn.execute(
                    f"UPDATE OR IGNORE {table} SET employee_id=? WHERE employee_id=?",
                    (employee_id, external_id))
                self.conn.execute(f"DELETE FROM {table} WHERE employee_id=?", (external_id,))
            self.conn.execute("DELETE FROM employees WHERE id=?", (external_id,))
