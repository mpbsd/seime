"""Textual user interface."""

from __future__ import annotations

import glob
import os
from pathlib import Path
from typing import Callable, TypeVar

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import DataTable, Input, Static, Tree

from .widgets import SeimeFooter, VimDataTable, VimTree

from . import __version__, editing, exporting, filters
from .db import ABSENT, NOT_EXPECTED, PRESENT, PRESENT_VOICE, Database
from .dialogs import ChoiceDialog, ConfirmDialog, ExportDialog, ImportDialog
from .parsers import DocKind, ParseError, detect_kind, parse_attendance, parse_employees
from .textutil import iso_to_br

T = TypeVar("T")

STATUS_STYLE = {PRESENT: "bold green", PRESENT_VOICE: "green", ABSENT: "bold red"}


def status_text(status: str) -> Text:
    if status == NOT_EXPECTED:
        return Text("·", style="dim")
    return Text(status, style=STATUS_STYLE.get(status, "bold yellow"))


def expand_paths(spec: str) -> list[Path]:
    """A file, a directory (all PDFs inside) or a glob."""
    spec = os.path.expanduser(spec.strip())
    p = Path(spec)
    if p.is_dir():
        return sorted(q for q in p.iterdir() if q.suffix.lower() == ".pdf")
    if p.is_file():
        return [p]
    return sorted(Path(x) for x in glob.glob(spec) if Path(x).is_file())


class FilterBar(Input):
    """The "/" filter of a screen (one line)."""

    def __init__(self, **kw) -> None:
        super().__init__(compact=True, **kw)
        self.can_focus = False  # only while shown, so it never steals the focus

    def show(self) -> None:
        self.remove_class("hidden")
        self.can_focus = True
        self.focus()

    def hide(self) -> None:
        self.add_class("hidden")
        self.can_focus = False


class SeimeScreen(Screen):
    """Base screen: follows the "show keys" state (?) and offers a "/" filter.

    A screen yields ``FilterBar(id="filter")`` where the bar should appear and
    implements :meth:`apply_filter`, using :meth:`matches` on each row.
    Matching ignores accents and case; every word must match some field.
    """

    BINDINGS = [
        Binding("slash", "filter", "Filter", show=False),
        Binding("escape", "clear_filter", "Clear filter", show=False),
    ]

    @property
    def filter_text(self) -> str:
        bars = self.query(FilterBar)
        return bars.first().value if bars else ""

    def matches(self, *fields) -> bool:
        """Plain-word match. Count conditions ("faltas >= 3") are left out here;
        the attendance year grid applies them to its totals."""
        _, words = filters.parse(self.filter_text)
        return filters.words_match(words, *fields)

    def apply_filter(self) -> None:  # overridden by each screen
        pass

    def _filter_target(self):
        return self.query_one(DataTable)

    def action_filter(self) -> None:
        if self.maximized is not None:
            self.minimize()  # the filter bar must be visible
        self.query_one(FilterBar).show()

    @on(Input.Changed, "FilterBar")
    def _filter_changed(self) -> None:
        self.apply_filter()

    @on(Input.Submitted, "FilterBar")
    def _filter_done(self) -> None:
        bar = self.query_one(FilterBar)
        if not bar.value:
            bar.hide()
        self._filter_target().focus()

    def action_clear_filter(self) -> None:
        bars = self.query(FilterBar)
        if not bars:
            return
        bar = bars.first()
        if bar.has_focus or bar.value:
            had_focus = bar.has_focus
            bar.value = ""
            bar.hide()
            if had_focus:
                self._filter_target().focus()

    def on_screen_resume(self) -> None:
        """Keep the key panel open (or closed) when switching screens."""
        from textual.widgets import HelpPanel

        show = self.app.show_keys  # type: ignore[attr-defined]
        self.set_class(show, "-keys")
        if show and not self.query(HelpPanel):
            self.mount(HelpPanel())
        elif not show:
            self.query(HelpPanel).remove()


# --------------------------------------------------------------------------
# Employees
# --------------------------------------------------------------------------

