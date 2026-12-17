"""CSV and ODS export."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .db import ABSENT, PRESENT, PRESENT_VOICE, Database
from .textutil import iso_to_br, normalize_name


@dataclass
class Table:
    name: str
    headers: list[str]
    rows: list[list]


def employees_table(db: Database, include_external: bool = True) -> Table:
    headers = ["Matrícula", "Nome", "Nascimento", "Admissão", "Desligamento", "Cargo",
               "Categoria", "Escolaridade", "Localização", "Regime", "Situação", "Unidade",
               "Membro", "Ativo", "Observações"]
    rows = []
    for e in db.employees(include_external=include_external):
        rows.append([e["matricula"] or "", e["name"], iso_to_br(e["birth_date"]),
                     iso_to_br(e["admission_date"]), iso_to_br(e["separation_date"]),
                     e["cargo"], e["categoria"], e["escolaridade"], e["localizacao"],
                     e["regime"], e["situacao"], e["unit"],
                     "sim" if e["member"] else "não", "sim" if e["active"] else "não",
                     e["notes"] or ""])
    return Table("Servidores", headers, rows)


def meeting_label(m) -> str:
    return f"{m['number']}/{m['year']}"


def year_table(db: Database, year: int) -> Table:
    meetings, rows = db.year_matrix(year)
    headers = ["Matrícula", "Nome"]
    headers += [f"{meeting_label(m)} {iso_to_br(m['date'])}".strip() for m in meetings]
    headers += ["Presenças", "Justificadas", "Faltas"]
    out = []
    for r in rows:
        e = r["employee"]
        out.append([e["matricula"] or "", e["name"], *r["cells"],
                    r["present"], r["justified"], r["absent"]])
    return Table(f"Frequência {year}", headers, out)


def records_table(db: Database, year: int | None = None) -> Table:
    headers = ["Reunião", "Tipo", "Data", "Matrícula", "Nome", "Situação",
               "Direito", "Cargo/Função", "Assinado em", "Justificativa", "Descrição", "Observação"]
    codes = {c["code"]: c["description"] for c in db.codes()}
    rows = []
    for m in reversed(db.meetings(year)):
        for r in db.status(m["id"]):
            e = r["employee"]
            st = r["status"]
            if st == PRESENT:
                sit, right = "Presente", "voz e voto"
            elif st == PRESENT_VOICE:
                sit, right = "Presente", "apenas voz"
            elif st == ABSENT:
                sit, right = "Falta", ""
            else:
                sit, right = "Justificada", ""
            signed = r["signed_at"].replace("T", " ") if r["signed_at"] else ""
            rows.append([meeting_label(m), m["session_type"], iso_to_br(m["date"]),
                         e["matricula"] or "", e["name"], sit, right, r["role"], signed,
                         r["code"], codes.get(r["code"], "") if r["code"] else "", r["note"]])
    return Table("Registros", headers, rows)


def codes_table(db: Database) -> Table:
    return Table("Códigos", ["Código", "Descrição"],
                 [[c["code"], c["description"]] for c in db.codes()])


# ---------------------------------------------------------------- writers

def write_csv(path: str | Path, table: Table) -> Path:
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(table.headers)
        w.writerows(table.rows)
    return path


def write_ods(path: str | Path, tables: list[Table]) -> Path:
    from odf.opendocument import OpenDocumentSpreadsheet
    from odf.style import Style, TableColumnProperties, TextProperties
    from odf.table import Table as OdsTable, TableCell, TableColumn, TableRow
    from odf.text import P

    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = OpenDocumentSpreadsheet()
    bold = Style(name="hdr", family="table-cell")
    bold.addElement(TextProperties(fontweight="bold"))
    doc.automaticstyles.addElement(bold)
    wide = Style(name="wide", family="table-column")
    wide.addElement(TableColumnProperties(columnwidth="6cm"))
    doc.automaticstyles.addElement(wide)

    used: set[str] = set()
    for t in tables:
        name = t.name[:31]
        n = 2
        while name in used:
            name = f"{t.name[:28]} {n}"
            n += 1
        used.add(name)
        sheet = OdsTable(name=name)
        for i, h in enumerate(t.headers):
            sheet.addElement(TableColumn(stylename=wide) if h == "Nome" else TableColumn())
        hr = TableRow()
        for h in t.headers:
            c = TableCell(valuetype="string", stylename=bold)
            c.addElement(P(text=str(h)))
            hr.addElement(c)
        sheet.addElement(hr)
        for row in t.rows:
            tr = TableRow()
            for v in row:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    c = TableCell(valuetype="float", value=v)
                    c.addElement(P(text=str(v)))
                else:
                    c = TableCell(valuetype="string")
                    c.addElement(P(text="" if v is None else str(v)))
                tr.addElement(c)
            sheet.addElement(tr)
        doc.spreadsheet.addElement(sheet)
    doc.save(str(path))
    return path


def all_tables(db: Database) -> list[Table]:
    tables = [employees_table(db)]
    tables += [year_table(db, y) for y in db.years()]
    tables += [records_table(db), codes_table(db)]
    return tables


def export(db: Database, path: str | Path, what: str = "all", year: int | None = None) -> list[Path]:
    """Export to *path*; the format follows the extension (.csv or .ods).

    *what* is one of ``employees``, ``attendance`` (year matrix, or all years),
    ``records``, ``codes`` or ``all``. A CSV holds one table, so ``all`` (or
    ``attendance`` without a year) with a .csv path writes one file per table
    next to *path*, suffixed with the table name.
    """
    path = Path(path).expanduser()
    fmt = path.suffix.lower()
    if fmt not in {".csv", ".ods"}:
        raise ValueError("export path must end in .csv or .ods")
    if what == "employees":
        tables = [employees_table(db)]
    elif what == "attendance":
        years = [year] if year else db.years()
        tables = [year_table(db, y) for y in years] + ([records_table(db, year)] if fmt == ".ods" else [])
    elif what == "records":
        tables = [records_table(db, year)]
    elif what == "codes":
        tables = [codes_table(db)]
    elif what == "all":
        tables = all_tables(db)
    else:
        raise ValueError(f"unknown export {what!r}")
    if not tables:
        raise ValueError("nothing to export")
    if fmt == ".ods":
        return [write_ods(path, tables)]
    if len(tables) == 1:
        return [write_csv(path, tables[0])]
    out = []
    for t in tables:
        slug = normalize_name(t.name).lower().replace(" ", "_")
        out.append(write_csv(path.with_name(f"{path.stem}_{slug}.csv"), t))
    return out
