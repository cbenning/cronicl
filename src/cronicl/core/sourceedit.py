"""The commands that add evidence: `source add`, `cite` and `attach`.

Each `plan_*` function reads the folder, works out every file that changes (YAML text, a copied document, `site.yml`
when the folder is still on format version 3) and returns them together as a `Plan`. Nothing is written here: the
caller previews the plan, or hands `plan.changes` to `safewrite.write_files`, which replaces all of them or none.
"""
from __future__ import annotations

import difflib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import emit
from .edit import EditError
from .media import safe_relative
from .recordedit import EditRefused, couple_key, list_append
from .slug import is_valid_id, slugify, unique_id
from .sourcecheck import link_problem
from .sources import SOURCES_FILE, MediaRef, Source, is_url, parse_cites, parse_media
from .model import Tree
from .store import load_tree, with_schema_version
from .textvalues import normal_type
from .yamltext import Mapping, Sequence, load_text

MEDIA_DIR = "media"


@dataclass
class Workspace:
    """The folder as the plan reads it: the tree, the text of a file and the bytes of a file that is waiting to be
    written. By default that is what is on disk; the TUI hands in what it has staged."""

    data_dir: Path
    tree: Tree
    issues: list
    read: Callable[[Path], str]  # a file's text, "" when it does not exist
    pending: Callable[[Path], bytes | None] = lambda path: None  # a document the plan of an earlier edit would copy


def disk_workspace(data_dir: Path) -> Workspace:
    tree, issues = load_tree(Path(data_dir))
    return Workspace(Path(data_dir), tree, issues, lambda path: path.read_bytes().decode("utf-8") if path.is_file() else "")


@dataclass
class Plan:
    """What a command would do: every file to write (text or bytes), and a line for each thing it does."""

    changes: dict[Path, str | bytes] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class Target:
    """A person, a couple or one of their facts, found in a file of the folder."""

    label: str  # what the user typed, normalised: `ada`, `ada.birth`, `a + b.marriage`
    path: Path  # the file the record is in
    key: str  # the record's key there
    steps: tuple  # from the record to the fact: () for the record itself, ("birth",), ("events", 2)
    raw: Mapping | None  # the record, or the fact when there is one
    owner: str  # the id the record's media folder is named after

    @property
    def is_fact(self) -> bool:
        return bool(self.steps)


def _events(raw) -> list[tuple[int, str]]:
    """(index, normal type) of each entry of an `events` list, in written order."""
    events = raw.get("events") if isinstance(raw, Mapping) else None
    if not isinstance(events, Sequence):
        return []
    return [(i, normal_type(entry.get("type"))) for i, entry in enumerate(events) if isinstance(entry, Mapping)]


def _fact_names(raw, vitals: bool) -> list[str]:
    """The names a record's facts go by: `birth`, `death`, then each event type (`residence:1`, `residence:2` when
    a type is there more than once)."""
    names = [vital for vital in ("birth", "death") if vitals and isinstance(raw, Mapping) and raw.get(vital) not in (None, "")]
    kinds = [kind for _, kind in _events(raw) if kind]
    for kind in dict.fromkeys(kinds):
        count = kinds.count(kind)
        names += [kind] if count == 1 else [f"{kind}:{n}" for n in range(1, count + 1)]
    return names


def _no_such(what: str, label: str, names: list[str]) -> EditError:
    listing = ", ".join(names) if names else "none"
    return EditError(f"{what}; the facts of {label} are: {listing}")


