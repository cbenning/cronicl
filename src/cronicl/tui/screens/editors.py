"""Editors for one field, chosen by the field's kind: plain text, long text, dates, choices, places, people."""
from __future__ import annotations

from collections.abc import Callable

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.markup import escape
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, TextArea
from textual.widgets.option_list import Option

from ...core.catalog import COUPLE_EVENT_TYPES, EVENT_TYPES, FIELDS, Field
from ...core.dates import format_date, is_unknown, parse_date, parse_span
from ...core.relations import ancestors as relations_ancestors
from ...core.relations import descendants as relations_descendants
from ...core.search import tokenize
from ..widgets import dialog_room, fit


def catalog_key(path: tuple) -> str | None:
    """The catalog entry for a path in a record: ('a','events',1,'type') is 'events[].type'; a bare birth is 'birth.date'."""
    steps = path[1:]
    out = ""
    for step in steps:
        out += "[]" if isinstance(step, int) else (("." if out else "") + step)
    if out in ("birth", "death"):
        out += ".date"
    if out.endswith("[]") and out[:-2] in FIELDS:
        out = out[:-2]  # an item of parents, name.also, cite: the list's own entry
    return out if out in FIELDS else None


def title_of(path: tuple) -> str:
    return " · ".join(str(step) for step in path[1:] if isinstance(step, str))


class _Base(ModalScreen):
    CSS_CLASSES = "editor"

    def __init__(self, title: str, value: str = "") -> None:
        super().__init__()
        self.heading, self.value = title, value

    def action_cancel(self) -> None:
        self.dismiss(None)


class TextEditor(_Base):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, value: str = "", hint: str = "Enter saves · empty removes the field · Esc cancels") -> None:
        super().__init__(title, value)
        self.hint = hint

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(Content(self.heading), classes="dialog-title")
            yield Input(value=self.value, id="value")
            yield Label(self.hint, classes="hint")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip())


class LongTextEditor(_Base):
    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("ctrl+s", "save", "Save")]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label(Content(self.heading), classes="dialog-title")
            yield TextArea(self.value, id="area")
            yield Label("Ctrl+S saves · Esc cancels", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#area", TextArea).focus()

    def action_save(self) -> None:
        self.dismiss(self.query_one("#area", TextArea).text.strip("\n"))

    def has_typed_text(self) -> bool:
        return was_typed_in(self.query_one("#area", TextArea).text, self.value)

    def action_cancel(self) -> None:
        confirm_discard(self, self.has_typed_text(), None)


def was_typed_in(text: str, original: str) -> bool:
    """Whether `text` in an editor differs from what it opened with. The editor rewrites mixed line endings to one
    kind, so only the lines are compared, not the endings."""
    return text.splitlines() != original.splitlines()


def confirm_discard(screen: ModalScreen, changed: bool, result) -> None:
    """Close `screen` with `result`, asking first when the text in it was changed."""
    from .modals import Confirm

    if not changed:
        screen.dismiss(result)
        return

    def answered(yes: bool) -> None:
        if yes:
            screen.dismiss(result)

    screen.app.push_screen(Confirm("Throw away what you typed?", "Discard", enter_confirms=False), answered)


DATE_EXAMPLES = (
    "Year, month or day: 1850 · 1850-03 · 1850-03-15\n"
    "Not sure: ABT 1850 · BEF 1920 · AFT 1880 · BET 1880 AND 1890\n"
    "Lasting: FROM 1900 TO 1950 · or unknown if it happened but you do not know when"
)

_TEMPLATES = {"f2": ("ABT ", None), "f3": ("BEF ", None), "f4": ("AFT ", None), "f5": ("BET  AND ", 4), "f6": ("FROM  TO ", 5), "f7": ("unknown", None)}


class DateEditor(_Base):
    BINDINGS = [Binding("escape", "cancel", "Cancel")] + [Binding(k, f"template('{k}')", show=False) for k in _TEMPLATES]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(Content(self.heading), classes="dialog-title")
            yield Input(value=self.value, placeholder="1850-03-15", id="value")
            yield Label("", id="reading")
            yield Label(DATE_EXAMPLES, id="examples", classes="hint")
            yield Label("F2 about · F3 before · F4 after · F5 between · F6 from-to · F7 unknown · Enter saves", classes="hint")

    def on_mount(self) -> None:
        self._read(self.value)

    def _read(self, text: str) -> None:
        text = text.strip()
        reading = self.query_one("#reading", Label)
        if not text:
            reading.update("[dim]empty: the field is removed[/dim]")
        elif parse_date(text) is not None or parse_span(text) is not None or is_unknown(text):
            reading.update(f"[green]{escape(format_date(text))}[/green]")
        else:
            reading.update("[red]not a date I can read[/red] [dim](it is still saved, as text)[/dim]")

    def on_input_changed(self, event: Input.Changed) -> None:
        self._read(event.value)

    def action_template(self, key: str) -> None:
        text, cursor = _TEMPLATES[key]
        box = self.query_one("#value", Input)
        box.value = text
        box.cursor_position = len(text) if cursor is None else cursor

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip())


