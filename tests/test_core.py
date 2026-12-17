import pytest

from seime import editing
from seime.db import ABSENT, PRESENT, Database
from seime.exporting import export
from seime.parsers import (
    RIGHT_VOTE,
    AttendanceList,
    DocKind,
    EmployeeRecord,
    EmployeeReport,
    Signature,
    detect_kind,
    parse_attendance,
    parse_employees,
)
from seime.textutil import br_to_iso, normalize_name


def test_text_helpers():
    assert normalize_name(" José  da Conceição ") == "JOSE DA CONCEICAO"
    assert br_to_iso("26/03/2026") == "2026-03-26"
    assert br_to_iso("31/02/2026") is None


def make_db(tmp_path):
    db = Database(tmp_path / "t.db")
    report = EmployeeReport("IME", "2026-12-17", [
        EmployeeRecord("1000001", "ANA MARIA SOUZA", admission_date="2010-01-01", unit="IME"),
        EmployeeRecord("1000002", "JOÃO PEREIRA", admission_date="2010-01-01", unit="IME"),
        EmployeeRecord("1000003", "NOVATO DA SILVA", admission_date="2026-06-01", unit="IME"),
    ])
    db.import_employees(report)
    lst = AttendanceList("123", "23070.1/2026-01", RIGHT_VOTE, "ordinária", 400, 2026,
                         "Conselho Diretor", [
                             Signature("Ana Maria Souza", "Professora", "2026-03-26T08:00"),
                             Signature("Estudante Externo", "Discente", "2026-03-26T08:10"),
                         ])
    db.import_attendance(lst)
    return db


def test_status_and_justification(tmp_path):
    db = make_db(tmp_path)
    m = db.meetings()[0]
    status = {r["employee"]["name"]: r["status"] for r in db.status(m["id"])}
    assert status["ANA MARIA SOUZA"] == PRESENT
    assert status["JOÃO PEREIRA"] == ABSENT
    assert status["Estudante Externo"] == PRESENT
    assert "NOVATO DA SILVA" not in status  # admitted after the meeting

    joao = db.find_person("Joao Pereira")
    db.set_justification(m["id"], joao["id"], "FER", "férias")
    _, rows = db.year_matrix(2026)
    row = next(r for r in rows if r["employee"]["id"] == joao["id"])
    assert row["cells"] == ["FER"] and row["justified"] == 1 and row["absent"] == 0

    ana = db.find_person("ana maria souza")
    with pytest.raises(ValueError):
        db.set_justification(m["id"], ana["id"], "FER")
    with pytest.raises(ValueError):
        db.replace_codes([("OUT", "x")])  # FER is in use


def test_external_merged_on_employee_import(tmp_path):
    db = make_db(tmp_path)
    ext = db.find_person("Estudante Externo")
    assert ext["matricula"] is None
    db.import_employees(EmployeeReport("IME", "2026-12-18", [
        EmployeeRecord("1000001", "ANA MARIA SOUZA", unit="IME"),
        EmployeeRecord("2000000", "ESTUDANTE EXTERNO", unit="IME"),
    ]))
    merged = db.find_person("Estudante Externo")
    assert merged["id"] == ext["id"] and merged["matricula"] == "2000000"
    joao = db.find_person("João Pereira")
    assert joao["active"] == 0 and joao["inactive_since"] == "2026-12-18"


def test_export(tmp_path):
    db = make_db(tmp_path)
    ods = export(db, tmp_path / "x.ods")
    assert ods[0].stat().st_size > 0
    csvs = export(db, tmp_path / "x.csv")
    assert len(csvs) == 4
    one = export(db, tmp_path / "e.csv", "employees")[0]
    assert one.read_text().startswith("Matrícula,Nome")


def test_employee_edit_roundtrip():
    text = editing.render_employee({"matricula": "1", "name": "A B", "birth_date": "1980-02-03",
                                    "member": 1, "active": 0})
    assert "birth_date: 03/02/1980" in text
    data = editing.parse_employee(text.replace("A B", "A C"))
    assert data["name"] == "A C" and data["birth_date"] == "1980-02-03"
    assert data["member"] == 1 and data["active"] == 0
    assert editing.parse_employee(text.replace("name: A B", "name:")) is None
    with pytest.raises(editing.EditError):
        editing.parse_employee(text.replace("03/02/1980", "99/99/1980"))


def test_codes_parse():
    codes, renames = editing.parse_codes("# c\nFER  Férias\nlic>LIC2 Licença\n")
    assert codes == [("FER", "Férias"), ("LIC2", "Licença")]
    assert renames == [("LIC", "LIC2")]


# ---------------------------------------------------------- real samples

def test_parse_real_employees(employees_pdf):
    assert detect_kind(employees_pdf) == DocKind.EMPLOYEES
    rep = parse_employees(employees_pdf)
    assert rep.declared_total == len(rep.employees)
    assert not rep.warnings
    split = [e for e in rep.employees if e.matricula == "2278171"]
    if split:  # row broken across a page in the sample
        assert split[0].cargo == "PROFESSOR DO MAGISTERIO SUPERIOR"
        assert split[0].categoria == "Docente"


def test_parse_real_attendance(attendance_pdfs, employees_pdf, tmp_path):
    db = Database(tmp_path / "r.db")
    db.import_employees(parse_employees(employees_pdf))
    for p in attendance_pdfs:
        assert detect_kind(p) == DocKind.ATTENDANCE
        lst = parse_attendance(p)
        assert lst.number and lst.year
        db.import_attendance(lst, str(p))
    assert db.meetings()