def resolve_target(tree, data_dir: Path, spec: str) -> Target:
    """Find `PERSON`, `PERSON.birth`, `PERSON.death`, `PERSON.<type>[:N]`, or the same for a couple (`"a + b.marriage"`).

    Raises `EditError` for an unknown id, a record that has no such fact, or a type that needs `:N` to say which."""
    head, _, rest = spec.strip().partition(".")
    head = head.strip()
    if "+" in head:
        first, second = (part.strip() for part in head.split("+", 1))
        for pid in (first, second):
            if pid not in tree.people:
                raise EditError(f"no person {pid!r}; use cronicl search to find ids")
        label = couple_key(first, second)
        found = next(
            ((record, path) for a, b in ((first, second), (second, first))
             for other, record, path, _ in tree.people[a].couple_records if other == b),
            None,
        )
        if found is None:
            raise EditError(f"there is no record for {label} in the family; add the couple first (cronicl new --partner)")
        record, path = found
        key, owner, vitals = label, f"{min(first, second)}+{max(first, second)}", False
    else:
        if head not in tree.people:
            raise EditError(f"no person {head!r}; use cronicl search to find ids")
        person = tree.people[head]
        record, path, key, label, owner, vitals = person.raw, person.source, head, head, head, True
    if not isinstance(record, Mapping):
        raise EditError(f"the record of {label} is not a mapping, so it cannot be edited here")
    file = Path(data_dir) / path
    if not rest:
        return Target(label, file, key, (), record, owner)
    names = _fact_names(record, vitals)
    where = f"{label}.{rest}"
    if vitals and rest in ("birth", "death"):
        if rest not in names:
            raise _no_such(f"{label} has no {rest} recorded", label, names)
        value = record.get(rest)
        return Target(where, file, key, (rest,), value if isinstance(value, Mapping) else None, owner)
    kind, _, number = rest.partition(":")
    kind = normal_type(kind)
    matches = [index for index, found in _events(record) if found == kind]
    if not matches:
        raise _no_such(f"{label} has no {kind or rest!r} fact", label, names)
    if number:
        if not number.isdigit() or not 1 <= int(number) <= len(matches):
            raise _no_such(f"{where} does not name a fact", label, names)
        index = matches[int(number) - 1]
    elif len(matches) > 1:
        raise _no_such(f"{label} has {len(matches)} {kind} facts; say which one ({kind}:1 to {kind}:{len(matches)})", label, names)
    else:
        index = matches[0]
    entry = record["events"][index]
    return Target(where, file, key, ("events", index), entry, owner)


class _Session:
    """The folder as read, and the files changed so far (a file edited twice keeps both edits)."""

    def __init__(self, workspace: Path | Workspace) -> None:
        self.workspace = workspace if isinstance(workspace, Workspace) else disk_workspace(workspace)
        self.dir = self.workspace.data_dir
        self.tree, self.issues = self.workspace.tree, self.workspace.issues
        if not self.tree.people:
            raise EditError("the family is empty or cannot be read; run cronicl check")
        if any(issue.code == "E-SCHEMA-VERSION" for issue in self.issues):
            raise EditError("site.yml has a schema_version this version of cronicl does not read; run cronicl check")
        if self.tree.sources_broken:
            raise EditError("sources.yml cannot be read in full; run cronicl check and fix it first")
        self.plan = Plan()
        self.staged: set[Path] = set()  # media files this plan copies

    def text(self, path: Path) -> str:
        if path in self.plan.changes:
            return self.plan.changes[path]  # type: ignore[return-value]
        return self.workspace.read(path)

    def put(self, path: Path, text: str) -> None:
        self.plan.changes[path] = text

    def append_to_list(self, target: Target, key: str, item, note: str) -> None:
        try:
            updated = list_append(self.text(target.path), (target.key, *target.steps, key), item)
        except EditRefused as exc:
            raise EditError(f"{target.label}: {exc}; edit {target.path.name} by hand") from None
        self.put(target.path, updated)
        self.plan.notes.append(note)

    def require_version_4(self) -> None:
        if self.tree.schema_version >= 4:
            return
        site = self.dir / "site.yml"
        self.put(site, with_schema_version(self.text(site), 4))
        self.plan.notes.append("site.yml: schema_version: 4 (sources and media need it)")

    # ---- media files -----------------------------------------------------------------------------------------------
    def media_path(self, given: str, name_in_media: str) -> str:
        """The path under `media/` for a file the user named: the file itself when it is already there, else the path it
        is copied to (staged in the plan, under `name_in_media`, made unique if that name is taken)."""
        source = Path(given).expanduser()
        if not source.is_file():
            raise EditError(f"{given}: not a file")
        media = (self.dir / MEDIA_DIR).resolve()
        real = source.resolve()
        if real.is_relative_to(media):
            return real.relative_to(media).as_posix()
        data = source.read_bytes()
        stem, dot, ext = name_in_media.rpartition(".") if "." in Path(name_in_media).name else (name_in_media, "", "")
        n = 1
        while True:
            relative = f"{stem}{'' if n == 1 else f'-{n}'}{dot}{ext}"
            destination = self.dir / MEDIA_DIR / relative
            if destination in self.staged:
                if self.plan.changes[destination] == data:
                    return relative  # the same file, named twice
                n += 1
            elif (waiting := self.workspace.pending(destination)) is not None:
                if waiting == data:
                    return relative  # an earlier edit of this session copies the same file there
                n += 1
            elif destination.is_file():
                if destination.resolve().is_relative_to(media) and destination.read_bytes() == data:
                    return relative  # the same file is already there
                n += 1
            else:
                break
        if not safe_relative(relative) or any(part != part.strip() for part in relative.split("/")):
            raise EditError(f"{name_in_media!r} is not a usable file name under media/")
        self.staged.add(destination)
        self.plan.changes[destination] = data
        self.plan.notes.append(f"copy {given} to {MEDIA_DIR}/{relative} ({_size(len(data))})")
        return relative