class ChoiceEditor(_Base):
    """A list of options. With `free` the owner may also type their own value (shown first as Use "…")."""

    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("down", "move(1)", show=False), Binding("up", "move(-1)", show=False)]

    def __init__(self, title: str, options: list[tuple[str, str]], value: str = "", free: bool = False, blank: str | None = None) -> None:
        super().__init__(title, value)
        self.options, self.free, self.blank = options, free, blank  # [(value, description)]; `blank` labels a "none" row
        self._values: list[str] = []

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall"):
            yield Label(Content(self.heading), classes="dialog-title")
            if self.free:
                yield Input(value="", placeholder="type to search, or type a value of your own", id="typed")
            yield OptionList(id="choices")
            yield Label("Enter keeps what you typed · ↓ picks a match · Esc cancels" if self.free else "Enter picks · Esc cancels", classes="hint")

    def on_mount(self) -> None:
        self._fill("")
        (self.query_one("#typed", Input) if self.free else self.query_one("#choices", OptionList)).focus()

    def _fill(self, typed: str) -> None:
        words = tokenize(typed)
        choices = self.query_one("#choices", OptionList)
        choices.clear_options()
        self._values = []
        rows: list[Option] = []
        if self.blank and not typed.strip():
            self._values.append("")
            rows.append(Option(Text(self.blank, style="dim"), id="blank"))
        if self.free and typed.strip():
            self._values.append(typed.strip())
            rows.append(Option(Text(f'Use "{typed.strip()}"'), id="use"))
        matches = 0
        for value, note in self.options:
            hay = " ".join(tokenize(f"{value} {note}"))
            if all(w in hay for w in words):
                self._values.append(value)
                label = Text(no_wrap=True)
                label.append(value)
                if note:
                    label.append(f"  {note}", style="dim")
                rows.append(Option(fit(label, dialog_room(self.app)), id=f"v{len(self._values) - 1}"))
                matches += 1
        choices.add_options(rows)
        if rows:
            # Enter keeps what was typed unless it is exactly one of the options ("Lon" must not become "London, England").
            # Differing only in case still counts, and takes the list's spelling, except for the value being edited:
            # typing that over itself in another case is a correction.
            exact = None
            if self.free and typed.strip():
                words = typed.strip()
                options = [(i, v) for i, v in enumerate(self._values) if i > 0]
                exact = next((i for i, v in options if v == words), None)
                if exact is None:
                    exact = next((i for i, v in options if v != self.value and v.casefold() == words.casefold()), None)
            choices.highlighted = exact or 0
        elif not typed.strip():
            choices.highlighted = None
        if not typed.strip() and self.value in [v for v, _ in self.options]:
            for i, v in enumerate(self._values):
                if v == self.value:
                    choices.highlighted = i

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "typed":
            self._fill(event.value)

    def _pick(self) -> None:
        choices = self.query_one("#choices", OptionList)
        if choices.highlighted is not None and choices.option_count:
            self.dismiss(self._values[choices.highlighted])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._pick()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._pick()

    def action_move(self, step: int) -> None:
        choices = self.query_one("#choices", OptionList)
        if choices.option_count:
            current = choices.highlighted if choices.highlighted is not None else -1
            choices.highlighted = max(0, min(choices.option_count - 1, current + step))


