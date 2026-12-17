"""PDF parsers.

Two kinds of document are understood:

* **Employees** — the SIGRH report "DEMONSTRATIVO DE PESSOAL LOTADO".
  Only the "Servidores Lotados" table is read; later sections of the report
  (e.g. "Variação de Servidores na Unidade") repeat the same people and are
  ignored. Columns are located by their header names, and rows that a page
  break split in two are merged back.
* **Attendance** — SEI "LISTA DE PRESENÇA" documents, made of electronic
  signature blocks ("Documento assinado eletronicamente por NAME, ROLE, em
  dd/mm/yyyy, às hh:mm ...").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import pdfplumber

from .textutil import br_to_iso, normalize_name, squash


class DocKind(str, Enum):
    EMPLOYEES = "employees"
    ATTENDANCE = "attendance"
    UNKNOWN = "unknown"


class ParseError(Exception):
    """Raised when a PDF does not look like the expected document."""


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------

def detect_kind(path: str | Path) -> DocKind:
    """Guess the kind of document from the text of its first page."""
    with pdfplumber.open(path) as pdf:
        if not pdf.pages:
            return DocKind.UNKNOWN
        text = normalize_name(pdf.pages[0].extract_text() or "")
    if "PESSOAL LOTADO" in text or "SERVIDORES LOTADOS" in text:
        return DocKind.EMPLOYEES
    if "LISTA DE PRESENCA" in text:
        return DocKind.ATTENDANCE
    return DocKind.UNKNOWN


# --------------------------------------------------------------------------
# Employees
# --------------------------------------------------------------------------

@dataclass
class EmployeeRecord:
    matricula: str
    name: str
    birth_date: str | None = None
    admission_date: str | None = None
    separation_date: str | None = None
    cargo: str = ""
    categoria: str = ""
    escolaridade: str = ""
    localizacao: str = ""
    regime: str = ""
    situacao: str = ""
    unit: str = ""


@dataclass
class EmployeeReport:
    unit: str
    issued: str | None
    employees: list[EmployeeRecord]
    declared_total: int | None = None
    warnings: list[str] = field(default_factory=list)


# Header text (normalized, newlines squashed) -> field name. Matched by prefix
# because the PDF truncates some headers ("Data de Nasciment").
_HEADER_MAP = [
    ("MATRICULA", "matricula"),
    ("NOME", "name"),
    ("DATA DE NASC", "birth_date"),
    ("ADMISSAO", "admission_date"),
    ("DATA DE DESLIG", "separation_date"),
    ("CARGO", "cargo"),
    ("CATEGORIA", "categoria"),
    ("ESCOLARIDADE", "escolaridade"),
    ("LOCALIZACAO", "localizacao"),
    ("REGIME", "regime"),
    ("SITUACAO", "situacao"),
]
_DATE_FIELDS = {"birth_date", "admission_date", "separation_date"}
_MATRICULA = re.compile(r"^\d{5,9}$")
_SECTION_START = "SERVIDORES LOTADOS"
# Any of these headings ends the "Servidores Lotados" section.
_SECTION_END = ("VARIACAO DE SERVIDORES",)


def _header_columns(row: list[str | None]) -> dict[int, str] | None:
    cols: dict[int, str] = {}
    for i, cell in enumerate(row):
        label = normalize_name(squash(cell))
        for prefix, fname in _HEADER_MAP:
            if label.startswith(prefix) and fname not in cols.values():
                cols[i] = fname
                break
    if "matricula" in cols.values() and "name" in cols.values():
        return cols
    return None


def _join(a: str, b: str) -> str:
    return squash(f"{a} {b}")


def parse_employees(path: str | Path) -> EmployeeReport:
    """Parse a "Demonstrativo de Pessoal Lotado" PDF."""
    unit = ""
    issued = None
    declared_total = None
    records: list[EmployeeRecord] = []
    warnings: list[str] = []
    columns: dict[int, str] | None = None
    in_section = False
    finished = False

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            if finished:
                break
            text = page.extract_text() or ""
            if not unit:
                m = re.search(r"Unidade/Setor:\s*(.+)", text) or re.search(
                    r"Unidade:\s*(.+?)(?:\s*\(|$)", text, re.M
                )
                if m:
                    unit = squash(m.group(1))
            if issued is None:
                m = re.search(r"EMITIDO EM\s+(\d{2}/\d{2}/\d{4})", text)
                if m:
                    issued = br_to_iso(m.group(1))
            if declared_total is None:
                m = re.search(r"^\s*(?:FIM|TOTAL)\s+(\d+)\s*$", text, re.M)
                if m:
                    declared_total = int(m.group(1))

            # Vertical positions of the section headings on this page.
            start_y = end_y = None
            for line in page.extract_text_lines():
                norm = normalize_name(line["text"])
                if start_y is None and norm.startswith(_SECTION_START):
                    start_y = line["top"]
                if end_y is None and any(norm.startswith(s) for s in _SECTION_END):
                    end_y = line["top"]

            if start_y is not None:
                in_section = True

            for table in sorted(page.find_tables(), key=lambda t: t.bbox[1]):
                top = table.bbox[1]
                if start_y is not None and top < start_y:
                    continue  # summary table above the heading
                if end_y is not None and top >= end_y:
                    finished = True
                    break
                if not in_section:
                    continue
                for row in table.extract():
                    hdr = _header_columns(row)
                    if hdr:
                        columns = hdr
                        continue
                    if columns is None:
                        continue
                    values = {f: squash(row[i]) if i < len(row) else ""
                              for i, f in columns.items()}
                    mat = values.get("matricula", "")
                    if _MATRICULA.match(mat):
                        if records and records[-1].matricula == mat:
                            _merge(records[-1], values)  # repeated after page break
                        else:
                            records.append(_record(values, unit))
                    elif not mat and records and any(values.values()):
                        _merge(records[-1], values)  # continuation row
            if end_y is not None:
                finished = True

    # De-duplicate (keeping the first occurrence).
    seen: set[str] = set()
    unique = []
    for r in records:
        if r.matricula in seen:
            warnings.append(f"duplicate matrícula {r.matricula} ignored")
            continue
        seen.add(r.matricula)
        unique.append(r)

    if not unique:
        raise ParseError("no employee rows found — is this a 'Demonstrativo de Pessoal Lotado'?")
    if declared_total is not None and declared_total != len(unique):
        warnings.append(
            f"report declares {declared_total} employees but {len(unique)} were read"
        )
    return EmployeeReport(unit, issued, unique, declared_total, warnings)


def _record(values: dict[str, str], unit: str) -> EmployeeRecord:
    kw = {}
    for f, v in values.items():
        kw[f] = br_to_iso(v) if f in _DATE_FIELDS else v
    return EmployeeRecord(unit=unit, **kw)


def _merge(rec: EmployeeRecord, values: dict[str, str]) -> None:
    for f, v in values.items():
        if not v or f == "matricula":
            continue
        if f in _DATE_FIELDS:
            if getattr(rec, f) is None:
                setattr(rec, f, br_to_iso(v))
        elif getattr(rec, f) != v:
            # A row split by a page break repeats unchanged cells; only the
            # cells that actually wrapped carry new text.
            setattr(rec, f, _join(getattr(rec, f), v))


# --------------------------------------------------------------------------
# Attendance
# --------------------------------------------------------------------------

RIGHT_VOTE = "voz_voto"
RIGHT_VOICE = "voz"


@dataclass
class Signature:
    name: str
    role: str
    signed_at: str  # ISO datetime "yyyy-mm-ddThh:mm"


@dataclass
class AttendanceList:
    sei: str | None
    process: str | None
    right: str  # RIGHT_VOTE or RIGHT_VOICE
    session_type: str  # "ordinária" / "extraordinária" / ""
    number: int
    year: int
    council: str
    signatures: list[Signature]
    warnings: list[str] = field(default_factory=list)

    @property
    def date(self) -> str | None:
        """Meeting date guessed from the earliest signature."""
        if not self.signatures:
            return None
        return min(s.signed_at for s in self.signatures)[:10]


_SIG = re.compile(
    r"Documento assinado eletronicamente por\s+(?P<name>[^,]+?)\s*,\s*"
    r"(?P<role>.+?)\s*,\s*em\s+(?P<d>\d{2}/\d{2}/\d{4})\s*,\s*às\s+(?P<t>\d{2}:\d{2})",
)
_SESSION = re.compile(
    r"sess[ãa]o\s+(?P<type>\w+)\s+n[ºo°.]*\s*(?P<num>\d+)\s*/\s*(?P<year>\d{4})"
    r"\s+d[oa]\s+(?P<council>.+?)\s+(?:as|os)\s+conselheir",
    re.I,
)
_SEI = re.compile(r"SEI\s+n[ºo°.]*\s*(\d+)", re.I)
_PROCESS = re.compile(r"Processo\s+n[ºo°.]*\s*([\d./-]+\d)", re.I)


def _fix_hyphen_wrap(s: str) -> str:
    # "Pós- Graduação" -> "Pós-Graduação" (line wrap inside a hyphenated word)
    return re.sub(r"(\w)- (\w)", r"\1-\2", s)


def parse_attendance(path: str | Path) -> AttendanceList:
    """Parse a SEI "Lista de Presença" PDF."""
    with pdfplumber.open(path) as pdf:
        text = " ".join(squash(p.extract_text()) for p in pdf.pages)

    header = normalize_name(text[:600])
    if "LISTA DE PRESENCA" not in header:
        raise ParseError("not a 'Lista de Presença' document")
    right = RIGHT_VOICE if "APENAS A VOZ" in header else RIGHT_VOTE

    m = _SESSION.search(text)
    if not m:
        raise ParseError("could not find the meeting ('sessão ... nº N/AAAA') in the document")
    session_type = m.group("type").lower()
    number = int(m.group("num"))
    year = int(m.group("year"))
    council = squash(m.group("council"))

    sei = None
    sm = _SEI.search(text)
    if sm:
        sei = sm.group(1)
    else:
        fm = re.search(r"\)\s+(\d{6,})\s+SEI\s", text)
        if fm:
            sei = fm.group(1)
    pm = _PROCESS.search(text) or re.search(r"SEI\s+([\d.]+/\d{4}-\d{2})", text)
    process = pm.group(1) if pm else None

    sigs: list[Signature] = []
    seen: set[str] = set()
    matched = 0
    for sm in _SIG.finditer(text):
        matched += 1
        name = squash(sm.group("name"))
        key = normalize_name(name)
        if key in seen:
            continue
        seen.add(key)
        d = br_to_iso(sm.group("d")) or ""
        sigs.append(Signature(name, _fix_hyphen_wrap(squash(sm.group("role"))),
                              f"{d}T{sm.group('t')}"))

    warnings = []
    blocks = text.count("Documento assinado eletronicamente por")
    if blocks > matched:
        warnings.append(f"{blocks - matched} signature block(s) could not be read")
    if matched > len(sigs):
        warnings.append(f"{matched - len(sigs)} repeated signature(s) ignored")
    return AttendanceList(sei, process, right, session_type, number, year,
                          council, sigs, warnings)