def _size(count: int) -> str:
    if count < 1000:
        return f"{count} bytes"
    return f"{count / 1000:.1f} KB" if count < 1_000_000 else f"{count / 1_000_000:.1f} MB"


def _check_link(url: str) -> str:
    url = url.strip()
    if link_problem(MediaRef(url=url), "", "") is not None:
        raise EditError(f"{url!r} is not an http or https address")
    return url


# ---- source add ----------------------------------------------------------------------------------------------------
def _new_source(session: _Session, title: str, *, source_id: str | None, files, links, author, publication, repository) -> Source:
    title = title.strip()
    if not title:
        raise EditError("a source needs a title")
    existing = session.tree.sources
    if source_id is not None:
        if not is_valid_id(source_id):
            raise EditError(f"{source_id!r} is not a valid id (lower-case letters, digits and single hyphens)")
        if source_id in existing:
            found = existing.get(source_id)
            raise EditError(f"{source_id} is already a source ({found.title if found and found.title else 'no title'})")
        chosen = source_id
    else:
        chosen = unique_id(slugify(title) or "source", set(existing))
    source = Source(
        id=chosen, title=title, author=(author or "").strip() or None, publication=(publication or "").strip() or None,
        repository=(repository or "").strip() or None,
    )
    for given in files:
        ref = MediaRef(file=session.media_path(given, f"sources/{chosen}{Path(given).suffix.lower()}"))
        if ref not in source.files:
            source.files.append(ref)
    source.links += [MediaRef(url=_check_link(url)) for url in links]
    return source


def _stage_source(session: _Session, source: Source) -> None:
    block = emit.sources([source])
    path = session.dir / SOURCES_FILE
    current = session.text(path)
    bom = "\ufeff" if current.startswith("\ufeff") else ""
    parsed = load_text(current.removeprefix(bom))
    if not parsed.error and not parsed.data:  # no sources yet (`{}`, a bare `---`): keep the comments, drop the rest
        current = bom + "".join(line for line in current.removeprefix(bom).splitlines(keepends=True) if line.lstrip().startswith("#"))
    newline = "\r\n" if "\r\n" in current else "\n"
    joined = (current if not current.strip() else current.rstrip("\r\n") + newline * 2) + block.replace("\n", newline)
    session.put(path, joined)
    session.plan.notes.append(f"{SOURCES_FILE}: add {source.id}")


def plan_source_add(
    data_dir: Path | Workspace, title: str, *, source_id: str | None = None, files=(), links=(), author=None, publication=None, repository=None,
) -> Plan:
    session = _Session(data_dir)
    source = _new_source(
        session, title, source_id=source_id, files=files, links=links, author=author, publication=publication, repository=repository
    )
    session.require_version_4()
    _stage_source(session, source)
    return session.plan


# ---- cite ----------------------------------------------------------------------------------------------------------
def _cite_item(source_id: str, page: str | None) -> dict:
    return {"source": source_id, **({"page": page.strip()} if page and page.strip() else {})}


def _already_cites(session: _Session, target: Target, source_id: str, page: str | None) -> bool:
    found = parse_cites(target.raw.get("cite") if target.raw else None, session.tree.sources, [], "", "", None)
    wanted = (page or "").strip() or None
    return any(c.source == source_id and c.page == wanted for c in found)


def _whole_record(target: Target) -> EditError:
    example = "marriage" if " + " in target.label else "birth"
    return EditError(f"{target.label} is a whole record; cite a fact of it (for example {target.label}.{example})")


def _cite(session: _Session, source_id: str, target: Target, page: str | None) -> None:
    if not target.is_fact:
        raise _whole_record(target)
    where = f"{source_id} cited on {target.label}" + (f", {page.strip()}" if page and page.strip() else "")
    if _already_cites(session, target, source_id, page):
        session.plan.notes.append(f"{target.label} already cites {source_id}; unchanged")
        return
    session.append_to_list(target, "cite", _cite_item(source_id, page), where)


def plan_cite(data_dir: Path | Workspace, source_id: str, targets: list[str], page: str | None = None) -> Plan:
    session = _Session(data_dir)
    if source_id not in session.tree.sources:
        known = ", ".join(sorted(session.tree.sources)) or "none yet"
        raise EditError(f"no source {source_id!r}; the sources are: {known} (cronicl source add makes one)")
    found = [resolve_target(session.tree, session.dir, spec) for spec in targets]  # every target before any edit
    found = list({(t.path, t.key, t.steps): t for t in found}.values())  # `ada.birth` named twice is one fact
    session.require_version_4()
    for target in found:
        _cite(session, source_id, target, page)
    return session.plan