class EmployeesScreen(SeimeScreen):
    BINDINGS = [
        Binding("e", "edit", "Edit", show=False),
        Binding("o", "new", "New", show=False),
        Binding("D", "delete", "Delete", show=False),
        Binding("m", "toggle_member", "Member ±", show=False),
        Binding("L", "link", "Link external", show=False),
        Binding("t", "toggle_all", "Show all", show=False),
    ]

    show_all = False

    def compose(self) -> ComposeResult:
        yield FilterBar(placeholder="filter: name, matrícula, cargo, categoria…", id="filter",
                        classes="hidden filter")
        yield VimDataTable(id="employees", cursor_type="row", zebra_stripes=True)
        yield Static(id="status", classes="statusline")
        yield SeimeFooter()

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        for label, key in (("Matrícula", "matricula"), ("Nome", "name"), ("Cargo", "cargo"),
                           ("Categoria", "categoria"), ("Admissão", "admission"),
                           ("Situação", "situacao"), ("Membro", "member"), ("Ativo", "active")):
            table.add_column(label, key=key)
        self.refresh_table()
        table.focus()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.refresh_table()

    @property
    def db(self) -> Database:
        return self.app.db  # type: ignore[attr-defined]

    def refresh_table(self) -> None:
        table = self.query_one(DataTable)
        keep = self.current_id()
        search = self.filter_text
        rows = [e for e in self.db.employees(include_external=self.show_all,
                                             include_inactive=self.show_all)
                if self.matches(e["matricula"], e["name"], e["cargo"], e["categoria"],
                                e["situacao"])]
        table.clear()
        for e in rows:
            external = e["matricula"] is None
            name = Text(e["name"], style="italic cyan" if external else ("dim" if not e["active"] else ""))
            table.add_row(e["matricula"] or "externo", name, e["cargo"], e["categoria"],
                          iso_to_br(e["admission_date"]), e["situacao"],
                          "✓" if e["member"] else "", "✓" if e["active"] else "",
                          key=str(e["id"]))
        if keep is not None:
            try:
                table.move_cursor(row=table.get_row_index(str(keep)))
            except Exception:
                pass
        total = len(self.db.employees(include_external=False, include_inactive=False))
        self.query_one("#status", Static).update(
            f"[b]Employees[/b] · {len(rows)} shown of {total} active"
            f"{' · + externals and inactive' if self.show_all else ''}"
            + (f" · filter: {search!r}" if search else ""))

    def current_id(self) -> int | None:
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        except Exception:
            return None
        return int(key.value) if key.value else None

    @on(DataTable.RowSelected)
    def _row_selected(self) -> None:
        self.action_edit()

    def apply_filter(self) -> None:
        self.refresh_table()

    def action_toggle_all(self) -> None:
        self.show_all = not self.show_all
        self.refresh_table()

    def action_edit(self) -> None:
        emp_id = self.current_id()
        if emp_id is None:
            return
        emp = self.db.employee(emp_id)
        data = self.app.edit_loop(editing.render_employee(dict(emp)), editing.parse_employee)
        if data:
            self._save(data, emp_id)

    def action_new(self) -> None:
        data = self.app.edit_loop(editing.render_employee(None), editing.parse_employee)
        if data:
            self._save(data, None)

    def _save(self, data: dict, emp_id: int | None) -> None:
        try:
            self.db.save_employee(data, emp_id)
        except Exception as exc:  # unique matrícula etc.
            self.notify(f"Not saved: {exc}", severity="error")
            return
        self.notify("Saved")
        self.refresh_table()

    def action_delete(self) -> None:
        emp_id = self.current_id()
        if emp_id is None:
            return
        emp = self.db.employee(emp_id)

        def done(ok: bool | None) -> None:
            if ok:
                self.db.delete_employee(emp_id)
                self.refresh_table()
                self.notify(f"Deleted {emp['name']}")

        self.app.push_screen(
            ConfirmDialog(f"Delete {emp['name']} and all their attendance records?"), done)

    def action_toggle_member(self) -> None:
        emp_id = self.current_id()
        if emp_id is not None:
            self.db.toggle_member(emp_id)
            self.refresh_table()

    def action_link(self) -> None:
        emp_id = self.current_id()
        if emp_id is None:
            return
        emp = self.db.employee(emp_id)
        if emp["matricula"] is not None:
            self.notify("Select an external person (press t to show them) to link to an employee.",
                        severity="warning")
            return
        options = [(f"{e['name']} ({e['matricula']})", e["id"])
                   for e in self.db.employees(include_external=False)]

        def done(target: int | None) -> None:
            if target is not None:
                self.db.link_person(emp_id, target)
                self.refresh_table()
                self.notify(f"{emp['name']} merged into {self.db.employee(target)['name']}")

        self.app.push_screen(ChoiceDialog(f"Link “{emp['name']}” to which employee?", options), done)


# --------------------------------------------------------------------------
# Attendance
# --------------------------------------------------------------------------

