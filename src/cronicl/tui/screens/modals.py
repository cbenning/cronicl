"""Small dialogs: a message, a yes/no question, a one-line prompt."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static


class Message(ModalScreen[None]):
    BINDINGS = [Binding("escape,enter", "close", "Close")]

    def __init__(self, text: str, title: str = "") -> None:
        super().__init__()
        self.text, self.heading = text, title

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            if self.heading:
                yield Label(Content(self.heading), classes="dialog-title")
            yield Static(Content(self.text), id="message-text")
            yield Label("Enter closes", classes="hint")

    def action_close(self) -> None:
        self.dismiss(None)


class Confirm(ModalScreen[bool]):
    """A yes/no question. Enter answers yes, or no when `enter_confirms` is off (a question about throwing text away)."""

    BINDINGS = [Binding("y", "yes", "Yes"), Binding("n,escape", "no", "No"), Binding("enter", "enter", show=False)]

    def __init__(self, text: str, yes: str = "Yes", title: str = "", enter_confirms: bool = True) -> None:
        super().__init__()
        self.text, self.yes_label, self.heading, self.enter_confirms = text, yes, title, enter_confirms

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            if self.heading:
                yield Label(Content(self.heading), classes="dialog-title")
            yield Static(Content(self.text), id="confirm-text")
            hint = f"y / Enter: {self.yes_label}    n / Esc: cancel" if self.enter_confirms else f"y: {self.yes_label}    n / Esc / Enter: cancel"
            yield Label(hint, classes="hint")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_enter(self) -> None:
        self.dismiss(self.enter_confirms)

    def action_no(self) -> None:
        self.dismiss(False)


class Prompt(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, question: str, value: str = "", placeholder: str = "") -> None:
        super().__init__()
        self.question, self.value, self.placeholder = question, value, placeholder

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(Content(self.question), classes="dialog-title")
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt-input")
            yield Label("Enter accepts    Esc cancels", classes="hint")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)
