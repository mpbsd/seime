"""Headless TUI tests (Textual's Pilot). The editor is replaced by a stub."""

from textual.widgets import DataTable, Tree

from seime.app import AttendanceScreen, SeimeApp
from seime.dialogs import ImportDialog

from .test_core import make_db


async def test_navigation_and_justify(tmp_path):
    db = make_db(tmp_path)
    app = SeimeApp(db)
    edits = []

    def fake_editor(text, suffix=".txt"):
        edits.append(text)
        return text.replace("code: \n", "code: FER\n")

    app.edit_text = fake_editor  # type: ignore[method-assign]
    async with app.run_test(size=(140, 40)) as pilot:
        table = app.screen.query_one(DataTable)
        assert table.row_count == 3  # active employees only
        await pilot.press("t")
        assert table.row_count == 4  # + external signer

        await pilot.press("2")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, AttendanceScreen)
        assert screen.year == 2026
        grid = screen.query_one("#grid", DataTable)
        # put the cursor on João's cell for the meeting column
        joao = db.find_person("João Pereira")
        grid.move_cursor(row=grid.get_row_index(str(joao["id"])), column=2)
        await pilot.press("j")
        await pilot.pause()
        assert edits and "Justification for JOÃO PEREIRA" in edits[-1]
        m = db.meetings()[0]
        assert db.justification(m["id"], joao["id"])["code"] == "FER"

        # open a meeting from the tree
        tree = screen.query_one(Tree)
        tree.focus()
        await pilot.press("down")
        await pilot.pause()
        assert screen.meeting_id == m["id"]

        await pilot.press("3")
        await pilot.pause()
        assert app.screen.query_one(DataTable).row_count >= 7

        await pilot.press("a")
        await pilot.pause()
        assert isinstance(app.screen, ImportDialog)
        await pilot.press("escape")
