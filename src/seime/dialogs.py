"""Modal dialogs."""

from __future__ import annotations

import glob
import os

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import Input, Label, Select


class PathSuggester(Suggester):
    """Complete file-system paths (accepts ~)."""

    def __init__(self, pdf_only: bool = False) -> None:
        super().__init__(use_cache=False, case_sensitive=True)
        self.pdf_only = pdf_only

    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        expanded = os.path.expanduser(value)
        matches = sorted(glob.glob(glob.escape(expanded) + "*"))
        for m in matches:
            if os.path.isdir(m):
                m += os.sep
            elif self.pdf_only and not m.lower().endswith(".pdf"):
                continue
            if value.startswith("~"):
                m = "~" + m[len(os.path.expanduser("~")):]
            if m != value:
                return m
        return None


class ImportDialog(ModalScreen[tuple[str, str] | None]):
    """Ask for a path (file, directory or glob) and the kind of document."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, kind: str = "auto") -> None:
        super().__init__()
        self.kind = kind

    def compose(self) -> ComposeResult:
        title = {"employees": "Import staff report", "attendance": "Import attendance lists"}
        with Vertical(classes="dialog"):
            yield Label(title.get(self.kind, "Import PDF"), classes="title")
            yield Input(placeholder="file, folder or glob — Tab completes", id="path", compact=True,
                        suggester=PathSuggester(pdf_only=True))
            yield Select([("Detect automatically", "auto"), ("Employees (staff report)", "employees"),
                          ("Attendance (lista de presença)", "attendance")],
                         value=self.kind, allow_blank=False, id="kind", compact=True)
            yield Label("Enter: import · Esc: cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#path", Input).focus()

    def on_input_submitted(self, _: Input.Submitted) -> None:
        path = self.query_one("#path", Input).value.strip()
        if not path:
            self.app.bell()
            return
        self.dismiss((path, str(self.query_one("#kind", Select).value)))

    def action_cancel(self) -> None:
        self.dismiss(None)


EXPORT_CHOICES = [
    ("Everything (one sheet per table)", "all"),
    ("Employees", "employees"),
    ("Attendance grid (selected year)", "attendance-year"),
    ("Attendance grid (all years)", "attendance"),
    ("Attendance records (one row per person/meeting)", "records"),
    ("Signatures as printed (date and time of each, per document)", "signatures"),
    ("Quorum of each meeting", "quorum"),
    ("Justification codes", "codes"),
]


class ExportDialog(ModalScreen[tuple[str, str] | None]):
    """What to export and the file name; a bare name goes to the export folder."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, what: str = "all", suffix: str = "", folder: str = "") -> None:
        super().__init__()
        self.what = what
        self.suffix = suffix
        self.folder = folder

    def _default_name(self, what: str, ext: str = ".ods") -> str:
        return "seime-" + what.replace("attendance-year", f"attendance{self.suffix}") + ext

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Export", classes="title")
            yield Select(EXPORT_CHOICES, value=self.what, allow_blank=False, id="what", compact=True)
            yield Input(value=self._default_name(self.what), id="path", compact=True,
                        suggester=PathSuggester())
            yield Label(f"Saved in {self.folder} unless you type a folder · .ods or .csv · "
                        "Enter: export · Esc: cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#path", Input).focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        inp = self.query_one("#path", Input)
        ext = ".csv" if inp.value.lower().endswith(".csv") else ".ods"
        if inp.value.startswith("seime-"):
            inp.value = self._default_name(str(event.value), ext)

    def on_input_submitted(self, _: Input.Submitted) -> None:
        path = self.query_one("#path", Input).value.strip()
        if not path.lower().endswith((".ods", ".csv")):
            self.notify("The file name must end in .ods or .csv", severity="error")
            return
        self.dismiss((str(self.query_one("#what", Select).value), path))

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmDialog(ModalScreen[bool]):
    BINDINGS = [Binding("escape,n", "no", "No"), Binding("y", "yes", "Yes")]

    def __init__(self, question: str) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.question, classes="title")
            yield Label("y: yes · n/Esc: no", classes="hint")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class ChoiceDialog(ModalScreen[int | None]):
    """Pick one item from a list (e.g. which employee to link to)."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, options: list[tuple[str, int]]) -> None:
        super().__init__()
        self.title_text = title
        self.options = options

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.title_text, classes="title")
            yield Select(self.options, id="choice", type_to_search=True,
                         prompt="Choose (type to search)")
            yield Label("Enter: choose · Esc: cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#choice", Select).focus()

    def on_select_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, int):
            self.dismiss(int(event.value))

    def action_cancel(self) -> None:
        self.dismiss(None)
