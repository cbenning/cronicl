"""The raw pane: one record's YAML as text, for anything the field editors do not cover."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Label, TextArea

from ...core.recordedit import EditRefused, record_text, replace_record
from ..session import Unreadable
from .editors import confirm_discard, was_typed_in


class RawScreen(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("ctrl+s", "save", "Save")]

    def __init__(self, session, key: str, source: str) -> None:
        super().__init__()
        self.session, self.key, self.source = session, key, source

    def compose(self) -> ComposeResult:
        self.original = record_text(self.session.staged[self.source], self.key)
        with Vertical(classes="dialog wide tall"):
            yield Label(Content(f"{self.key}  ·  {self.source}"), classes="dialog-title")
            yield TextArea(self.original, id="area", language="yaml")
            yield Label("", id="raw-error")
            yield Label("Ctrl+S saves (the record is checked first) · Esc cancels", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#area", TextArea).focus()

    def action_save(self) -> None:
        text = self.query_one("#area", TextArea).text
        try:
            new = replace_record(self.session.staged[self.source], self.key, text)
        except EditRefused as exc:
            self.query_one("#raw-error", Label).update(f"[b red]Cannot save:[/] {escape(str(exc))}")
            return
        if new != self.session.staged[self.source]:
            try:
                self.session.stage(self.source, new)
            except Unreadable as exc:
                self.query_one("#raw-error", Label).update(f"[b red]Cannot save:[/] {escape(str(exc))}")
                return
        self.dismiss(True)

    def has_typed_text(self) -> bool:
        return was_typed_in(self.query_one("#area", TextArea).text, self.original)

    def action_cancel(self) -> None:
        confirm_discard(self, self.has_typed_text(), False)
