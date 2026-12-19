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
        from textual.widgets import Footer

        table = app.screen.query_one(DataTable)
        assert table.row_count == 3  # active employees only
        footer = app.screen.query_one(Footer)
        assert footer.display is False          # minimal: keys hidden
        await pilot.press("question_mark")
        assert footer.display is True
        await pilot.press("2")
        await pilot.pause()
        assert app.screen.query_one(Footer).display is True  # state follows the screens
        await pilot.press("question_mark", "1")
        await pilot.pause()
        assert footer.display is False
        await pilot.press("t")
        assert table.row_count == 4  # + external signer

        # vim motions on the employee table
        await pilot.press("j", "j")
        assert table.cursor_coordinate.row == 2
        await pilot.press("k")
        assert table.cursor_coordinate.row == 1
        await pilot.press("G")
        assert table.cursor_coordinate.row == 3
        await pilot.press("g")
        assert table.cursor_coordinate.row == 0

        # search: / opens it, Esc clears and returns to the table
        await pilot.press("slash", "j", "o", "a")
        assert table.row_count == 1
        await pilot.press("escape")
        assert table.has_focus and table.row_count == 4

        await pilot.press("2")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, AttendanceScreen)
        assert screen.year == 2026
        tree = screen.query_one(Tree)
        grid = screen.query_one("#grid", DataTable)
        assert tree.has_focus

        # tree: year → council → meeting; j j to the meeting
        await pilot.press("j", "j")
        await pilot.pause()
        m = db.meetings()[0]
        assert screen.meeting_id == m["id"]
        await pilot.press("l")
        assert grid.has_focus and grid.cursor_type == "row"
        await pilot.press("h")
        assert tree.has_focus
        await pilot.press("k", "k")
        await pilot.pause()
        assert screen.meeting_id is None and screen.year == 2026

        # h closes the year, l opens it, l again enters the year grid
        await pilot.press("h")
        assert not tree.cursor_node.is_expanded
        await pilot.press("l")
        assert tree.cursor_node.is_expanded
        await pilot.press("l")
        assert grid.has_focus and grid.cursor_type == "cell"
        assert "08:00" in str(grid.get_cell_at((grid.get_row_index(
            str(db.find_person("Ana Maria Souza")["id"])), 2)))  # signing time in the cell

        # l, l to the meeting column, j down to João, c justifies
        joao = db.find_person("João Pereira")
        await pilot.press("l", "l")
        assert grid.cursor_coordinate.column == 2
        for _ in range(grid.get_row_index(str(joao["id"]))):
            await pilot.press("j")
        await pilot.press("c")
        await pilot.pause()
        assert edits and "Justification for JOÃO PEREIRA" in edits[-1]
        assert db.justification(m["id"], joao["id"])["code"] == "FER"
        # h walks left, then past the first column back into the tree
        await pilot.press("h", "h", "h")
        assert tree.has_focus

        await pilot.press("3")
        await pilot.pause()
        assert app.screen.query_one(DataTable).row_count >= 7

        await pilot.press("a")
        await pilot.pause()
        assert isinstance(app.screen, ImportDialog)
        await pilot.press("escape")