class PeoplePicker(_Base):
    """Pick a person (by name), or "New person…". Returns the id, or NEW (None when cancelled, or when `on_pick` closed it)."""

    NEW = "__new__"
    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("down", "move(1)", show=False), Binding("up", "move(-1)", show=False)]

    def __init__(
        self,
        title: str,
        family,
        exclude: set[str],
        allow_new: bool = True,
        current: str = "",
        on_pick: Callable[[str], bool | None] | None = None,
    ) -> None:
        """With `on_pick` the picker stays open for more picks: Enter calls it with the id and it answers True to close
        (the picker then dismisses with None), False to stay open, or None when the pick failed (nothing is recorded).
        Picked people leave the list. Without `on_pick` one pick dismisses the picker with the id."""
        super().__init__(title, current)
        self.family, self.exclude, self.allow_new, self.on_pick = family, exclude, allow_new, on_pick
        self.picked: list[str] = []

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall"):
            yield Label(Content(self.heading), classes="dialog-title")
            yield Input(placeholder="Find a person…", id="people-query")
            yield Label("", id="people-added", classes="hint")
            yield OptionList(id="people")
            yield Label("Enter adds · Esc done" if self.on_pick else "Enter picks · Esc cancels", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#people-query", Input).focus()
        self.query_one("#people-added", Label).display = False
        self._fill("")

    def _fill(self, query: str, *, highlight: bool = True) -> None:
        from .finder import row_text

        people = self.query_one("#people", OptionList)
        people.clear_options()
        rows = self.family.rows(query, limit=200, exclude=self.exclude)
        options = [Option(row_text(r, dialog_room(self.app)), id=r.id) for r in rows]
        if self.allow_new:
            options.append(Option("＋ New person…", id=self.NEW))
        people.add_options(options)
        people.highlighted = 0 if options and highlight else None

    def on_input_changed(self, event: Input.Changed) -> None:
        self._fill(event.value)

    def _pick(self) -> None:
        people = self.query_one("#people", OptionList)
        if people.highlighted is None or not people.option_count:
            return
        pid = people.get_option_at_index(people.highlighted).id
        if self.on_pick is None or pid == self.NEW:
            self.dismiss(pid)
            return
        done = self.on_pick(pid)
        if done is None:
            return
        self.exclude.add(pid)
        self.picked.append(pid)
        if done:
            self.dismiss(None)
            return
        added = self.query_one("#people-added", Label)
        added.update(Content("Added: " + ", ".join(self.family.name_of(p) for p in self.picked)))
        added.display = True
        query = self.query_one("#people-query", Input)
        if query.value:
            with query.prevent(Input.Changed):
                query.value = ""  # typing a name then Enter picks them; the next Enter must not land on "New person…"
        # Refilled now, not when a queued Changed arrives, and with nobody highlighted: an Enter queued behind this one
        # (a slow stage, a key held down) must not pick whoever sorts first. Typing or the arrow keys highlight again.
        self._fill("", highlight=False)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._pick()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._pick()

    def action_move(self, step: int) -> None:
        people = self.query_one("#people", OptionList)
        if people.option_count:
            current = people.highlighted if people.highlighted is not None else -1
            people.highlighted = max(0, min(people.option_count - 1, current + step))


def descendants(family, pid: str) -> set[str]:
    """Everyone below `pid` through any parent link, birth or adoptive."""
    return relations_descendants(family.relations, pid)


def ancestors(family, pid: str) -> set[str]:
    """Everyone above `pid` through any parent link, birth or adoptive."""
    return relations_ancestors(family.relations, pid)


def editor_for(app, record_key: str, path: tuple, value: str):
    """The editor screen for the field at `path`, or None when the row is not a field the editors know."""
    key = catalog_key(path)
    if key is None:
        return None
    field: Field = FIELDS[key]
    title = title_of(path) or key
    family = app.family
    kind = field.kind
    couple = "+" in record_key
    if key == "events[].type":
        types = COUPLE_EVENT_TYPES if couple else EVENT_TYPES
        return ChoiceEditor(title, [(slug, note) for slug, note in types.items()], value, free=True)
    if kind == "choice":
        return ChoiceEditor(title, [(c, "") for c in field.choices or ()], value)
    if kind == "flag":
        return ChoiceEditor(title, [("true", field.description)], value)
    if kind == "date":
        return DateEditor(title, value)
    if kind == "longtext":
        return LongTextEditor(title, value)
    if kind == "place":
        return ChoiceEditor(title, [(p, "") for p in family.places()], value, free=True, blank="(none: leave it out)")
    if kind == "file":
        return ChoiceEditor(title, [(f, "") for f in family.media_files()], value, free=True, blank="(none: leave it out)")
    if kind == "people":
        own = record_key
        others = {p for p in [*family.tree.people[own].parents, *family.tree.people[own].adoptive_parents] if p != value} if own in family.tree.people else set()
        exclude = {own} | others | descendants(family, own)
        return PeoplePicker(title, family, exclude, True, value)
    return TextEditor(title, value)
