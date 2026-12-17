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
    signed_at: str | None  # ISO "yyyy-mm-ddThh:mm", exactly as printed in the block
    raw: str = ""          # the signature block text, for auditing
    civil_name: str = ""   # "X registrado(a) civilmente como Y": Y, used only for matching


@dataclass
class AttendanceList:
    sei: str | None
    process: str | None
    right: str            # RIGHT_VOTE or RIGHT_VOICE
    session_type: str     # "ordinária" / "extraordinária" / ""
    number: int | None    # None for lists without a session number
    year: int | None
    council: str          # body that met, e.g. "Conselho Diretor do ..."
    signatures: list[Signature]
    stated_date: str | None = None   # date written in the header ("Dia dd/mm/aaaa")
    track_absences: bool = True      # False for lists that are not council sessions
    warnings: list[str] = field(default_factory=list)

    @property
    def date(self) -> str | None:
        """Meeting date: the date in the header, else the most common signature day."""
        if self.stated_date:
            return self.stated_date
        days = [s.signed_at[:10] for s in self.signatures if s.signed_at]
        if not days:
            return None
        counts: dict[str, int] = {}
        for d in days:
            counts[d] = counts.get(d, 0) + 1
        return max(sorted(counts), key=lambda d: counts[d])

    @property
    def late_signatures(self) -> list[Signature]:
        """Signatures made on a day other than the meeting date."""
        d = self.date
        return [s for s in self.signatures if s.signed_at and d and s.signed_at[:10] != d]


_BLOCK_START = "Documento assinado eletronicamente por"
# Inside one block: "NAME, ROLE, em dd/mm/aaaa, às hh:mm, conforme horário ..."
_BLOCK = re.compile(
    r"^\s*(?P<name>[^,]+?)\s*,\s*(?P<role>.*?)\s*,?\s*em\s+(?P<d>\d{2}/\d{2}/\d{4})"
    r"\s*,?\s*às\s+(?P<t>\d{1,2})\s*[:h]\s*(?P<m>\d{2})",
)
_BLOCK_NO_DATE = re.compile(r"^\s*(?P<name>[^,]+?)\s*,\s*(?P<role>[^,]*)")
_SESSION = re.compile(
    r"sess[ãa]o\s+(?P<type>\w+)\s+n[ºo°.]*\s*(?P<num>\d+)\s*/\s*(?P<year>\d{4})"
    r"\s+d[oa]\s+(?P<council>.+?)\s+(?:as|os)\s+conselheir",
    re.I,
)
_STATED_DATE = re.compile(r"\bDia\s+(\d{2}/\d{2}/\d{4})", re.I)
_SEI = re.compile(r"SEI\s+n[ºo°.]*\s*(\d+)", re.I)
_PROCESS = re.compile(r"Processo\s+n[ºo°.]*\s*([\d./-]+\d)", re.I)
# Page furniture added by SEI that must not leak into a signature block.
_PAGE_FOOTER = re.compile(r"^Lista de Presen.a.*\bSEI\b.*/\s*pg\.\s*\d+\s*$", re.I)
_TAIL_MARKERS = ("A autenticidade deste documento", "Referência: Processo")


def _fix_hyphen_wrap(s: str) -> str:
    # "Pós- Graduação" -> "Pós-Graduação" (line wrap inside a hyphenated word)
    return re.sub(r"(\w)- (\w)", r"\1-\2", s)


def _clean_pages(pdf) -> tuple[str, str]:
    """Return (body, full): body without page footers, full with everything."""
    body_lines: list[str] = []
    full_lines: list[str] = []
    for page in pdf.pages:
        for line in (page.extract_text() or "").splitlines():
            full_lines.append(line)
            if not _PAGE_FOOTER.match(line.strip()):
                body_lines.append(line)
    return squash(" ".join(body_lines)), squash(" ".join(full_lines))


_SOCIAL_NAME = re.compile(r"^(?P<social>.+?)\s+registrad[oa](?:\(a\))?\s+civilmente\s+como\s+(?P<civil>.+)$",
                          re.I)


def _split_social(name: str) -> tuple[str, str]:
    """SEI shows a social name as "Social registrado(a) civilmente como Civil"."""
    m = _SOCIAL_NAME.match(name)
    if m:
        return squash(m.group("social")), squash(m.group("civil"))
    return name, ""


