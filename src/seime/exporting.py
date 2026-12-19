"""CSV and ODS export."""

from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .db import ABSENT, PRESENT, PRESENT_VOICE, Database
from .textutil import iso_to_br, normalize_name


def downloads_dir() -> Path:
    """The user's Downloads folder (XDG user-dirs aware, e.g. ~/Transferências)."""
    home = Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
    try:
        m = re.search(r'^XDG_DOWNLOAD_DIR="?([^"\n]+)"?', config.read_text(), re.M)
        if m:
            return Path(m.group(1).replace("$HOME", str(home))).expanduser()
    except OSError:
        pass
    return home / "Downloads"


def export_dir() -> Path:
    """Where exports go: $SEIME_EXPORT, else the Downloads folder."""
    env = os.environ.get("SEIME_EXPORT")
    return Path(env).expanduser() if env else downloads_dir()


def resolve_export_path(path: str | Path) -> Path:
    """A bare file name goes to the export folder; paths with a folder are kept."""
    p = Path(path).expanduser()
    if p.is_absolute() or p.parent != Path("."):
        return p
    return export_dir() / p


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
    if m["number"] is None:
        return iso_to_br(m["date"]) or "s/n"
    return f"{m['number']}/{m['year']}"


def short_council(name: str, limit: int = 26) -> str:
    """'Conselho Diretor do Instituto de Matemática e Estatística' -> 'Conselho Diretor'."""
    while len(name) > limit:
        cut = max(name.rfind(" do "), name.rfind(" da "), name.rfind(" de "))
        if cut <= 0:
            return name[:limit - 1] + "…"
        name = name[:cut]
    return name


def split_signed(signed_at: str | None) -> tuple[str, str]:
    """ISO 'yyyy-mm-ddThh:mm' -> ('dd/mm/yyyy', 'hh:mm')."""
    if not signed_at:
        return "", ""
    day, _, hm = signed_at.partition("T")
    return iso_to_br(day), hm


def year_table(db: Database, year: int, council: str | None = None) -> Table:
    meetings, rows = db.year_matrix(year, council)
    headers = ["Matrícula", "Nome"]
    headers += [f"{meeting_label(m)} {iso_to_br(m['date'])}".strip() for m in meetings]
    headers += ["Presenças", "Tardias", "Justificadas", "Faltas"]
    out = []
    for r in rows:
        e = r["employee"]
        out.append([e["matricula"] or "", e["name"], *r["cells"],
                    r["present"], r["late"], r["justified"], r["absent"]])
    title = f"Frequência {year}"
    if council:
        title = f"{short_council(council, 18)} {year}"
    return Table(title, headers, out)


def records_table(db: Database, year: int | None = None) -> Table:
    headers = ["Órgão", "Reunião", "Tipo", "Data da reunião", "Matrícula", "Nome", "Situação",
               "Direito", "Cargo/Função", "Data da assinatura", "Hora da assinatura",
               "Assinatura tardia", "Justificativa", "Descrição", "Observação"]
    codes = {c["code"]: c["description"] for c in db.codes()}
    rows = []
    for m in reversed(db.meetings(year)):
        for r in db.status(m["id"]):
            e = r["employee"]
            st = r["status"]
            if r.get("late") and st == db.late_code:
                sit, right = "Assinatura tardia", ""
            elif st == PRESENT:
                sit, right = "Presente", "voz e voto"
            elif st == PRESENT_VOICE:
                sit, right = "Presente", "apenas voz"
            elif st == ABSENT:
                sit, right = "Falta", ""
            else:
                sit, right = "Justificada", ""
            sday, stime = split_signed(r["signed_at"])
            rows.append([m["council"], meeting_label(m), m["session_type"], iso_to_br(m["date"]),
                         e["matricula"] or "", e["name"], sit, right, r["role"], sday, stime,
                         "sim" if r.get("late") else "",
                         r["code"], codes.get(r["code"], "") if r["code"] else "", r["note"]])
    return Table("Registros", headers, rows)


def signatures_table(db: Database, year: int | None = None) -> Table:
    """Every signature as printed in each document (audit trail)."""
    headers = ["Órgão", "Reunião", "Data da reunião", "Documento SEI", "Processo", "Lista",
               "Nome (como assinado)", "Matrícula", "Cargo/Função", "Data da assinatura",
               "Hora da assinatura", "Assinatura tardia"]
    sql = """SELECT s.*, m.council, m.number, m.year, m.date AS mdate, d.process,
                    e.matricula
             FROM signatures s JOIN meetings m ON m.id = s.meeting_id
             JOIN documents d ON d.sei = s.sei
             LEFT JOIN employees e ON e.id = s.employee_id"""
    args = []
    if year is not None:
        sql += " WHERE m.year=?"
        args.append(year)
    sql += " ORDER BY m.date, m.number, s.sei, s.signed_at"
    rows = []
    for r in db.conn.execute(sql, args):
        sday, stime = split_signed(r["signed_at"])
        late = db.is_late(r["signed_at"], r["mdate"])
        rows.append([r["council"], meeting_label(r), iso_to_br(r["mdate"]), r["sei"],
                     r["process"] or "", "voz e voto" if r["right_kind"] == "voz_voto" else "apenas voz",
                     r["name"], r["matricula"] or "", r["role"], sday, stime, "sim" if late else ""])
    return Table("Assinaturas", headers, rows)


def quorum_table(db: Database, year: int | None = None) -> Table:
    headers = ["Órgão", "Reunião", "Tipo", "Data", "Processo", "Membros esperados",
               "Assinaturas no prazo", "Necessárias", "Regra", "Quórum",
               "Não contadas (externos/não membros)"]
    rows = []
    for m in reversed(db.meetings(year)):
        q = db.quorum(m["id"])
        if q is None:
            continue
        rows.append([m["council"], meeting_label(m), m["session_type"], iso_to_br(m["date"]),
                     m["process"] or "", q["base"], q["signed"], q["required"], q["rule"],
                     "sim" if q["ok"] else "NÃO", q["others"]])
    return Table("Quórum", headers, rows)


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
    tables += [year_table(db, y, c) for y in db.years() for c in db.councils(y)]
    tables += [quorum_table(db), records_table(db), signatures_table(db), codes_table(db)]
    return tables


def export(db: Database, path: str | Path, what: str = "all", year: int | None = None,
           council: str | None = None) -> list[Path]:
    """Export to *path*; the format follows the extension (.csv or .ods).

    *what* is one of ``employees``, ``attendance`` (year matrix, or all years),
    ``records``, ``signatures``, ``codes`` or ``all``. A CSV holds one table, so ``all`` (or
    ``attendance`` without a year) with a .csv path writes one file per table
    next to *path*, suffixed with the table name.
    """
    path = resolve_export_path(path)
    fmt = path.suffix.lower()
    if fmt not in {".csv", ".ods"}:
        raise ValueError("export path must end in .csv or .ods")
    if what == "employees":
        tables = [employees_table(db)]
    elif what == "attendance":
        years = [year] if year else db.years()
        tables = [year_table(db, y, c) for y in years for c in db.councils(y)
                  if council is None or c == council]
        if fmt == ".ods":
            tables += [quorum_table(db, year), records_table(db, year), signatures_table(db, year)]
    elif what == "records":
        tables = [records_table(db, year)]
    elif what == "signatures":
        tables = [signatures_table(db, year)]
    elif what == "quorum":
        tables = [quorum_table(db, year)]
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
