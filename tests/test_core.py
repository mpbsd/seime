import pytest
from pathlib import Path

from seime import editing
from seime.db import ABSENT, PRESENT, Database
from seime.exporting import export
from seime.parsers import (
    RIGHT_VOICE,
    parse_signature_block,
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
    assert len(csvs) == 6  # employees, grid, quorum, records, signatures, codes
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


def test_signature_block_keeps_its_own_date():
    sig = parse_signature_block(
        " Geane Gloria De Souza, Assistente em Administração, em 26/11/2026, às 09:25, "
        "conforme horário oficial de Brasília")
    assert (sig.name, sig.role, sig.signed_at) == (
        "Geane Gloria De Souza", "Assistente em Administração", "2026-11-26T09:25")
    # a block without date must not borrow anything: it comes back without a date
    bad = parse_signature_block(" Fulano De Tal, Professor do Magistério Superior, conforme")
    assert bad.name == "Fulano De Tal" and bad.signed_at is None


def test_social_name(tmp_path):
    sig = parse_signature_block(
        " Júls Martins Da Conceição registrado(a) civilmente como Julia Martins Da Conceição, "
        "Discente, em 27/02/2026, às 09:05, conforme")
    assert sig.name == "Júls Martins Da Conceição"
    assert sig.civil_name == "Julia Martins Da Conceição"
    assert sig.role == "Discente" and sig.signed_at == "2026-02-27T09:05"
    # the staff report lists the civil name: matched, and the social name is shown
    db = Database(tmp_path / "s.db")
    db.import_employees(EmployeeReport("IME", "2026-01-01", [
        EmployeeRecord("3000000", "JULIA MARTINS DA CONCEICAO", unit="IME")]))
    lst = AttendanceList("9", "P-9", RIGHT_VOTE, "ordinária", 408, 2026, "Conselho Diretor", [sig])
    res = db.import_attendance(lst)
    assert res.linked == 1 and res.external == 0
    person = db.find_person("Julia Martins Da Conceição")
    assert person["name"] == "Júls Martins Da Conceição" and person["matricula"] == "3000000"
    db.import_employees(EmployeeReport("IME", "2026-02-01", [
        EmployeeRecord("3000000", "JULIA MARTINS DA CONCEICAO", unit="IME")]))
    assert db.employee(person["id"])["name"] == "Júls Martins Da Conceição"


def _list(number, process, day, names, right=RIGHT_VOTE, sei=None):
    return AttendanceList(sei or f"{process}-{right}", process, right, "ordinária", number, 2026,
                          "Conselho Diretor",
                          [Signature(n, "Professor", f"{day}T09:00") for n in names])


def test_same_number_different_process_is_another_meeting(tmp_path):
    db = make_db(tmp_path)
    db.import_attendance(_list(419, "P-1", "2026-11-26", ["Ana Maria Souza"]))
    res = db.import_attendance(_list(419, "P-2", "2026-12-10", ["João Pereira"]))
    assert any("SEPARATE meeting" in w for w in res.warnings)
    m419 = [m for m in db.meetings() if m["number"] == 419]
    assert len(m419) == 2
    by_date = {m["date"]: m["id"] for m in m419}
    ana = db.find_person("Ana Maria Souza")["id"]
    st = {r["employee"]["id"]: r for r in db.status(by_date["2026-12-10"])}
    assert st[ana]["status"] == ABSENT  # Ana signed only the 26/11 list
    # the voice-only list (no signatures) joins its meeting through the process
    db.import_attendance(_list(419, "P-1", "2026-11-26", [], right=RIGHT_VOICE))
    assert len([m for m in db.meetings() if m["number"] == 419]) == 2


def test_late_signature_is_kept_and_flagged(tmp_path):
    db = make_db(tmp_path)
    lst = _list(420, "P-3", "2026-12-10", ["Ana Maria Souza", "João Pereira"])
    lst.signatures[1].signed_at = "2026-12-20T18:51"
    res = db.import_attendance(lst)
    assert res.late == 1
    m = next(m for m in db.meetings() if m["number"] == 420)
    assert m["date"] == "2026-12-10"
    st = {r["employee"]["name"]: r for r in db.status(m["id"])}
    assert st["JOÃO PEREIRA"]["late"] and st["JOÃO PEREIRA"]["signed_at"] == "2026-12-20T18:51"
    sig = db.signatures(m["id"])
    assert [s["signed_at"] for s in sig] == ["2026-12-10T09:00", "2026-12-20T18:51"]

    # counts as TAR until reviewed: neither present nor absent
    joao = db.find_person("João Pereira")["id"]
    assert st["JOÃO PEREIRA"]["status"] == "TAR"
    _, rows = db.year_matrix(2026)
    row = next(r for r in rows if r["employee"]["id"] == joao)
    i = [m_["id"] for m_ in db.year_matrix(2026)[0]].index(m["id"])
    assert row["cells"][i] == "TAR" and row["late"] == 1

    def status_of():
        return {r["employee"]["id"]: r["status"] for r in db.status(m["id"])}[joao]

    db.set_review(m["id"], joao, "P")
    assert status_of() == PRESENT
    db.set_review(m["id"], joao, "F", "assinou dez dias depois")
    assert status_of() == ABSENT
    db.set_review(m["id"], joao, "SER")
    assert status_of() == "SER"
    db.set_review(m["id"], joao, "")
    assert status_of() == "TAR"
    with pytest.raises(ValueError):
        db.set_justification(m["id"], db.find_person("Novato da Silva")["id"], "TAR")

    # decisions survive re-importing the PDF
    db.set_review(m["id"], joao, "P")
    db.import_attendance(lst)
    assert status_of() == PRESENT

    # TAR cannot be removed, but can be renamed (decisions follow)
    with pytest.raises(ValueError):
        db.replace_codes([(c["code"], c["description"]) for c in db.codes() if c["code"] != "TAR"])
    db.set_review(m["id"], joao, "")
    db.rename_code("TAR", "ATR")
    assert db.late_code == "ATR" and status_of() == "ATR"


def test_grace_period(tmp_path):
    from seime.db import format_grace, parse_grace

    assert [parse_grace(x) for x in ("0", "12h", "1d", "1d12h", "36")] == [0, 12, 24, 36, 36]
    assert format_grace(36) == "1d12h" and format_grace(0) == "0"
    with pytest.raises(ValueError):
        parse_grace("tomorrow")

    db = make_db(tmp_path)
    lst = _list(421, "P-4", "2026-12-10", ["Ana Maria Souza", "João Pereira"])
    lst.signatures[1].signed_at = "2026-12-11T09:30"
    assert db.grace_hours == 0
    assert db.import_attendance(lst).late == 1  # next morning: late by default
    m = next(m for m in db.meetings() if m["number"] == 421)
    joao = db.find_person("João Pereira")["id"]

    def status_of():
        return {r["employee"]["id"]: r["status"] for r in db.status(m["id"])}[joao]

    assert status_of() == "TAR"
    assert db.is_late("2026-12-10T23:59", "2026-12-10") is False
    db.set_grace_hours(12)  # until noon of the next day
    assert status_of() == PRESENT
    assert db.is_late("2026-12-11T12:00", "2026-12-10") is True
    db.set_grace_hours(0)
    assert status_of() == "TAR"


def test_quorum_rules():
    from seime.db import quorum_required

    assert [quorum_required("50%+1", n) for n in (103, 104, 3, 0)] == [52, 53, 2, 1]
    assert quorum_required("60%", 10) == 6 and quorum_required("60%", 11) == 7
    assert quorum_required("2/3", 100) == 67 and quorum_required("40", 103) == 40
    with pytest.raises(ValueError):
        quorum_required("most", 10)


def test_quorum_of_meeting(tmp_path):
    db = make_db(tmp_path)  # members at 26/03: Ana and João (Novato admitted later)
    m = db.meetings()[0]
    q = db.quorum(m["id"])
    # base 2 -> 50%+1 = 2; only Ana signed (the external student does not count)
    assert (q["base"], q["required"], q["signed"], q["others"], q["ok"]) == (2, 2, 1, 1, False)
    db.set_quorum_rule("50%")
    assert db.quorum(m["id"])["ok"] is True
    db.set_quorum_rule("50%+1")
    # late signatures never count, even when accepted
    lst = _list(430, "P-5", "2026-12-10", ["Ana Maria Souza", "João Pereira"])
    lst.signatures[1].signed_at = "2026-12-12T10:00"
    db.import_attendance(lst)
    m430 = next(x for x in db.meetings() if x["number"] == 430)
    joao = db.find_person("João Pereira")["id"]
    db.set_review(m430["id"], joao, "P")
    q = db.quorum(m430["id"])
    assert (q["signed"], q["required"], q["ok"]) == (1, 2, False)
    db.set_grace_hours(48)
    assert db.quorum(m430["id"])["ok"] is True
    with pytest.raises(ValueError):
        db.set_quorum_rule("lots")


def test_migration_from_v1(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE meetings (id INTEGER PRIMARY KEY, council TEXT NOT NULL DEFAULT '',
            number INTEGER NOT NULL, year INTEGER NOT NULL, session_type TEXT DEFAULT '',
            date TEXT, process TEXT, notes TEXT DEFAULT '', UNIQUE (council, number, year));
        CREATE TABLE documents (sei TEXT PRIMARY KEY,
            meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
            right_kind TEXT NOT NULL, path TEXT, signatures INTEGER, imported_at TEXT);
        CREATE TABLE attendance (
            meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
            employee_id INTEGER NOT NULL, right_kind TEXT NOT NULL, role TEXT DEFAULT '',
            signed_at TEXT, sei TEXT, PRIMARY KEY (meeting_id, employee_id));
        INSERT INTO meetings VALUES (1, 'Conselho Diretor', 419, 2026, 'ordinária',
            '2026-11-26', 'P-1', '');
        INSERT INTO documents VALUES ('111', 1, 'voz_voto', NULL, 0, NULL);""")
    c.commit()
    c.close()
    db = Database(path)
    assert db.meeting(1)["track_absences"] == 1
    fk = db.conn.execute("SELECT sql FROM sqlite_master WHERE name='attendance'").fetchone()[0]
    assert "meetings_v" not in fk and not db.conn.execute("PRAGMA foreign_key_check").fetchall()
    db.import_attendance(_list(419, "P-2", "2026-12-10", ["Ana Maria Souza"]))
    assert len(db.meetings()) == 2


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
        assert lst.year and (lst.number or not lst.track_absences)
        assert all(s.signed_at for s in lst.signatures)  # every signature has date and time
        db.import_attendance(lst, str(p))
    assert db.meetings()


def test_real_duplicate_419(attendance_pdfs, employees_pdf, tmp_path):
    """SEI 6663495 (26/11) and 6718817 (10/12) both say nº 419/2026."""
    names = {p.name[:11] for p in attendance_pdfs}
    if not {"SEI_6663495", "SEI_6718817"} <= names:
        import pytest
        pytest.skip("the two 419 lists are not in the samples")
    db = Database(tmp_path / "419.db")
    db.import_employees(parse_employees(employees_pdf))
    for p in attendance_pdfs:
        db.import_attendance(parse_attendance(p), str(p))
    m419 = {m["date"]: m for m in db.meetings(2026) if m["number"] == 419}
    assert set(m419) == {"2026-11-26", "2026-12-10"}
    geane = db.find_person("Geane Gloria De Souza")["id"]
    st26 = {r["employee"]["id"]: r for r in db.status(m419["2026-11-26"]["id"])}
    st10 = {r["employee"]["id"]: r for r in db.status(m419["2026-12-10"]["id"])}
    assert st26[geane]["signed_at"] == "2026-11-26T09:25"
    assert st10[geane]["status"] == ABSENT


def test_editor_and_export_variables(tmp_path, monkeypatch):
    from seime.exporting import downloads_dir, export_dir, resolve_export_path

    monkeypatch.setenv("SEIME_EDITOR", "nvim -u NONE")
    monkeypatch.setenv("VISUAL", "emacs")
    assert editing.editor_command() == ["nvim", "-u", "NONE"]
    monkeypatch.delenv("SEIME_EDITOR")
    assert editing.editor_command() == ["emacs"]

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.delenv("SEIME_EXPORT", raising=False)
    assert downloads_dir() == tmp_path / "Downloads"
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Transferências"\n')
    assert export_dir() == tmp_path / "Transferências"
    monkeypatch.setenv("SEIME_EXPORT", str(tmp_path / "out"))
    assert resolve_export_path("a.ods") == tmp_path / "out" / "a.ods"
    assert resolve_export_path("sub/a.ods") == Path("sub/a.ods")
    db = make_db(tmp_path)
    files = export(db, "e.csv", "employees")
    assert files == [tmp_path / "out" / "e.csv"] and files[0].exists()


def test_count_filter_parsing():
    from seime import filters

    conds, words = filters.parse("faltas=0")
    assert [str(c) for c in conds] == ["faltas = 0"] and words == []
    conds, words = filters.parse("Presenças >= 2  professor faltas<9")
    assert {(c.field, c.op, c.value) for c in conds} == {("present", ">=", 2), ("absent", "<", 9)}
    assert words == ["PROFESSOR"]
    tot = {"absent": 3, "present": 8, "justified": 1, "late": 0}
    assert all(c.holds(tot) for c in conds)
    for text, ok in [("faltas <= 3", True), ("faltas > 3", False), ("faltas == 3", True),
                     ("faltas != 3", False), ("justificadas = 1", True), ("tardias > 0", False),
                     ("absent >= 3", True)]:
        assert all(c.holds(tot) for c in filters.parse(text)[0]) is ok, text
    # a condition being typed is ignored instead of emptying the grid
    assert filters.parse("faltas >") == ([], [])
    assert filters.parse("ana faltas>=") == ([], ["ANA"])
    # "falta" alone is still a status word
    assert filters.parse("falta") == ([], ["FALTA"])
