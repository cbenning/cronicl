"""Sources: pick one to cite, list them all, and read or edit one with the people and facts that cite it."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.screen import ModalScreen, Screen
from textual.widgets import Footer, Input, Label, OptionList, Static
from textual.widgets.option_list import Option

from ...core.recordedit import remove, set_value
from ...core.search import match_score, tokenize
from ...core.sourceedit import Plan, plan_source_add, plan_source_attach
from ...core.sourcereport import source_rows, uses
from ...core.sources import SOURCES_FILE, is_url
from ..evidence import open_value, sources_ready, stage
from ..recordview import Row, build
from ..widgets import dialog_room, fit, room
from .editors import ChoiceEditor, TextEditor
from .modals import Confirm, Prompt

NEW = "__new__"
FIELDS = {"title": "what it is called", "author": "who made it", "publication": "the book, paper or series it is from", "repository": "where it is kept", "note": "anything else worth knowing"}


def _source_line(row: dict, width: int) -> Text:
    text = Text(no_wrap=True)
    text.append(f"{row['id']:<24.24} ", style="bold")
    text.append(f"{row['title'] or '(no title)':<36.36} ", style="")
    cites = row["citations"]
    text.append(f"{cites} citation{'' if cites == 1 else 's'}", style="dim")
    attached = row["files"] + row["links"]
    if attached:
        text.append(f"  {attached} file{'' if attached == 1 else 's'}/links", style="dim")
    return fit(text, width)


def _matches(row: dict, words: list[str]) -> bool:
    tokens = tokenize(f"{row['id']} {row['title'] or ''}")
    return all(any(match_score(w, t) > 0 for t in tokens) for w in words)


def ask_new_source(app, then) -> None:
    """Ask for a new source's title and, optionally, a file or web address; call `then(title, files, links)`."""

    if not sources_ready(app):
        return

    def titled(title) -> None:
        if not title:
            return

        def located(where) -> None:
            if where is None:
                return
            then(title, [] if not where or is_url(where) else [where], [where] if where and is_url(where) else [])

        app.push_screen(TextEditor("A file on this computer or a web address for it (optional)", ""), located)

    app.push_screen(Prompt("Title of the new source", placeholder="1851 census, Seaham"), titled)