def parse_signature_block(block: str) -> Signature | None:
    """Parse the text that follows "Documento assinado eletronicamente por"."""
    for marker in _TAIL_MARKERS:
        block = block.split(marker, 1)[0]
    block = block.strip()
    m = _BLOCK.match(block)
    if m:
        d = br_to_iso(m.group("d"))
        hm = f"{int(m.group('t')):02d}:{m.group('m')}"
        signed = f"{d}T{hm}" if d else None
        name, civil = _split_social(squash(m.group("name")))
        return Signature(name, _fix_hyphen_wrap(squash(m.group("role"))), signed, block, civil)
    m = _BLOCK_NO_DATE.match(block)
    if m and m.group("name").strip():
        name, civil = _split_social(squash(m.group("name")))
        return Signature(name, _fix_hyphen_wrap(squash(m.group("role"))), None, block, civil)
    return None


def parse_attendance(path: str | Path) -> AttendanceList:
    """Parse a SEI "Lista de Presença" PDF.

    The text is cut into signature blocks at each "Documento assinado
    eletronicamente por", and every block is parsed on its own, so a block
    that cannot be read never borrows the date of the next one.
    """
    with pdfplumber.open(path) as pdf:
        body, full = _clean_pages(pdf)

    header = normalize_name(full[:600])
    if "LISTA DE PRESENCA" not in header:
        raise ParseError("not a 'Lista de Presença' document")
    right = RIGHT_VOICE if "APENAS A VOZ" in header else RIGHT_VOTE
    warnings: list[str] = []

    intro = body.split(_BLOCK_START, 1)[0]
    m = _SESSION.search(intro) or _SESSION.search(body)
    stated = None
    sd = _STATED_DATE.search(intro)
    if sd:
        stated = br_to_iso(sd.group(1))
    if m:
        session_type = m.group("type").lower()
        number: int | None = int(m.group("num"))
        year: int | None = int(m.group("year"))
        council = squash(m.group("council"))
        track = True
    else:
        # A list that is not a numbered council session, e.g.
        # "LISTA DE PRESENÇA (...) Reunião da Gestão do IME Local: ... Dia 06/08/2026".
        after = re.split(r"LISTA DE PRESEN.A\s*\([^)]*\)", intro, maxsplit=1, flags=re.I)
        rest = after[1] if len(after) > 1 else intro
        title = re.split(r"\s+(?:Local:|Dia\s+\d|Data:|Estiveram)", rest, maxsplit=1)[0]
        council = squash(title) or "Reunião"
        session_type, number, year, track = "", None, None, False
        warnings.append(f"no session number found; imported as “{council}” "
                        "(absences are not counted for it)")

    sei = None
    sm = _SEI.search(full)
    if sm:
        sei = sm.group(1)
    else:
        fm = re.search(r"\)\s+(\d{6,})\s+SEI\s", full)
        if fm:
            sei = fm.group(1)
    pm = _PROCESS.search(full) or re.search(r"SEI\s+([\d.]+/\d{4}-\d{2})", full)
    process = pm.group(1) if pm else None

    sigs: list[Signature] = []
    seen: set[str] = set()
    blocks = body.split(_BLOCK_START)[1:]
    for i, block in enumerate(blocks, 1):
        sig = parse_signature_block(block)
        if sig is None:
            warnings.append(f"signature block {i} could not be read: {block[:80]!r}")
            continue
        if sig.signed_at is None:
            warnings.append(f"signature of {sig.name} has no readable date/time")
        key = normalize_name(sig.name)
        if key in seen:
            warnings.append(f"{sig.name} signed more than once; the first signature is kept")
            continue
        seen.add(key)
        sigs.append(sig)

    lst = AttendanceList(sei, process, right, session_type, number, year, council, sigs,
                         stated, track, warnings)
    if lst.year is None and lst.date:
        lst.year = int(lst.date[:4])
    for s in lst.late_signatures:
        warnings.append(f"{s.name} signed on another day ({s.signed_at.replace('T', ' ')}); "
                        f"meeting date is {lst.date}")
    return lst