class AttendanceScreen(SeimeScreen):
    BINDINGS = [
        Binding("c", "justify", "Justify / review", show=False),
        Binding("e", "edit_meeting", "Edit meeting", show=False),
        Binding("D", "delete_meeting", "Delete meeting", show=False),
        Binding("f", "filter_absent", "Only absences", show=False),
    ]

    year: int | None = None
    council: str | None = None
    meeting_id: int | None = None
    only_absent = False

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield VimTree("Meetings", id="meetings")
            with Vertical(id="detail"):
                yield Static(id="info", classes="info")
                yield Static(id="legend", classes="info legend")
                yield FilterBar(placeholder="filter: name, matrícula, role, a status (tar, falta, "
                                "fer…) or a count (faltas >= 3, presenças = 0)", id="filter",
                                classes="hidden filter")
                yield VimDataTable(id="grid", zebra_stripes=True)
        yield SeimeFooter()

    @property
    def db(self) -> Database:
        return self.app.db  # type: ignore[attr-defined]

    def on_mount(self) -> None:
        tree = self.query_one(Tree)
        tree.show_root = False
        self.refresh_tree()
        tree.focus()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.refresh_tree()

    def refresh_tree(self) -> None:
        """Tree: year → council → meetings (oldest first)."""
        tree = self.query_one(Tree)
        tree.clear()
        years = self.db.years()
        if not years:
            self.query_one("#info", Static).update(
                "No meetings yet — press [b]a[/b] to import attendance lists (Lista de Presença).")
            self.query_one(DataTable).clear(columns=True)
            return
        if self.year not in years:
            self.year, self.council = years[0], None
        for y in years:
            ynode = tree.root.add(f"{y}", data={"year": y}, expand=(y == self.year))
            councils = self.db.councils(y)
            for c in councils:
                cnode = ynode.add(exporting.short_council(c), data={"year": y, "council": c},
                                  expand=(y == self.year and (self.council in (None, c))))
                numbers = [m["number"] for m in self.db.meetings(y, c)]
                for m in reversed(self.db.meetings(y, c)):
                    dup = m["number"] is not None and numbers.count(m["number"]) > 1
                    num = "s/n" if m["number"] is None else str(m["number"])
                    kind = f" {m['session_type'][:5]}." if m["session_type"] else ""
                    label = Text(f"{num}{kind} {iso_to_br(m['date'])}")
                    if dup:
                        label.stylize("bold red")
                        label.append(" ⚠")
                    q = self.db.quorum(m["id"])
                    if q and not q["ok"]:
                        label.append(" ✗", style="bold red")
                    cnode.add_leaf(label, data={"meeting": m["id"], "year": y, "council": c})
            if self.year == y and self.council is None and councils:
                self.council = councils[0]
        if self.meeting_id and self.db.meeting(self.meeting_id):
            self.show_meeting(self.meeting_id)
        else:
            self.show_year(self.year, self.council)

    @on(Tree.NodeHighlighted)
    def _highlight(self, event: Tree.NodeHighlighted) -> None:
        data = event.node.data or {}
        if "meeting" in data:
            if data["meeting"] != self.meeting_id:
                self.show_meeting(data["meeting"])
            return
        year = data.get("year")
        if year is None:
            return
        council = data.get("council") or (self.db.councils(year) or [None])[0]
        if self.meeting_id is not None or (year, council) != (self.year, self.council):
            self.show_year(year, council)

    @staticmethod
    def _signed(signed_at: str | None) -> str:
        if not signed_at:
            return ""
        day, _, hm = signed_at.partition("T")
        return f"{iso_to_br(day)} {hm}"

    def _status_words(self, status: str) -> str:
        """Words a status answers to in the filter (code and plain name)."""
        names = {PRESENT: "P presente voto", PRESENT_VOICE: "V presente voz",
                 ABSENT: "F falta ausente", NOT_EXPECTED: ""}
        if status == self.db.late_code:
            return f"{status} tardia late"
        return names.get(status, f"{status} justificada")

    def apply_filter(self) -> None:
        self._redraw_keep_cursor()

    def _filter_target(self):
        return self.query_one("#grid", DataTable)

    def _legend(self) -> None:
        """Symbols and rules, shown together with the keys (?)."""
        lc = self.db.late_code
        self.query_one("#legend", Static).update(
            "[b green]09:25[/]=signed at  [green]v09:25[/]=apenas voz  "
            f"[b magenta]{lc}[/]=late  [green]10/12✓[/]=late, accepted  "
            "[b red]F[/]=falta  [b yellow]FER[/]=justificada  [dim]·[/]=não esperado\n"
            f"grace period: {self._grace_label()} · quorum: {self.db.quorum_rule} · "
            "h/l: tree ↔ grid · s: settings")

    def _below_quorum(self, meetings) -> str:
        bad = []
        for m in meetings:
            q = self.db.quorum(m["id"])
            if q and not q["ok"]:
                num = "s/n" if m["number"] is None else m["number"]
                bad.append(f"{num} ({q['signed']}/{q['required']})")
        return f" · [b red]✗ no quorum: {', '.join(bad)}[/]" if bad else " · [green]✓ quorum[/]"

    def _grace_label(self) -> str:
        from .db import format_grace

        g = self.db.grace_hours
        return "meeting day only (s to change)" if g == 0 else f"{format_grace(g)} after the meeting day"

    @staticmethod
    def _name_width(employees) -> int:
        return min(45, max((len(e["name"]) for e in employees), default=10))

    @on(VimTree.RightEdge)
    def _to_grid(self) -> None:
        self._switch_pane(self.query_one("#grid", DataTable))

    @on(VimDataTable.LeftEdge)
    def _to_tree(self) -> None:
        self._switch_pane(self.query_one(Tree))

    def _switch_pane(self, target) -> None:
        """h/l between tree and grid; a maximized pane hands over to the other."""
        if self.maximized is not None:
            self.maximize(target, container=False)
        target.focus()

    # -- year grid ---------------------------------------------------------

    def _cell(self, status: str, detail: dict | None) -> Text:
        """Grid cell: the signing time for people present, else the status."""
        if status == self.db.late_code and detail and detail.get("late"):
            return Text(status, style="bold magenta")
        if status in (PRESENT, PRESENT_VOICE) and detail and detail.get("signed_at"):
            day, _, hm = detail["signed_at"].partition("T")
            prefix = "v" if status == PRESENT_VOICE else ""
            if detail.get("late"):  # late but accepted: show the day it was signed
                return Text(f"{prefix}{day[8:10]}/{day[5:7]}✓", style="green")
            return Text(f"{prefix}{hm}", style="bold green" if status == PRESENT else "green")
        return status_text(status)

    def show_year(self, year: int, council: str | None = None) -> None:
        council = council or (self.db.councils(year) or [None])[0]
        self.year, self.council, self.meeting_id = year, council, None
        meetings, rows = self.db.year_matrix(year, council)
        if self.only_absent:
            rows = [r for r in rows if r["absent"] or r["justified"]]
        conditions, _ = filters.parse(self.filter_text)
        rows = [r for r in rows
                if all(c.holds(r) for c in conditions) and self.matches(
                    r["employee"]["matricula"] or "externo", r["employee"]["name"],
                    r["employee"]["cargo"], *(self._status_words(c) for c in r["cells"]))]
        table = self.query_one(DataTable)
        table.clear(columns=True)
        table.cursor_type = "cell"
        table.add_column("Matrícula", key="matricula")
        table.add_column("Nome", key="name", width=self._name_width(r["employee"] for r in rows))
        for m in meetings:
            num = "s/n" if m["number"] is None else str(m["number"])
            table.add_column(f"{num}\n{iso_to_br(m['date'])[:5]}", key=f"m{m['id']}")
        for label, key in (("Pres.", "present"), ("Tard.", "late"), ("Just.", "justified"),
                           ("Faltas", "absent")):
            table.add_column(label, key=key)
        for r in rows:
            e = r["employee"]
            table.add_row(e["matricula"] or "externo", e["name"],
                          *(self._cell(c, d) for c, d in zip(r["cells"], r["details"])),
                          r["present"],
                          Text(str(r["late"]), style="bold magenta" if r["late"] else ""),
                          r["justified"],
                          Text(str(r["absent"]), style="bold red" if r["absent"] else ""),
                          key=str(e["id"]))
        late = sum(r["late"] for r in rows)
        lc = self.db.late_code
        self.query_one("#info", Static).update(
            f"[b]{exporting.short_council(council or '')} {year}[/b] · {len(meetings)} meetings"
            f"{' · only absences' if self.only_absent else ''}"
            f"{f' · [b magenta]{late} {lc} to review[/]' if late else ''}"
            f"{self._below_quorum(meetings)}"
            + (f" · [b]{' and '.join(map(str, conditions))}[/b]: {len(rows)} people"
               if conditions else ""))
        self._legend()

    # -- single meeting ---------------------------------------------------

    def show_meeting(self, meeting_id: int) -> None:
        m = self.db.meeting(meeting_id)
        if m is None:
            return
        self.meeting_id, self.year, self.council = meeting_id, m["year"], m["council"]
        rows = self.db.status(meeting_id)
        counts = {k: 0 for k in ("p", "v", "f", "j", "late")}
        lc = self.db.late_code
        for r in rows:
            s = r["status"]
            key = {PRESENT: "p", PRESENT_VOICE: "v", ABSENT: "f", lc: "late"}.get(s, "j")
            counts[key] += 1
        if self.only_absent:
            rows = [r for r in rows if r["status"] not in (PRESENT, PRESENT_VOICE)]
        rows = [r for r in rows if self.matches(
            r["employee"]["matricula"] or "externo", r["employee"]["name"],
            r["role"] or r["employee"]["cargo"], self._status_words(r["status"]),
            r["note"], self._signed(r["signed_at"]))]
        codes = {c["code"]: c["description"] for c in self.db.codes()}
        lc = self.db.late_code
        table = self.query_one(DataTable)
        table.clear(columns=True)
        table.cursor_type = "row"
        table.add_column("Sit.", key="status")
        table.add_column("Matrícula", key="matricula")
        table.add_column("Nome", key="name", width=self._name_width(r["employee"] for r in rows))
        table.add_column("Assinatura (data e hora)", key="signed")
        for label, key in (("Cargo/Função", "role"), ("Justificativa", "just")):
            table.add_column(label, key=key)
        for r in rows:
            e = r["employee"]
            just = f"{r['code']} – {codes.get(r['code'], '')}" if r["code"] else ""
            if r.get("late") and r.get("review") == "P":
                just = "assinatura tardia aceita como presença"
            elif r.get("late") and r.get("review") == "F":
                just = "assinatura tardia contada como falta"
            if r["note"]:
                just += f" ({r['note']})"
            signed = Text(self._signed(r["signed_at"]))
            if r.get("late"):
                signed.stylize("bold magenta")
                signed.append(" tardia")
            sit = (Text(r["status"], style="bold magenta") if r["status"] == lc
                   else status_text(r["status"]))
            table.add_row(sit, e["matricula"] or "externo", e["name"],
                          signed, r["role"] or e["cargo"], just, key=str(e["id"]))
        docs = ", ".join(f"SEI {d['sei']} ({'voz e voto' if d['right_kind'] == 'voz_voto' else 'voz'}:"
                         f" {d['signatures']})" for d in self.db.documents(meeting_id))
        if m["number"] is None:
            title = f"[b]{m['council']}[/b] — {iso_to_br(m['date'])}"
        else:
            title = (f"[b]Sessão {m['session_type']} nº {m['number']}/{m['year']}[/b] — "
                     f"{iso_to_br(m['date'])} — {m['council']}")
        others = [o for o in self.db.meetings(m["year"], m["council"])
                  if o["id"] != m["id"] and o["number"] is not None and o["number"] == m["number"]]
        warn = ""
        if others:
            warn = ("\n[b red]⚠ Another document also says nº "
                    f"{m['number']}/{m['year']} ({', '.join(iso_to_br(o['date']) for o in others)}, "
                    "different process) — press e to correct the number.[/]")
        absences = (f" · [b yellow]{counts['j']}[/] justificadas · [b red]{counts['f']}[/] faltas"
                    if m["track_absences"] else " · absences not counted for this meeting")
        late = (f" · [b magenta]{counts['late']} {lc}[/] (late signatures to review: c)"
                if counts["late"] else "")
        q = self.db.quorum(meeting_id)
        if q:
            mark = "[b green]✓ quorum[/]" if q["ok"] else "[b red]✗ BELOW QUORUM[/]"
            extra = f", +{q['others']} not counted (externals/non-members)" if q["others"] else ""
            quorum = (f"\n{mark}: {q['signed']} on-time signatures of {q['base']} members, "
                      f"{q['required']} required ({q['rule']}){extra}")
        else:
            quorum = ""
        conditions, _ = filters.parse(self.filter_text)
        if conditions:
            warn += ("\n[dim]count conditions (faltas, presenças…) apply to the year grid: "
                     "select the year in the tree[/]")
        self.query_one("#info", Static).update(
            f"{title}{quorum}\n"
            f"[b green]{counts['p']}[/] voz e voto · [b green]{counts['v']}[/] apenas voz"
            f"{absences}{late}{warn}")
        self.query_one("#legend", Static).update(
            f"Processo {m['process'] or '—'} · {docs or 'no documents'}")

    # -- actions -----------------------------------------------------------

    def _cursor_target(self) -> tuple[int, int] | None:
        """(meeting_id, employee_id) under the cursor."""
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        cell = table.coordinate_to_cell_key(table.cursor_coordinate)
        emp_id = int(cell.row_key.value)
        if self.meeting_id is not None:
            return self.meeting_id, emp_id
        col = cell.column_key.value or ""
        if not col.startswith("m"):
            self.notify("Move the cursor to a meeting column first.", severity="warning")
            return None
        return int(col[1:]), emp_id

    def action_justify(self) -> None:
        target = self._cursor_target()
        if target is None:
            return
        meeting_id, emp_id = target
        m, emp = self.db.meeting(meeting_id), self.db.employee(emp_id)
        att = self.db.attendance_row(meeting_id, emp_id)
        if att is not None:
            if self.db.is_late(att["signed_at"], m["date"]):
                self._review_late(m, emp, att)
            else:
                self.notify(f"{emp['name']} signed on the day of the meeting.", severity="warning")
            return
        current = self.db.justification(meeting_id, emp_id)
        text = editing.render_justification(
            emp["name"], f"Sessão nº {m['number']}/{m['year']} de {iso_to_br(m['date'])}",
            [(c["code"], c["description"]) for c in self.db.codes()],
            current["code"] if current else "", current["note"] if current else "")

        def parse(t: str) -> tuple[str, str]:
            code, note = editing.parse_justification(t)
            if code and code not in {c["code"] for c in self.db.codes()}:
                raise editing.EditError(f"unknown code {code!r}")
            return code, note

        result = self.app.edit_loop(text, parse)
        if result is None:
            return
        try:
            self.db.set_justification(meeting_id, emp_id, *result)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        self._redraw_keep_cursor()

    def _review_late(self, m, emp, att) -> None:
        lc = self.db.late_code
        rev = self.db.review(m["id"], emp["id"])
        label = (f"Sessão nº {m['number']}/{m['year']}" if m["number"] is not None
                 else m["council"]) + f" de {iso_to_br(m['date'])}"
        text = editing.render_review(
            emp["name"], label, self._signed(att["signed_at"]), lc,
            [(c["code"], c["description"]) for c in self.db.codes()],
            rev["decision"] if rev else "", rev["note"] if rev else "")
        valid = {c["code"] for c in self.db.codes()} | {"P", "F", ""}

        def parse(t: str) -> tuple[str, str]:
            code, note = editing.parse_justification(t)
            if code not in valid:
                raise editing.EditError(f"unknown code {code!r} (use {lc}, P, F or a justification code)")
            return code, note

        result = self.app.edit_loop(text, parse)
        if result is None:
            return
        try:
            self.db.set_review(m["id"], emp["id"], *result)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        self._redraw_keep_cursor()

    def _redraw_keep_cursor(self) -> None:
        table = self.query_one(DataTable)
        coord = table.cursor_coordinate
        if self.meeting_id is not None:
            self.show_meeting(self.meeting_id)
        elif self.year is not None:
            self.show_year(self.year, self.council)
        table.move_cursor(row=coord.row, column=coord.column)

    def action_edit_meeting(self) -> None:
        meeting_id = self.meeting_id
        if meeting_id is None:
            target = self._cursor_target()
            if target is None:
                return
            meeting_id = target[0]
        m = self.db.meeting(meeting_id)
        data = self.app.edit_loop(editing.render_meeting(dict(m)), editing.parse_meeting)
        if data:
            try:
                self.db.save_meeting(meeting_id, data)
            except Exception as exc:
                self.notify(f"Not saved: {exc}", severity="error")
                return
            self.refresh_tree()

    def action_delete_meeting(self) -> None:
        if self.meeting_id is None:
            self.notify("Select a meeting in the tree first.", severity="warning")
            return
        m = self.db.meeting(self.meeting_id)
        mid = self.meeting_id

        def done(ok: bool | None) -> None:
            if ok:
                self.db.delete_meeting(mid)
                self.meeting_id = None
                self.refresh_tree()

        self.app.push_screen(ConfirmDialog(
            f"Delete meeting {m['number']}/{m['year']} with its attendance and justifications?"), done)

    def action_filter_absent(self) -> None:
        self.only_absent = not self.only_absent
        self._redraw_keep_cursor()


