"""Widgets with vim-style navigation."""

from __future__ import annotations

from textual.binding import Binding
from textual.containers import HorizontalGroup
from textual.message import Message
from textual.widgets import DataTable, Footer, Tree
from textual.widgets._footer import FooterKey

# Shared motions, hidden from the footer (they are documented in the README
# and in the help line of each screen).
_MOTIONS = [
    Binding("j", "cursor_down", "Down", show=False),
    Binding("k", "cursor_up", "Up", show=False),
    Binding("g", "first", "Top", show=False),
    Binding("G", "last", "Bottom", show=False),
    Binding("ctrl+d", "half_page_down", "Half page down", show=False),
    Binding("ctrl+u", "half_page_up", "Half page up", show=False),
    Binding("ctrl+f", "page_down", "Page down", show=False),
    Binding("ctrl+b", "page_up", "Page up", show=False),
]


class VimDataTable(DataTable):
    """DataTable with h/j/k/l, g/G, Ctrl+D/U/F/B.

    ``h`` on the first column posts :class:`LeftEdge`, so a screen can move the
    focus to a pane on the left (like ``Ctrl+W h`` in vim).
    """

    BINDINGS = _MOTIONS + [
        Binding("h", "vim_left", "Left", show=False),
        Binding("l", "cursor_right", "Right", show=False),
        Binding("0", "line_start", "First column", show=False),
        Binding("dollar_sign", "line_end", "Last column", show=False),
    ]

    class LeftEdge(Message):
        pass

    def _half(self) -> int:
        return max(1, (self.scrollable_content_region.height - 1) // 2)

    def action_vim_left(self) -> None:
        if self.cursor_type in ("cell", "column") and self.cursor_coordinate.column > 0:
            self.action_cursor_left()
        else:
            self.post_message(self.LeftEdge())

    def action_first(self) -> None:
        self.move_cursor(row=0)

    def action_last(self) -> None:
        self.move_cursor(row=max(0, self.row_count - 1))

    def action_half_page_down(self) -> None:
        self.move_cursor(row=min(self.row_count - 1, self.cursor_coordinate.row + self._half()))

    def action_half_page_up(self) -> None:
        self.move_cursor(row=max(0, self.cursor_coordinate.row - self._half()))

    def action_line_start(self) -> None:
        self.move_cursor(column=0)

    def action_line_end(self) -> None:
        self.move_cursor(column=max(0, len(self.columns) - 1))


class VimTree(Tree):
    """Tree with j/k to move, h to close / go to the parent, l to open.

    ``l`` on an open node or a leaf posts :class:`RightEdge`, so a screen can
    move the focus to the pane on the right (like ``Ctrl+W l`` in vim).
    """

    BINDINGS = _MOTIONS + [
        Binding("h", "vim_left", "Close", show=False),
        Binding("l", "vim_right", "Open", show=False),
    ]

    class RightEdge(Message):
        pass

    def action_vim_left(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.allow_expand and node.is_expanded:
            node.collapse()
        elif node.parent is not None and node.parent is not self.root:
            self.move_cursor(node.parent)

    def action_vim_right(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.allow_expand and not node.is_expanded:
            node.expand()
        else:
            self.post_message(self.RightEdge())

    def action_first(self) -> None:
        self.cursor_line = 0

    def action_last(self) -> None:
        self.cursor_line = max(0, self.last_line)

    def action_half_page_down(self) -> None:
        self.cursor_line = min(self.last_line, self.cursor_line + max(1, self.size.height // 2))

    def action_half_page_up(self) -> None:
        self.cursor_line = max(0, self.cursor_line - max(1, self.size.height // 2))


class SeimeFooter(Footer):
    """Footer with the screen keys on the left and ``? Keys  q Quit`` on the right."""

    RIGHT_KEYS = ("question_mark", "q")

    def __init__(self) -> None:
        super().__init__(compact=True, show_command_palette=False)

    def compose(self):
        right = []
        for widget in super().compose():
            if isinstance(widget, FooterKey) and widget.key in self.RIGHT_KEYS:
                right.append(widget)
            else:
                yield widget
        if right:
            right.sort(key=lambda w: self.RIGHT_KEYS.index(w.key))
            with HorizontalGroup(classes="right-keys"):
                yield from right