def plan_cite_new(
    data_dir: Path | Workspace, target: str, title: str, *, source_id: str | None = None, files=(), links=(), page: str | None = None,
    author=None, publication=None, repository=None,
) -> Plan:
    session = _Session(data_dir)
    found = resolve_target(session.tree, session.dir, target)
    if not found.is_fact:
        raise _whole_record(found)
    source = _new_source(
        session, title, source_id=source_id, files=files, links=links, author=author, publication=publication, repository=repository
    )
    session.require_version_4()
    _stage_source(session, source)
    _cite(session, source.id, found, page)
    return session.plan


# ---- attach --------------------------------------------------------------------------------------------------------
def plan_attach(data_dir: Path | Workspace, target: str, what: str, title: str | None = None) -> Plan:
    session = _Session(data_dir)
    found = resolve_target(session.tree, session.dir, target)
    if is_url(what):
        value, field_name = _check_link(what), "url"
    else:
        value, field_name = None, "file"
    existing = parse_media(found.raw.get("media") if found.raw else None, [], "", "", None)
    if value is None:
        name = Path(what).name
        if not name or name.startswith("."):
            raise EditError(f"{what!r} is not a usable file name")
        value = session.media_path(what, f"{found.owner}/{name}")
    if any((ref.url or ref.file) == value for ref in existing):
        return Plan(notes=[f"{found.label} already has {value}; unchanged"])
    session.require_version_4()
    item = {field_name: value, "title": title.strip()} if title and title.strip() else value
    session.append_to_list(found, "media", item, f"{value} attached to {found.label}")
    return session.plan


def plan_source_attach(data_dir: Path | Workspace, source_id: str, what: str) -> Plan:
    """Add a file (copied to `media/sources/<id>.<ext>`) or a web link to an existing source."""
    session = _Session(data_dir)
    source = session.tree.sources.get(source_id)
    if source is None:
        known = ", ".join(sorted(session.tree.sources)) or "none yet"
        raise EditError(f"no source {source_id!r}; the sources are: {known}")
    if is_url(what):
        value, key, have = _check_link(what), "links", [ref.url for ref in source.links]
    else:
        value = session.media_path(what, f"sources/{source_id}{Path(what).suffix.lower()}")
        key, have = "files", [ref.file for ref in source.files]
    if value in have:
        return Plan(notes=[f"{source_id} already has {value}; unchanged"])
    session.require_version_4()
    target = Target(source_id, session.dir / SOURCES_FILE, source_id, (), None, source_id)
    session.append_to_list(target, key, value, f"{value} added to {source_id}")
    return session.plan


def fact_spec(key: str, record: dict, path: tuple) -> str | None:
    """How `cite` and `attach` name the fact that the row at `path` (below the record `key`, as the TUI numbers it)
    belongs to: `ada.birth`, `ada.residence:2`, `a + b.marriage`; None for a row that is not part of a fact."""
    steps = path[1:]
    if not steps:
        return None
    if steps[0] in ("birth", "death") and " + " not in key:
        return f"{key}.{steps[0]}"
    events = record.get("events")
    if steps[0] != "events" or len(steps) < 2 or not isinstance(steps[1], int) or not isinstance(events, list):
        return None
    kinds = [normal_type(entry.get("type")) if isinstance(entry, dict) else "" for entry in events]
    if steps[1] >= len(kinds) or not kinds[steps[1]]:
        return None
    kind = kinds[steps[1]]
    if kind in ("birth", "death"):
        return None  # `ada.birth` names the field of that name, not this event
    same = [i for i, other in enumerate(kinds) if other == kind]
    return f"{key}.{kind}" + (f":{same.index(steps[1]) + 1}" if len(same) > 1 else "")


# ---- showing a plan ------------------------------------------------------------------------------------------------
def preview(data_dir: Path, plan: Plan) -> str:
    """The plan as the owner reads it before `-a`: what it does, then each text file as a diff."""
    out = list(plan.notes)
    for path, content in plan.changes.items():
        if isinstance(content, bytes):
            continue
        old = path.read_bytes().decode("utf-8").splitlines(keepends=True) if path.is_file() else []
        name = path.relative_to(data_dir).as_posix() if path.is_relative_to(data_dir) else path.name
        diff = difflib.unified_diff(old, content.splitlines(keepends=True), f"a/{name}", f"b/{name}", n=1)
        out.append("".join(line if line.endswith("\n") else line + "\n" for line in diff).rstrip("\n"))
    return "\n".join(part for part in out if part)