# --------------------------------------------------------------------------
# Justification codes
# --------------------------------------------------------------------------

class CodesScreen(SeimeScreen):
    BINDINGS = [Binding("e", "edit", "Edit codes", show=False)]

    def compose(self) -> ComposeResult:
        yield Static("[b]Justification codes[/b] · e: edit the list in your editor",
                     classes="info")
        yield FilterBar(placeholder="filter: code or description", id="filter",
                        classes="hidden filter")
        yield VimDataTable(id="codes", cursor_type="row", zebra_stripes=True)
        yield SeimeFooter()

    @property
    def db(self) -> Database:
        return self.app.db  # type: ignore[attr-defined]

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_column("Código", key="code")
        table.add_column("Descrição", key="desc")
        table.add_column("Em uso", key="used")
        self.refresh_table()
        table.focus()

    def on_screen_resume(self) -> None:
        super().on_screen_resume()
        self.refresh_table()

    def refresh_table(self) -> None:
        table = self.query_one(DataTable)
        table.clear()
        used = dict(self.db.conn.execute(
            "SELECT code, COUNT(*) FROM justifications GROUP BY code").fetchall())
        for c in self.db.codes():
            if not self.matches(c["code"], c["description"]):
                continue
            table.add_row(Text(c["code"], style="bold yellow"), c["description"],
                          used.get(c["code"], 0), key=c["code"])

    def apply_filter(self) -> None:
        self.refresh_table()

    @on(DataTable.RowSelected)
    def _selected(self) -> None:
        self.action_edit()

    def action_edit(self) -> None:
        text = editing.render_codes([(c["code"], c["description"]) for c in self.db.codes()])

        def parse(t: str):
            codes, renames = editing.parse_codes(t)
            if not codes:
                raise editing.EditError("at least one code is needed")
            return codes, renames

        result = self.app.edit_loop(text, parse)
        if result is None:
            return
        codes, renames = result
        try:
            for old, new in renames:
                self.db.rename_code(old, new)
            self.db.replace_codes(codes)
        except Exception as exc:
            self.notify(str(exc), severity="error")
        self.refresh_table()


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------