class SourcePicker(ModalScreen):
    """Pick a source by id or title, or "New source…". Dismisses with the id, NEW, or None."""

    BINDINGS = [Binding("escape", "cancel", "Cancel"), Binding("down", "move(1)", show=False), Binding("up", "move(-1)", show=False)]

    def __init__(self, title: str, rows: list[dict]) -> None:
        super().__init__()
        self.heading, self.rows = title, rows

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall"):
            yield Label(Content(self.heading), classes="dialog-title")
            yield Input(placeholder="Find a source…", id="source-query")
            yield OptionList(id="sources")
            yield Label("Enter picks · Esc cancels", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#source-query", Input).focus()
        self._fill("")

    def _fill(self, query: str) -> None:
        words = tokenize(query)
        options = [Option(_source_line(r, dialog_room(self.app)), id=r["id"]) for r in self.rows if _matches(r, words)]
        options.append(Option("＋ New source…", id=NEW))
        sources = self.query_one("#sources", OptionList)
        sources.clear_options()
        sources.add_options(options)
        sources.highlighted = 0

    def on_input_changed(self, event: Input.Changed) -> None:
        self._fill(event.value)

    def _pick(self) -> None:
        sources = self.query_one("#sources", OptionList)
        if sources.highlighted is not None and sources.option_count:
            self.dismiss(sources.get_option_at_index(sources.highlighted).id)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._pick()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self._pick()

    def action_move(self, step: int) -> None:
        sources = self.query_one("#sources", OptionList)
        if sources.option_count:
            current = sources.highlighted if sources.highlighted is not None else -1
            sources.highlighted = max(0, min(sources.option_count - 1, current + step))

    def action_cancel(self) -> None:
        self.dismiss(None)


class SourcesScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("n", "new", "New source"),
        Binding("o", "open", "Open file"),
        Binding("question_mark", "app.help", "Help", show=False),
        Binding("ctrl+q", "app.quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static("[b]Sources[/b]", id="sources-title")
        yield OptionList(id="source-list")
        yield Label("", id="sources-empty", classes="hint")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#source-list", OptionList).focus()
        self.refresh_content()

    def on_resize(self, event) -> None:
        if self.is_mounted:
            self.refresh_content()

    def refresh_content(self) -> None:
        widget = self.query_one("#source-list", OptionList)
        keep = widget.get_option_at_index(widget.highlighted).id if widget.highlighted is not None and widget.option_count else None
        rows = source_rows(self.app.family.tree)
        self.shown = [r["id"] for r in rows]
        widget.clear_options()
        widget.add_options([Option(_source_line(r, room(self.app)), id=r["id"]) for r in rows])
        if rows:
            widget.highlighted = self.shown.index(keep) if keep in self.shown else 0
        empty = self.query_one("#sources-empty", Label)
        empty.display = not rows or self.app.family.tree.sources_broken
        empty.update("sources.yml cannot be read in full; run cronicl check" if self.app.family.tree.sources_broken else "No sources yet. n adds one.")

    def _current(self) -> str | None:
        widget = self.query_one("#source-list", OptionList)
        if widget.highlighted is None or not widget.option_count:
            return None
        return widget.get_option_at_index(widget.highlighted).id

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.app.open_source(event.option.id)

    def action_open(self) -> None:
        source = self.app.family.tree.sources.get(self._current() or "")
        refs = [ref.file or ref.url for ref in (source.files + source.links)] if source else []
        if refs:
            open_value(self.app, refs[0])
        elif source:
            self.app.notify(f"{source.id} has no file or link; open it and press a to add one", severity="warning")

    def action_new(self) -> None:
        def make(title: str, files: list[str], links: list[str]) -> None:
            before = set(self.app.family.tree.sources)
            plan = stage(self.app, lambda ws: plan_source_add(ws, title, files=files, links=links))
            if plan is None:
                return
            added = sorted(set(self.app.family.tree.sources) - before)
            if added:
                self.app.open_source(added[0])

        ask_new_source(self.app, make)

    def action_back(self) -> None:
        session = self.app.session
        if session.changed:
            self.app.review_changes(lambda result: self.app.pop_screen() if result != "back" else None)
        else:
            self.app.pop_screen()


class SourceScreen(Screen):
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("a", "add", "Add"),
        Binding("d", "delete", "Delete line"),
        Binding("o", "open", "Open"),
        Binding("question_mark", "app.help", "Help", show=False),
        Binding("ctrl+q", "app.quit", "Quit"),
    ]

    def __init__(self, source_id: str) -> None:
        super().__init__()
        self.source_id = source_id
        self.targets: dict[str, tuple] = {}

    def compose(self) -> ComposeResult:
        yield Static("", id="source-head")
        yield OptionList(id="source-record")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#source-record", OptionList).focus()
        self.refresh_content()

    def on_resize(self, event) -> None:
        if self.is_mounted:
            self.refresh_content()

    def on_screen_resume(self) -> None:
        if self.source_id not in self.app.family.tree.sources:
            self.app.call_after_refresh(self._vanish)

    def _vanish(self) -> None:
        if self is self.app.screen:
            self.app.pop_screen()

    def refresh_content(self) -> None:
        family = self.app.family
        source = family.tree.sources.get(self.source_id)
        if source is None:
            if self is self.app.screen:
                self.app.call_after_refresh(self._vanish)
            return
        from .person import row_text

        head = Text(no_wrap=True)
        head.append(source.title or "(no title)", style="bold")
        head.append(f"   {self.source_id}  {SOURCES_FILE}:{source.line}", style="dim")
        self.query_one("#source-head", Static).update(head)
        widget = self.query_one("#source-record", OptionList)
        keep = widget.get_option_at_index(widget.highlighted).id if widget.highlighted is not None and widget.option_count else None
        options: list[Option] = []
        self.targets = {}

        def add(text, target=None, disabled=False) -> None:
            option_id = f"o{len(options)}"
            if target is not None:
                self.targets[option_id] = target
            options.append(Option(text, id=option_id, disabled=disabled))

        text = self.app.session.extra.get(SOURCES_FILE, "")
        issues = [i for i in family.issues if i.path == SOURCES_FILE]
        for row in build(text, self.source_id, issues, family.name_of).rows:
            add(row_text(row, 0, room(self.app)), ("row", row), disabled=row.comment_only)
        cited = uses(family.tree).get(self.source_id, [])
        add(Text("Cited by", style="bold underline"), None, True)
        if not cited:
            add(Text("  nothing yet", style="dim italic"), None, True)
        for use in cited:
            line = Text(no_wrap=True)
            line.append(f"  {use.fact}", style="bold")
            line.append(f"  {use.where}", style="dim")
            if use.page:
                line.append(f"  {' '.join(use.page.split())}")
            add(fit(line, room(self.app)), ("use", use))
        widget.clear_options()
        widget.add_options(options)
        index = next((i for i, o in enumerate(options) if o.id == keep), None)
        if index is None:
            index = next((i for i, o in enumerate(options) if not o.disabled), None)
        if index is not None:
            widget.highlighted = index

    def _target(self):
        widget = self.query_one("#source-record", OptionList)
        if widget.highlighted is None or not widget.option_count:
            return None
        return self.targets.get(widget.get_option_at_index(widget.highlighted).id)

    # ---- staging ---------------------------------------------------------------------------------------------------
    def _edit_text(self, build_text) -> None:
        path = self.app.session.data_dir / SOURCES_FILE
        stage(self.app, lambda ws: Plan({path: build_text(ws.read(path))}))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        target = self.targets.get(event.option.id)
        if target is None:
            return
        if target[0] == "use":
            pid = target[1].fact.split(".")[0].split(" + ")[0]
            self.app.open_person(pid)
            return
        row: Row = target[1]
        if row.kind in ("group", "item") or not row.path:
            return
        self.app.push_screen(TextEditor(" · ".join(str(s) for s in row.path[1:] if isinstance(s, str)) or row.label, row.raw or row.value), lambda value, row=row: self._apply(row, value))

    def _apply(self, row: Row, value) -> None:
        if value is None:
            return
        self._edit_text((lambda t: remove(t, row.path)) if value == "" else (lambda t: set_value(t, row.path, value)))

    def action_add(self) -> None:
        source = self.app.family.tree.sources[self.source_id]
        have = {"title": source.title, "author": source.author, "publication": source.publication, "repository": source.repository, "note": source.note}
        options = [("file or link", "a document on this computer or a web address")] + [(k, v) for k, v in FIELDS.items() if not have[k]]
        self.app.push_screen(ChoiceEditor(f"Add to {self.source_id}", options), self._add_chosen)

    def _add_chosen(self, choice) -> None:
        if choice is None:
            return
        if choice == "file or link":
            self.app.push_screen(
                TextEditor("A file on this computer or a web address", ""),
                lambda where: where and stage(self.app, lambda ws: plan_source_attach(ws, self.source_id, where)),
            )
            return
        path = (self.source_id, choice)
        self.app.push_screen(TextEditor(choice, ""), lambda value: value and self._edit_text(lambda t: set_value(t, path, value)))

    def action_delete(self) -> None:
        target = self._target()
        if not target or target[0] != "row" or target[1].comment_only or len(target[1].path) < 2:
            return
        row: Row = target[1]
        label = f"{row.label} {row.value}".strip() if row.kind != "group" else row.label
        self.app.push_screen(Confirm(f"Remove “{label}”?", "Remove"), lambda yes, row=row: yes and self._edit_text(lambda t: remove(t, row.path)))

    def action_open(self) -> None:
        target = self._target()
        source = self.app.family.tree.sources[self.source_id]
        if target and target[0] == "row" and target[1].path[1:2] in (("files",), ("links",)) and target[1].kind == "text" and (
            isinstance(target[1].path[-1], int) or target[1].path[-1] in ("file", "url")
        ):
            open_value(self.app, target[1].raw or target[1].value)
            return
        refs = [ref.file or ref.url for ref in (source.files + source.links)]
        if refs:
            open_value(self.app, refs[0])
        else:
            self.app.notify(f"{self.source_id} has no file or link; press a to add one", severity="warning")

    def action_back(self) -> None:
        self.app.pop_screen()