class SeimeApp(App):
    TITLE = f"SEIME {__version__}"
    CSS_PATH = "seime.tcss"
    MODES = {"employees": EmployeesScreen, "attendance": AttendanceScreen, "codes": CodesScreen}
    BINDINGS = [
        # The bottom bar shows only these five; "?" lists all the others.
        Binding("1", "switch_mode('employees')", "Employees"),
        Binding("2", "switch_mode('attendance')", "Attendance"),
        Binding("3", "switch_mode('codes')", "Codes"),
        Binding("question_mark", "toggle_keys", "Keys"),
        Binding("q", "quit", "Quit"),
        Binding("i", "import('employees')", "Import employees", show=False),
        Binding("a", "import('attendance')", "Import attendance", show=False),
        Binding("x", "export", "Export", show=False),
        Binding("s", "settings", "Settings", show=False),
        Binding("z", "toggle_maximize", "Maximize / restore", show=False),
    ]

    show_keys = False

    def __init__(self, db: Database, theme: str | None = None) -> None:
        super().__init__()
        self.db = db
        self.requested_theme = theme or os.environ.get("SEIME_THEME") or None

    def on_mount(self) -> None:
        if self.requested_theme:
            if self.requested_theme in self.available_themes:
                self.theme = self.requested_theme
            else:
                self.notify(f"Unknown theme {self.requested_theme!r}; run 'seime --list-themes'",
                            severity="warning")
        self.switch_mode("employees")

    def action_toggle_maximize(self) -> None:
        """z: the focused pane fills the screen (z or Esc restores it)."""
        screen = self.screen
        if screen.maximized is not None:
            screen.minimize()
        else:
            screen.action_maximize()

    # "?" is the same as Ctrl+P → Keys: Textual's key panel. Showing it also
    # shows the legends (class -keys), whichever way it was opened.

    def action_toggle_keys(self) -> None:
        if self.screen.query("HelpPanel"):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    def action_show_help_panel(self) -> None:
        super().action_show_help_panel()
        self.show_keys = True
        self.screen.set_class(True, "-keys")

    def action_hide_help_panel(self) -> None:
        super().action_hide_help_panel()
        self.show_keys = False
        self.screen.set_class(False, "-keys")

    # -- editor ------------------------------------------------------------

    def edit_text(self, text: str, suffix: str = ".txt") -> str:
        """Suspend the TUI and edit *text* in $VISUAL/$EDITOR/vim."""
        with self.suspend():
            return editing.run_editor(text, suffix)

    def edit_loop(self, text: str, parse: Callable[[str], T]) -> T | None:
        """Edit until the text parses. Returns ``None`` if the user cancelled
        (saved without changes)."""
        original = text
        while True:
            try:
                edited = self.edit_text(text, ".conf")
            except editing.EditError as exc:
                self.notify(str(exc), severity="error")
                return None
            if edited == text:
                if text != original:
                    self.notify("Edit cancelled", severity="warning")
                return None
            try:
                return parse(edited)
            except editing.EditError as exc:
                body = "\n".join(l for l in edited.splitlines() if not l.startswith("# ERROR:"))
                text = f"# ERROR: {exc}\n# Fix it and save, or quit without saving to cancel.\n{body}\n"

    # -- settings ----------------------------------------------------------

    def action_settings(self) -> None:
        from .db import format_grace

        before = self.db.grace_hours
        before_q = self.db.quorum_rule
        data = self.edit_loop(editing.render_settings(format_grace(before), before_q),
                              editing.parse_settings)
        if not data:
            return
        self.db.set_grace_hours(data["grace_hours"])
        self.db.set_quorum_rule(data["quorum"])
        if data["grace_hours"] != before:
            self.notify(f"Grace period: {format_grace(data['grace_hours'])} after the meeting day")
        if data["quorum"] != before_q:
            self.notify(f"Quorum: {data['quorum']}")
        self._refresh_current()

    # -- import ------------------------------------------------------------

    def action_import(self, kind: str = "auto") -> None:
        def done(result: tuple[str, str] | None) -> None:
            if result:
                self.run_import(*result)

        self.push_screen(ImportDialog(kind), done)

    @work(thread=True, exclusive=True, group="import")
    def run_import(self, spec: str, kind: str) -> None:
        paths = expand_paths(spec)
        if not paths:
            self.call_from_thread(self.notify, f"No PDF found at {spec}", severity="error")
            return
        jobs: list[tuple[DocKind, Path]] = []
        for p in paths:
            try:
                k = detect_kind(p)
            except Exception as exc:
                self.call_from_thread(self.notify, f"{p.name}: {exc}", severity="error")
                continue
            if kind != "auto" and k.value != kind:
                self.call_from_thread(
                    self.notify, f"{p.name}: looks like {k.value}, not {kind} — skipped",
                    severity="warning")
                continue
            jobs.append((k, p))
        # Employees first, so that attendance signatures can be matched to them.
        jobs.sort(key=lambda j: j[0] != DocKind.EMPLOYEES)
        db = Database(self.db.path)  # sqlite objects are per-thread
        try:
            for k, p in jobs:
                try:
                    if k == DocKind.EMPLOYEES:
                        res = db.import_employees(parse_employees(p))
                    elif k == DocKind.ATTENDANCE:
                        res = db.import_attendance(parse_attendance(p), str(p))
                    else:
                        self.call_from_thread(self.notify, f"{p.name}: unknown document — skipped",
                                              severity="warning")
                        continue
                except (ParseError, Exception) as exc:
                    self.call_from_thread(self.notify, f"{p.name}: {exc}", severity="error")
                    continue
                self.call_from_thread(self.notify, f"{p.name}: {res.summary()}", timeout=8)
                for w in res.warnings or []:
                    self.call_from_thread(self.notify, f"{p.name}: {w}", severity="warning", timeout=10)
        finally:
            db.close()
        self.call_from_thread(self._refresh_current)

    def _refresh_current(self) -> None:
        screen = self.screen
        if isinstance(screen, AttendanceScreen):
            screen.refresh_tree()
        elif hasattr(screen, "refresh_table"):
            screen.refresh_table()

    # -- export ------------------------------------------------------------

    def action_export(self) -> None:
        screen = self.screen
        year = None
        if isinstance(screen, AttendanceScreen):
            what, year = "attendance-year", screen.year
        elif isinstance(screen, CodesScreen):
            what = "codes"
        else:
            what = "employees"

        def done(result: tuple[str, str] | None) -> None:
            if not result:
                return
            choice, path = result
            y = None
            council = None
            if choice == "attendance-year":
                if year is None:
                    self.notify("Select a year on the attendance screen first.", severity="error")
                    return
                choice, y = "attendance", year
                council = screen.council if isinstance(screen, AttendanceScreen) else None
            try:
                files = exporting.export(self.db, path, choice, y, council)
            except Exception as exc:
                self.notify(f"Export failed: {exc}", severity="error")
                return
            self.notify("Exported: " + ", ".join(str(f) for f in files), timeout=10)

        folder = str(exporting.export_dir()).replace(str(Path.home()), "~", 1)
        self.push_screen(ExportDialog(what, f"-{year}" if year else "", folder), done)
