from __future__ import annotations

import codecs
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from .dates import from_gedcom, gedcom_date_phrase
from .issues import Issue
from .model import Event, LifeEvent, Partnership, Person
from .slug import natural_key, person_slug, slugify, unique_id
from .sources import Citation, MediaRef, Source, is_url, sources_broken
from .store import load_tree
from .textvalues import normal_type


class GedcomError(Exception):
    """The GEDCOM file cannot be read."""


@dataclass
class Node:
    level: int
    tag: str
    value: str = ""
    xref: str | None = None
    children: list[Node] = field(default_factory=list)
    pointer: bool = False  # the value names another record (`@N1@`); decided before `@@` is read as a literal `@`


_LINE = re.compile(r"^\s*(\d+)\s+(?:(@[^@\s]+@)\s+)?(\S+)(?:\s(.*))?$")
_CHAR = re.compile(r"^\s*1\s+CHAR\s+(\S+)", re.M | re.I)


def _utf16_without_bom(data: bytes) -> str | None:
    """`utf-16-le` or `utf-16-be` when the file starts with ASCII text written as UTF-16 but no BOM (every other byte
    is NUL), else None."""
    head = data[:32]
    if len(head) < 4:
        return None
    even, odd = head[0::2], head[1::2]
    if not any(odd) and all(even):
        return "utf-16-le"
    if not any(even) and all(odd):
        return "utf-16-be"
    return None


def decode_gedcom(data: bytes) -> str:
    charset = "UTF-8"
    try:
        if data.startswith(codecs.BOM_UTF8):
            return data[len(codecs.BOM_UTF8):].decode("utf-8", errors="strict")
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            charset = "UTF-16"
            return data.decode("utf-16")
        if _utf16_without_bom(data):
            charset = "UTF-16"
            return data.decode(_utf16_without_bom(data))
        head = data[:4096].decode("ascii", errors="ignore")
        match = _CHAR.search(head)
        charset = match.group(1).upper() if match else "UTF-8"
        if charset in ("UTF-8", "UTF8"):
            return data.decode("utf-8")
        if charset in ("ASCII", "ANSI", "WINDOWS-1252", "CP1252", "IBM WINDOWS", "IBM-WINDOWS"):
            return data.decode("cp1252", errors="replace")
        if charset in ("UNICODE", "UTF-16"):
            return data.decode("utf-16")
        if charset in ("ISO-8859-15", "ISO8859-15", "LATIN9", "LATIN-9"):
            return data.decode("iso8859_15")
        if charset in ("ISO-8859-1", "ISO8859-1", "LATIN1", "LATIN-1"):
            # read as cp1252, which agrees on every printable Latin-1 character and turns stray 0x80-0x9F bytes into
            # the quotes and dashes such files really meant, rather than invisible control characters
            return data.decode("cp1252", errors="replace")
        if charset in ("MACINTOSH", "MACROMAN", "MAC-ROMAN"):
            return data.decode("mac_roman")
    except UnicodeDecodeError as exc:
        raise GedcomError(f"file is not valid {charset}: {exc.reason} at byte {exc.start}") from exc
    if charset == "ANSEL":
        raise GedcomError("ANSEL encoding is not supported; re-export the file as UTF-8")
    raise GedcomError(f"unsupported character set {charset!r}")


def parse_nodes(text: str) -> tuple[list[Node], list[Issue]]:
    roots: list[Node] = []
    issues: list[Issue] = []
    stack: list[Node] = []
    joined: dict[int, tuple[Node, list[str]]] = {}  # CONT / CONC pieces by node, joined once at the end (+= is quadratic)
    for number, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        if not raw.strip():
            continue
        match = _LINE.match(raw)
        if not match or len(match.group(1)) > 4:  # GEDCOM levels go to 99; a longer number is not a level
            issues.append(Issue("W-GEDCOM-LINE", f"line {number}: cannot parse {raw[:40]!r}"))
            continue
        level = int(match.group(1))
        xref, tag, value = match.group(2), match.group(3), match.group(4) or ""
        while stack and stack[-1].level >= level:
            stack.pop()
        if level == 0:
            node = Node(0, tag.upper(), value, xref)
            roots.append(node)
            stack = [node]
            continue
        if not stack:
            raise GedcomError(f"line {number}: content appears before the first level-0 record")
        parent = stack[-1]
        if level != parent.level + 1:
            issues.append(Issue("W-GEDCOM-LEVEL", f"line {number}: level jumps from {parent.level} to {level}"))
        upper = tag.upper()
        if upper in ("CONT", "CONC"):
            pieces = joined.setdefault(id(parent), (parent, [parent.value]))[1]
            pieces.append("\n" + value if upper == "CONT" else value)
            continue
        node = Node(level, upper, value, xref)
        parent.children.append(node)
        stack.append(node)

    for node, pieces in joined.values():
        node.value = "".join(pieces)
    # GEDCOM writes a literal @ as @@; read it only after CONT / CONC lines are joined. A loop, not recursion, so
    # thousands of nested levels cannot exhaust the stack.
    pending = list(roots)
    while pending:
        node = pending.pop()
        node.pointer = _is_pointer(node.value.strip())  # before unescaping, so `@@home@@` stays text
        node.value = node.value.replace("@@", "@")
        pending.extend(node.children)
    return roots, issues


# ------------------------------------------------------------ import mapping

_NAME = re.compile(r"^\s*([^/]*)(?:/([^/]*)/)?\s*(.*?)\s*$")


@dataclass
class ImportResult:
    people: list[Person]
    families: int
    issues: list[Issue]
    skipped: dict[str, int]
    sources: list[Source] = field(default_factory=list)  # the sources the facts cite, by id
    source_extra: dict[str, str] = field(default_factory=dict)  # source id -> the GEDCOM lines of its record set aside


class ImportRefused(Exception):
    """The data directory is not in a state where an import is safe."""


def _node_lines(node: Node) -> list[str]:
    lines: list[str] = []
    pending = [node]
    while pending:  # depth first, in written order; a loop so deep nesting cannot exhaust the stack
        current = pending.pop()
        head = str(current.level)
        if current.xref:
            head += f" {current.xref}"
        head += f" {current.tag}"
        parts = current.value.split("\n") if current.value else [""]
        lines.append(head + (f" {parts[0]}" if parts[0] else ""))
        lines += [f"{current.level + 1} CONT {part}" for part in parts[1:]]
        pending.extend(reversed(current.children))
    return lines


def _lines(nodes: list[Node]) -> str | None:
    out: list[str] = []
    for node in nodes:
        out += _node_lines(node)
    return "\n".join(out) or None


def _moved(node: Node, level: int, tag: str | None = None) -> Node:
    """`node` and everything under it, written from `level` down; the first node can take another `tag`."""
    top = Node(level, tag or node.tag, node.value, node.xref, [], node.pointer)
    pending = [(node, top)]
    while pending:
        old, new = pending.pop()
        for child in old.children:
            copy = Node(new.level + 1, child.tag, child.value, child.xref, [], child.pointer)
            new.children.append(copy)
            pending.append((child, copy))
    return top


_TITLE_TAGS = ("TITL", "ABBR", "TEXT")
_CITATION_DETAIL = ("PAGE", "NOTE", "OBJE")


def _detailed_pointers(nodes: list[Node]) -> set[str]:
    """The xrefs of the SOUR records some citation points at while giving a page, a note or an object."""
    found: set[str] = set()
    pending = list(nodes)
    while pending:
        node = pending.pop()
        if node.tag == "SOUR" and node.pointer and any(child.tag in _CITATION_DETAIL for child in node.children):
            found.add(node.value.strip().strip("@"))
        pending.extend(node.children)
    return found


class Sources:
    """The level-0 SOUR, REPO, OBJE and NOTE records of a file, by xref, and which of them a fact has used.

    A SOUR record that is only a title, and that no citation gives a page, note or object, stays plain citation text
    (`texts`). Any other becomes a `Source` (`records`), given its id when a fact first cites it.
    """

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}  # SOUR xref -> title
        self.notes: dict[str, str] = {}
        self.records: dict[str, Node] = {}  # SOUR records that become sources
        self.title_nodes: dict[str, Node] = {}
        self.repos: dict[str, str] = {}
        self.objects: dict[str, Node] = {}
        self.used: set[str] = set()
        self.used_notes: set[str] = set()
        self.used_repos: set[str] = set()
        self.used_objects: set[str] = set()
        self.ids: dict[str, str] = {}  # xref -> source id
        self.sources: dict[str, Source] = {}  # source id -> source
        self.leftovers: dict[str, list[Node]] = {}  # source id -> the lines of its record that are not mapped

    @classmethod
    def from_nodes(cls, nodes: list[Node]) -> Sources:
        found = cls()
        detailed = _detailed_pointers(nodes)
        for node in nodes:
            if not node.xref:
                continue
            key = node.xref.strip("@")
            if node.tag == "NOTE" and node.value.strip():
                found.notes.setdefault(key, node.value)
            elif node.tag == "OBJE":
                found.objects.setdefault(key, node)
            elif node.tag == "REPO":
                name = next((c.value.strip() for c in node.children if c.tag == "NAME" and c.value.strip()), None)
                if name:
                    found.repos.setdefault(key, name)
            elif node.tag == "SOUR":
                title = next((c for tag in _TITLE_TAGS for c in node.children if c.tag == tag and c.value.strip()), None)
                if title is not None:
                    found.texts[key] = title.value.strip()
                    found.title_nodes[key] = title
                if any(child is not title for child in node.children) or key in detailed:
                    found.records[key] = node
        return found

    def cite(self, node: Node) -> tuple[Citation, list[Node]] | None:
        """A `SOUR` line as a citation, with the lines under it that are not mapped.

        A pointer to a record that becomes a source is a citation of it, with its PAGE, NOTE and OBJE; a pointer to
        a title-only record, and inline text, is plain text with every line under it left over.
        """
        value = node.value.strip()
        if not node.pointer:
            return (Citation(text=value), list(node.children)) if value else None
        key = value.strip("@")
        if key not in self.records:
            if key not in self.texts:
                return None
            self.used.add(key)
            return Citation(text=self.texts[key]), list(node.children)
        self.used.add(key)
        source = self.sources[self.source_id(key)]
        citation = Citation(source=source.id, text=source.title or source.id)
        notes: list[str] = []
        rest: list[Node] = []
        for child in node.children:
            text = self.note(child) if child.tag == "NOTE" and not child.children else None
            if child.tag == "PAGE" and citation.page is None and child.value.strip() and not child.children:
                citation.page = child.value.strip()
            elif text and text.strip():
                notes.append(text.strip())
            elif child.tag == "OBJE":
                refs, left = self.media(child)
                citation.media += refs
                rest += [left] if left else []
            else:
                rest.append(child)
        citation.note = "\n".join(notes) or None
        return citation, rest

    def source_id(self, key: str) -> str:
        """The id of the source made from SOUR record `key`: its title as a slug (its xref when there is none),
        numbered when another source has it."""
        if key not in self.ids:
            base = slugify(self.texts.get(key, "")) or slugify(key) or "source"
            self.ids[key] = unique_id(base, set(self.sources))
            self.sources[self.ids[key]] = self._source(self.ids[key], key)
        return self.ids[key]

    def _source(self, source_id: str, key: str) -> Source:
        record = self.records[key]
        source = Source(id=source_id, title=self.texts.get(key), gedcom_id=key)
        notes: list[str] = []
        left: list[Node] = []
        text_fields = {"AUTH": "author", "PUBL": "publication"}
        for child in record.children:
            value = child.value.strip()
            if child is self.title_nodes.get(key):
                continue
            if child.tag in text_fields and value and not child.children and getattr(source, text_fields[child.tag]) is None:
                setattr(source, text_fields[child.tag], value)
            elif child.tag == "REPO" and (name := self.repo_name(child)):
                # A call number, or a second repository: kept, under a tag the next import does not read as a repository.
                if source.repository is None:
                    source.repository = name
                if child.children or source.repository != name:
                    left.append(Node(child.level, "_REPO", name, None, child.children))
            elif child.tag == "NOTE" and not child.children and (text := self.note(child)) and text.strip():
                notes.append(text.strip())
            elif child.tag == "OBJE":
                refs, rest = self.media(child)
                source.files += [ref for ref in refs if ref.file]
                source.links += [ref for ref in refs if ref.url]
                left += [rest] if rest else []
            else:
                left.append(child)
        source.note = "\n".join(notes) or None
        if left:
            self.leftovers[source_id] = left
        return source

    def repo_name(self, node: Node) -> str | None:
        """The name a `REPO` line under a source gives: its record's NAME for a pointer, else its own text."""
        if not node.pointer:
            return node.value.strip() or None
        key = node.value.strip().strip("@")
        if key in self.repos:
            self.used_repos.add(key)
            return self.repos[key]
        return None

    def media(self, node: Node) -> tuple[list[MediaRef], Node | None]:
        """An `OBJE` line (or the record it points at) as media, with what is not mapped as one more `OBJE` node.

        Every FILE becomes a ref: a web address as a link, anything else as a path as written. The title is the OBJE's
        TITL, or the FILE's own. An object with no FILE is not mapped at all and comes back whole.
        """
        record = node
        if node.pointer:
            key = node.value.strip().strip("@")
            if key not in self.objects:
                return [], node
            record = self.objects[key]
        files = [c for c in record.children if c.tag == "FILE" and c.value.strip()]
        if not files:
            return [], node
        if node.pointer:
            self.used_objects.add(key)
        title = next((c for c in record.children if c.tag == "TITL" and c.value.strip()), None)
        level = node.level + 1  # a record's lines are one level down wherever the pointer to it is written
        refs: list[MediaRef] = []
        left: list[Node] = [_moved(c, level) for c in node.children] if node.pointer else []
        title_used = False
        for found in files:
            path = found.value.strip()
            own = next((g.value.strip() for g in found.children if g.tag == "TITL" and g.value.strip()), None)
            if own is None and title is not None:
                own, title_used = title.value.strip(), True
            refs.append(MediaRef(url=path, title=own) if is_url(path) else MediaRef(file=path, title=own))
            rest = [g for g in found.children if g.tag not in ("FORM", "TITL")]
            if rest:
                left.append(_moved(Node(found.level, "FILE", path, None, rest), level))
        if title is not None and not title_used:  # every file had a title of its own
            left.append(_moved(title, level))
        left += [_moved(c, level) for c in record.children if c.tag not in ("FILE", "FORM", "TITL")]
        # `_OBJE`: the next import must not read the FILE under it as a second copy of the media
        return refs, Node(node.level, "_OBJE", "", None, left) if left else None

    def note(self, node: Node) -> str | None:
        """The text of a `NOTE` line: a pointer resolves to its NOTE record (Gramps writes notes that way)."""
        if not node.pointer:
            return node.value
        key = node.value.strip().strip("@")
        if key in self.notes:
            self.used_notes.add(key)
            return self.notes[key]
        return None


def _note_text(node: Node, sources: Sources | None) -> str | None:
    if sources is not None:
        return sources.note(node)
    return None if node.pointer else node.value


def _event(node: Node, label: str, owner: str, extra: list[Node], issues: list[Issue], sources: Sources | None = None) -> Event:
    """Map a BIRT/DEAT/MARR node; unmapped sub-lines are appended to `extra`."""
    date = place = None
    citations: list[Citation] = []
    media: list[MediaRef] = []
    notes: list[str] = []
    leftovers: list[Node] = []
    for child in node.children:
        if child.tag == "SOUR" and sources is not None:
            found = sources.cite(child)
            if found:
                citation, rest = found
                citations.append(citation)
                if rest:  # a QUAY or the like: kept, tied to the source's id as `@id@` (or to the text of a plain citation)
                    leftovers.append(Node(child.level, "SOUR", f"@{citation.source}@" if citation.source else citation.text, None, rest))
                continue
        if child.tag == "OBJE" and sources is not None:
            refs, rest = sources.media(child)
            media += refs
            if rest:
                leftovers.append(rest)
            continue
        text = _note_text(child, sources) if child.tag == "NOTE" else None
        if text and text.strip() and not child.children:
            notes.append(text.strip())
            continue
        if child.tag == "DATE" and date is None:
            value, ok = from_gedcom(child.value)
            date = value or None
            phrase = gedcom_date_phrase(child.value) if ok else None
            if phrase:
                notes.append(f"Date as recorded: {phrase}")  # an interpreted date: the date, and the words it came from
            if value and not ok and label == "death":
                # a DEAT with words for a date (Stillborn, Deceased, Bef. 1990) still says the person died
                notes.append(f"Date as recorded: {value}")
                date = "unknown"
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} kept as a note; the death is dated unknown"))
            elif value and not ok:
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} {_unconverted(value)}"))
            if child.children:
                leftovers.append(child)
        elif child.tag == "PLAC" and place is None:
            place = child.value.strip() or None
            if child.children:
                leftovers.append(child)
        else:
            leftovers.append(child)
    if leftovers:
        extra.append(Node(node.level, node.tag, "", None, leftovers))
    facts: dict = {}
    if notes:
        facts["note"] = "\n".join(notes)
    if citations:
        facts["cite"] = [c.text for c in citations]
    return Event(date=date, place=place, extra=facts, citations=citations, media=media)


# Individual events and attributes that become `events:` entries; the second item says whether the line's own
# text is the entry's value (an attribute such as an occupation) rather than a Y flag.
_EVENT_TAGS = {
    "BAPM": ("baptism", False), "CHR": ("christening", False), "CONF": ("confirmation", False),
    "BURI": ("burial", False), "CREM": ("cremation", False), "IMMI": ("immigration", False),
    "EMIG": ("emigration", False), "NATU": ("naturalization", False), "RESI": ("residence", False),
    "OCCU": ("occupation", True), "EDUC": ("education", True), "RELI": ("religion", True),
    "NATI": ("nationality", True), "GRAD": ("graduation", False), "RETI": ("retirement", False),
    "CENS": ("census", False), "WILL": ("will", False), "PROB": ("probate", False), "ADOP": ("adoption", False),
}


def _asserts_event(node: Node) -> bool:
    """A family event node says the event happened only with payload Y, a DATE or a PLAC (never with N)."""
    payload = node.value.strip().upper()
    if payload == "N":
        return False
    if payload == "Y":
        return True
    return any(child.tag in ("DATE", "PLAC") and child.value.strip() for child in node.children)


def _end_date(node: Node, label: str, owner: str, extra: list[Node], issues: list[Issue], sources: Sources | None = None) -> Event:
    """DIV/ANUL: the DATE becomes the partnership `end` (or "unknown"), its SOUR and OBJE lines its citations and media;
    PLAC and anything else is kept as passthrough."""
    date = None
    citations: list[Citation] = []
    media: list[MediaRef] = []
    leftovers: list[Node] = []
    for child in node.children:
        if child.tag == "SOUR" and sources is not None and (found := sources.cite(child)):
            citation, rest = found
            citations.append(citation)
            if rest:
                leftovers.append(Node(child.level, "SOUR", f"@{citation.source}@" if citation.source else citation.text, None, rest))
        elif child.tag == "OBJE" and sources is not None:
            refs, rest = sources.media(child)
            media += refs
            if rest:
                leftovers.append(rest)
        elif child.tag == "DATE" and date is None:
            value, ok = from_gedcom(child.value)
            date = value or None
            if value and not ok:
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} {_unconverted(value)}"))
            if child.children or (ok and gedcom_date_phrase(child.value)):
                leftovers.append(child)  # an end has no note: the words of an interpreted date are kept here
        else:
            leftovers.append(child)
    if leftovers:
        extra.append(Node(node.level, node.tag, "", None, leftovers))
    return Event(date=date or "unknown", citations=citations, media=media)


def _unconverted(value: str) -> str:
    """How a W-DATE-UNPARSED warning ends: a date in another calendar is said to be one."""
    return "is not in the Gregorian calendar; kept as text" if "@#D" in value.upper() else "kept as text"


def _typed_even(node: Node) -> tuple[str, Node] | None:
    """An `EVEN` with one plain `TYPE` line: (the type as written, the TYPE node); None for anything else."""
    types = [c for c in node.children if c.tag == "TYPE"]
    if node.tag != "EVEN" or len(types) != 1 or types[0].children or not types[0].value.strip():
        return None
    return " ".join(types[0].value.split()), types[0]


def _map_typed(node: Node, extra: list[Node], mapper, *args):
    """`mapper(node, *args)` (`_event` or `_end_date`, which set leftovers aside in `extra`); for an EVEN, without its
    TYPE line, and a block of leftovers it sets aside gets the TYPE back, so it still says what kind of event it was."""
    typed = _typed_even(node)
    if typed is None:
        return mapper(node, *args)
    type_node = typed[1]
    before = len(extra)
    result = mapper(Node(node.level, node.tag, node.value, node.xref, [c for c in node.children if c is not type_node]), *args)
    if len(extra) > before and extra[-1].tag == "EVEN":
        extra[-1].children.insert(0, type_node)
        # Written back as `_EVEN`, so the next import does not read the leftovers as an event of their own.
        extra[-1].tag = "_EVEN"
    return result


# Family events that begin or end a partnership, in the order a FAM's events are read: the first beginning and the
# first ending become the partnership. GEDCOM has a tag for some (MARR, DIV ...); the others are an `EVEN` that names
# them by its TYPE, as export writes them.
_FAM_EVEN_ONLY = ("civil-union", "partnership", "separation", "end")
_FAM_BEGIN = {"MARR": "marriage", "civil-union": "civil-union", "partnership": "partnership"}
_FAM_END = {"DIV": "divorce", "ANUL": "annulment", "separation": "separation", "end": None}
_FAM_ORDER = (*_FAM_BEGIN, *_FAM_END, "ENGA")
_FAM_TYPED = {"marriage": "MARR", "engagement": "ENGA", "divorce": "DIV", "annulment": "ANUL", **{k: k for k in _FAM_EVEN_ONLY}}


def _fam_partnerships(rel: dict, other: str) -> list[Partnership]:
    out: list[Partnership] = []
    if "enga" in rel:
        engaged = rel["enga"]
        engagement = Partnership(other, "engagement", engaged.date, place=engaged.place, note=engaged.extra.get("note"),
                                cite=list(engaged.extra.get("cite", [])), citations=engaged.citations, media=engaged.media)
        if "begin" not in rel and "end" in rel:  # a broken engagement: the ending is the engagement's, and nothing followed it
            engagement.end_reason, ended = rel["end"]
            engagement.end, engagement.end_citations, engagement.end_media = ended.date, ended.citations, ended.media
            return [engagement]
        out.append(engagement)
    if "begin" in rel or "end" in rel:
        kind, start = rel.get("begin", (None, None))
        reason, end = rel.get("end", (None, None))
        if kind is None:  # only an ending: a divorce or annulment ends a marriage; anything else a partnership
            kind = "marriage" if reason in ("divorce", "annulment") else "partnership"
        entry = Partnership(other, kind, start.date if start else None, place=start.place if start else None)
        if start:
            entry.note, entry.cite = start.extra.get("note"), list(start.extra.get("cite", []))
            entry.citations, entry.media = start.citations, start.media
        if "end" in rel:
            entry.end, entry.end_reason, entry.end_citations, entry.end_media = end.date, reason, end.citations, end.media
        out.append(entry)
    return out


def _parse_name(node: Node, extra: list[Node]) -> tuple[str | None, str | None, dict]:
    match = _NAME.match(node.value)
    given_part, surname, suffix = (match.group(1) or "").strip(), match.group(2), match.group(3)
    given = " ".join(part for part in (given_part, suffix) if part) or None
    surname = surname.strip() if surname and surname.strip() else None
    parts: dict = {}
    leftovers = []
    for child in node.children:
        value = child.value.strip()
        if child.tag == "GIVN" and value:
            given = value
        elif child.tag == "SURN" and value:
            surname = value
        elif child.tag in _NAME_PARTS and value and not child.children:
            parts[_NAME_PARTS[child.tag]] = value
            if child.tag == "NSFX" and suffix and given == " ".join(p for p in (given_part, suffix) if p):
                given = given_part or None  # the trailing text of the NAME line was this suffix
        else:
            leftovers.append(child)
    if leftovers:
        extra.append(Node(node.level, node.tag, "", None, leftovers))
    return given, surname, parts


_NAME_PARTS = {"NPFX": "prefix", "NSFX": "suffix", "NICK": "nickname"}


def _other_name(node: Node, extra: list[Node]) -> str | None:
    """A second NAME record (a married or other name) as display text; None when it carries more than we map."""
    plain = all(c.tag in ("TYPE", "GIVN", "SURN") and not c.children for c in node.children)
    given, surname, _ = _parse_name(node, [])
    text = " ".join(part for part in (given, surname) if part)
    if not text or not plain:
        extra.append(node)
        return None
    return text


_POINTER = re.compile(r"^@[^@]+@$")


def _is_pointer(value: str) -> bool:
    return bool(_POINTER.match(value))


@dataclass
class _Links:
    """The families a person is a child of: the one they were born into, the one that adopted them, and every FAMC xref."""

    birth: str | None = None
    adoptive: str | None = None
    by: str | None = None  # HUSB or WIFE when an ADOP event says only that parent of the adoptive family adopted them
    unlinked: list = field(default_factory=list)  # FAMC xrefs with a PEDI cronicl has no field for (foster, sealing)
    every: set = field(default_factory=set)


def _pedigree(node: Node) -> str:
    for sub in node.children:
        if sub.tag == "PEDI":
            return sub.value.strip().lower()
    return ""


def _adoption_family(node: Node) -> tuple[Node, str | None, str | None]:
    """An ADOP event without the FAMC line that names the adopting family, that family's xref, and who adopted.

    The last is HUSB or WIFE when the `ADOP` line under the FAMC says only one parent adopted, otherwise None (both).
    The line is only taken when nothing but that one `ADOP` hangs under it; any other detail stays on the event and
    is set aside with it.
    """
    for sub in node.children:
        if sub.tag == "FAMC" and sub.pointer:
            says = [g.value.strip().upper() for g in sub.children if g.tag == "ADOP" and not g.children]
            if len(says) == len(sub.children) <= 1 and all(s in ("BOTH", "HUSB", "WIFE") for s in says):
                rest = [c for c in node.children if c is not sub]
                by = says[0] if says and says[0] in ("HUSB", "WIFE") else None
                return Node(node.level, node.tag, node.value, node.xref, rest), sub.value.strip().strip("@"), by
    return node, None, None


def _person_from(node: Node, issues: list[Issue], sources: Sources | None = None) -> tuple[Person, _Links]:
    """Return (person with a placeholder id, the families they are a child of)."""
    xref = node.xref.strip("@")
    extra: list[Node] = []
    given = surname = None
    name_parts: dict = {}
    also: list[str] = []
    sex = "U"
    birth = death = None
    life_events: list[LifeEvent] = []
    famc: list[Node] = []
    adop_famc: str | None = None
    adop_by: str | None = None
    notes: list[str] = []
    media: list[MediaRef] = []
    seen: set[str] = set()
    for child in node.children:
        tag = child.tag
        if tag == "OBJE" and sources is not None:
            refs, rest = sources.media(child)
            media += refs
            if rest:
                extra.append(rest)
        elif tag == "NAME" and "NAME" not in seen:
            seen.add("NAME")
            given, surname, name_parts = _parse_name(child, extra)
        elif tag == "NAME":
            other = _other_name(child, extra)
            if other:
                also.append(other)
        elif tag == "SEX" and "SEX" not in seen:
            seen.add("SEX")
            value = child.value.strip().upper()
            if value in ("M", "F"):
                sex = value
            elif value not in ("", "U"):
                extra.append(child)  # keep unrecognised values (e.g. X) verbatim
        elif tag == "BIRT" and "BIRT" not in seen:
            seen.add("BIRT")
            birth = _event(child, "birth", xref, extra, issues, sources)
        elif tag == "DEAT" and "DEAT" not in seen:
            seen.add("DEAT")
            death = _event(child, "death", xref, extra, issues, sources)
        elif tag == "EVEN" and _typed_even(child):
            kind = _typed_even(child)[0]
            happened = _map_typed(child, extra, _event, kind, xref, extra, issues, sources)
            text = child.value.strip()
            life_events.append(
                LifeEvent(type=kind, date=happened.date, place=happened.place, value=text if text and text.upper() != "Y" else None,
                          note=happened.extra.get("note"), cite=list(happened.extra.get("cite", [])),
                          citations=happened.citations, media=happened.media)
            )
        elif tag in _EVENT_TAGS:
            if tag == "ADOP":
                child, found_family, found_by = _adoption_family(child)
                if found_family and not adop_famc:
                    adop_famc, adop_by = found_family, found_by
            kind, takes_value = _EVENT_TAGS[tag]
            happened = _event(child, kind, xref, extra, issues, sources)
            text = child.value.strip()
            life_events.append(
                LifeEvent(
                    type=kind, date=happened.date, place=happened.place,
                    value=(text or None) if takes_value else None,
                    note="\n".join(
                        n for n in (text if text and not takes_value and text.upper() not in ("Y", "N") else None, happened.extra.get("note")) if n
                    ) or None,
                    cite=list(happened.extra.get("cite", [])),
                    citations=happened.citations,
                    media=happened.media,
                )
            )
        elif tag == "FAMC":
            famc.append(child)
        elif tag == "FAMS":
            continue  # derived from the FAM records
        elif tag == "NOTE" and _note_text(child, sources):
            notes.append(_note_text(child, sources))
            if child.children:
                extra.append(child)  # e.g. 2 SOUR under the note
        else:
            extra.append(child)
    links = _Links(every={n.value.strip() for n in famc})
    birth_node = next((n for n in famc if _pedigree(n) in ("", "birth")), None)
    adopted_node = next((n for n in famc if _pedigree(n) == "adopted"), None)
    if adopted_node is not None:
        links.adoptive = adopted_node.value.strip()
    elif adop_famc:
        links.adoptive = f"@{adop_famc}@"  # an ADOP event names the family when the FAMC line does not
    if birth_node is not None and birth_node.value.strip() != links.adoptive:
        links.birth = birth_node.value.strip()
    if links.adoptive and adop_by and links.adoptive.strip("@") == adop_famc:
        links.by = adop_by
    links.unlinked = [n.value.strip() for n in famc if _pedigree(n) not in ("", "birth", "adopted")]
    used = [n for n in (birth_node, adopted_node) if n is not None]
    for found in famc:
        only_pedi = all(c.tag == "PEDI" and c.value.strip().lower() in ("birth", "adopted") and not c.children for c in found.children)
        if not any(found is u for u in used) or not only_pedi:
            extra.append(found)  # an unused link, or one with details we do not map (a note, a status, PEDI foster)
    person = Person(
        id=f"@{xref}",
        given=given,
        surname=surname,
        sex=sex,
        birth=birth,
        death=death,
        events=life_events,
        gedcom_id=xref,
        prefix=name_parts.get("prefix"),
        suffix=name_parts.get("suffix"),
        nickname=name_parts.get("nickname"),
        also=also,
        gedcom_extra=_lines(extra),
        body="\n\n".join(notes),
        media=media,
    )
    return person, links


def import_nodes(nodes: list[Node]) -> ImportResult:
    issues: list[Issue] = []
    skipped: dict[str, int] = {}
    indi_nodes: list[Node] = []
    fam_nodes: list[Node] = []
    seen: set[tuple[str, str]] = set()
    for node in nodes:
        if node.tag in ("INDI", "FAM") and node.xref and (node.tag, node.xref) in seen:
            # A second record with the same reference would overwrite the first and take over its links: keep the first.
            issues.append(Issue("W-GEDCOM-DUPLICATE-XREF", f"{node.xref.strip('@')}: a second {node.tag} record with this reference; kept the first, skipped this one"))
            skipped[node.tag] = skipped.get(node.tag, 0) + 1
        elif node.tag == "INDI" and node.xref:
            seen.add((node.tag, node.xref))
            indi_nodes.append(node)
        elif node.tag == "FAM" and node.xref:
            seen.add((node.tag, node.xref))
            fam_nodes.append(node)
        elif node.tag in ("SOUR", "NOTE", "REPO", "OBJE") and node.xref:
            continue  # counted below, once we know which ones a fact used
        else:
            skipped[node.tag] = skipped.get(node.tag, 0) + 1
    sources = Sources.from_nodes(nodes)
    indi_nodes.sort(key=lambda n: natural_key(n.xref.strip("@")))
    fam_nodes.sort(key=lambda n: natural_key(n.xref.strip("@")))

    people: list[Person] = []
    child_links: dict[str, _Links] = {}
    for node in indi_nodes:
        person, links = _person_from(node, issues, sources)
        people.append(person)
        child_links[person.gedcom_id] = links

    taken: set[str] = set()
    id_by_xref: dict[str, str] = {}
    for person in people:
        if person.given or person.surname:
            base = person_slug(person.given, person.surname)
        else:
            base = slugify(f"unknown-{person.gedcom_id}") or "person"
        person.id = unique_id(base, taken)
        taken.add(person.id)
        id_by_xref[person.gedcom_id] = person.id
    person_by_xref = {p.gedcom_id: p for p in people}
    person_by_id = {p.id: p for p in people}

    fam_order: list[str] = []
    fam_partners: dict[str, list[str]] = {}
    fam_children: dict[str, list[str]] = {}
    fam_rel: dict[str, dict] = {}
    fam_extra: dict[str, list[Node]] = {}
    fam_roles: dict[str, dict[str, str]] = {}  # family -> {HUSB: person id, WIFE: person id}
    fam_objects: dict[str, list[Node]] = {}  # family -> its OBJE lines
    for node in fam_nodes:
        xref = node.xref.strip("@")
        extra: list[Node] = []
        partners: list[str] = []
        roles: dict[str, str] = {}
        chil: list[str] = []
        rel_nodes: dict[str, list[Node]] = {}
        # A repeated role is a second partner only when the other role names nobody (two HUSB: a couple of two men).
        roles_named = {c.tag for c in node.children if c.tag in ("HUSB", "WIFE") and c.value.strip().strip("@") in id_by_xref}
        for child in node.children:
            tag = child.tag
            if tag in ("HUSB", "WIFE"):
                target = child.value.strip().strip("@")
                repeat_is_partner = len(roles_named) == 1 and len(partners) < 2 and id_by_xref.get(target) not in partners
                if target in id_by_xref and tag in roles and not repeat_is_partner:
                    # a family is one couple: the first HUSB and the first WIFE; another is set aside, never a third parent
                    issues.append(Issue("W-GEDCOM-EXTRA-PARTNER", f"{xref}: a second {tag} {child.value.strip()!r}; kept {tag} {person_by_id[roles[tag]].gedcom_id}, set this one aside"))
                    extra.append(child)
                elif target in id_by_xref:
                    if id_by_xref[target] not in partners:
                        partners.append(id_by_xref[target])
                        roles.setdefault(tag, id_by_xref[target])
                else:
                    issues.append(Issue("W-DANGLING-PARTNER", f"{xref}: {tag} {child.value!r} is not a known person"))
                    extra.append(child)
            elif tag == "CHIL":
                target = child.value.strip().strip("@")
                if target in person_by_xref:
                    chil.append(target)
                else:
                    issues.append(Issue("W-DANGLING-CHILD", f"{xref}: CHIL {child.value!r} is not a known person"))
                    extra.append(child)
            elif tag == "OBJE":
                fam_objects.setdefault(xref, []).append(child)
            elif tag in ("MARR", "ENGA", "DIV", "ANUL"):
                rel_nodes.setdefault(tag, []).append(child)
            elif _typed_even(child) and normal_type(_typed_even(child)[0]) in _FAM_TYPED and child.value.strip().upper() in ("", "Y"):
                rel_nodes.setdefault(_FAM_TYPED[normal_type(_typed_even(child)[0])], []).append(child)
            else:
                extra.append(child)
        rel: dict = {}
        for tag in _FAM_ORDER:
            # Only a node that asserts the event (payload Y, a DATE or a PLAC; for an EVEN its TYPE) can become a
            # partnership field; a bare tag, `N` and a NOTE-only node stay verbatim in `extra`. The first beginning
            # and the first ending win; an engagement is kept beside a beginning, or on its own.
            asserting = []
            # a real MARR, DIV ... comes before an EVEN of the same type; and an EVEN named after one of those tags
            # asserts it only the way the tag would (Y, a DATE or a PLAC), not by its TYPE alone
            for found in sorted(rel_nodes.get(tag, []), key=lambda n: n.tag == "EVEN"):
                if len(partners) >= 2 and (_asserts_event(found) or tag in _FAM_EVEN_ONLY):
                    asserting.append(found)
                else:
                    extra.append(found)
            for index, found in enumerate(asserting):
                if index > 0 or ("begin" if tag in _FAM_BEGIN else "end" if tag in _FAM_END else "enga") in rel:
                    extra.append(found)  # repeats, and a second beginning or ending
                elif tag in _FAM_BEGIN:
                    kind = _FAM_BEGIN[tag]
                    rel["begin"] = (kind, _map_typed(found, extra, _event, kind, xref, extra, issues, sources))
                elif tag in _FAM_END:
                    rel["end"] = (_FAM_END[tag], _map_typed(found, extra, _end_date, _FAM_END[tag] or "end", xref, extra, issues, sources))
                elif "end" in rel and "begin" not in rel and rel["end"][0] in ("divorce", "annulment"):
                    extra.append(found)  # ENGA beside a lone divorce or annulment: that ending is of a marriage
                else:
                    rel["enga"] = _map_typed(found, extra, _event, "engagement", xref, extra, issues, sources)
        fam_order.append(xref)
        fam_partners[xref] = partners
        fam_roles[xref] = roles
        fam_children[xref] = chil
        fam_rel[xref] = rel
        fam_extra[xref] = extra

    for person in people:
        links = child_links[person.gedcom_id]
        for famc, adopted in ((links.birth, False), (links.adoptive, True)):
            if famc is None:
                continue
            key = famc.strip("@")
            if key in fam_partners:
                if adopted:
                    alone = fam_roles[key].get(links.by) if links.by else None  # an ADOP event: only one of them adopted
                    person.adoptive_parents = [alone] if alone else list(fam_partners[key])
                else:
                    person.parents = list(fam_partners[key])
            else:
                issues.append(Issue("W-DANGLING-FAMC", f"{person.gedcom_id}: FAMC {famc!r} is not a known family"))
                person.gedcom_extra = "\n".join(filter(None, [person.gedcom_extra, f"1 FAMC {famc}" + ("\n2 PEDI adopted" if adopted else "")]))

    for person in people:
        for famc in child_links[person.gedcom_id].unlinked:
            issues.append(
                Issue("W-PEDI-UNMAPPED", f"{person.gedcom_id}: FAMC {famc} is a foster or sealing link, not a birth or adoptive one; not linked, kept in gedcom-extra")
            )

    linked_by_chil: dict[str, str] = {}  # child -> the family whose CHIL line set their parents
    for xref in fam_order:
        partners = fam_partners[xref]
        for child_xref in fam_children[xref]:
            child = person_by_xref.get(child_xref)
            if child is None:
                continue
            every = child_links[child_xref].every
            if not every and child_xref in linked_by_chil:
                if partners:
                    issues.append(
                        Issue("W-CHIL-CONFLICT", f"{child_xref}: CHIL of {xref} too, without a FAMC; kept the first family, {linked_by_chil[child_xref]}")
                    )
            elif not every:
                if partners:
                    linked_by_chil[child_xref] = xref
                    child.parents = list(partners)
                    issues.append(
                        Issue(
                            "W-CHIL-WITHOUT-FAMC",
                            f"{child_xref}: listed as CHIL of {xref} without a matching FAMC; linked",
                        )
                    )
            elif f"@{xref}@" not in every:
                issues.append(
                    Issue("W-CHIL-CONFLICT", f"{child_xref}: CHIL of {xref} but FAMC points at {', '.join(sorted(every))}; kept FAMC")
                )

    for xref in fam_order:
        partners = fam_partners[xref]
        owner = person_by_id[min(partners)] if partners else None
        found = _fam_partnerships(fam_rel[xref], max(partners)) if len(partners) >= 2 else []
        if found and owner is not None:
            owner.partnerships.extend(found)
        elif len(partners) >= 2 and owner is not None and not fam_children[xref]:
            owner.spouse.append(max(partners))
        extra_nodes = fam_extra[xref]
        for found_object in fam_objects.get(xref, []):
            if owner is None or len(partners) < 2:  # a media list belongs to a couple record: with no couple it is set aside
                extra_nodes.append(found_object)
                continue
            refs, rest = sources.media(found_object)
            owner.couple_media.setdefault(max(partners), []).extend(refs)
            if rest:
                extra_nodes.append(rest)
        if extra_nodes:
            block = _lines([Node(0, "FAM", "", f"@{xref}@", extra_nodes)])
            target = owner
            if target is None:
                for child_xref in fam_children[xref]:
                    if child_xref in person_by_xref:
                        target = person_by_xref[child_xref]
                        break
            if target is None:
                issues.append(Issue("W-FAM-EXTRA-DROPPED", f"{xref}: family has no members; its extra data was dropped"))
            else:
                target.gedcom_extra = "\n".join(filter(None, [target.gedcom_extra, block]))

    for node in nodes:  # source and note records no fact used are set aside, as before
        used = {"SOUR": sources.used, "NOTE": sources.used_notes, "REPO": sources.used_repos, "OBJE": sources.used_objects}.get(node.tag)
        if used is not None and node.xref and node.xref.strip("@") not in used:
            skipped[node.tag] = skipped.get(node.tag, 0) + 1
    return ImportResult(
        people=people, families=len(fam_nodes), issues=issues, skipped=skipped,
        sources=sorted(sources.sources.values(), key=lambda source: source.id),
        source_extra={sid: _lines(nodes) for sid, nodes in sorted(sources.leftovers.items())},
    )


def _has_media(result: ImportResult) -> bool:
    """True when anything imported carries `media:`, a shape that needs schema_version 4."""
    for person in result.people:
        facts = [*person.events, *person.partnerships, person.birth, person.death]
        if (
            person.media or any(person.couple_media.values()) or any(fact.media for fact in facts if fact is not None)
            or any(p.end_media for p in person.partnerships)
        ):
            return True
    return False


def _with_schema_version(text: str, version: int) -> str:
    """site.yml text saying `schema_version: <version>` unless it names a later one, the rest as it was."""
    found = re.search(r"(?m)^schema_version:[ \t]*[\"']?(\d*)[\"']?", text)
    if found:
        if found.group(1) and int(found.group(1)) >= version:
            return text
        return text[:found.start()] + f"schema_version: {version}" + text[found.end():]
    newline = "\r\n" if "\r\n" in text else "\n"
    return text + ("" if not text or text.endswith("\n") else newline) + f"schema_version: {version}{newline}"


def import_refusal(result: ImportResult, data_dir: Path, source: bytes) -> str | None:
    """Why writing this import into `data_dir` would be refused, or None when it is safe. The dry run says it too."""
    data_dir = Path(data_dir)
    if not source.strip():
        return "the file is empty"
    if not result.people and not (re.search(rb"(?m)^\s*0 HEAD\b", source) and re.search(rb"(?m)^\s*0 TRLR\b", source)):
        return "the file has no people in it; is it a GEDCOM file?"
    if not data_dir.is_dir():
        return f"{data_dir} is not a folder; run `cronicl init` there first"
    if (data_dir / "family").is_dir():
        return "this family is split over a family/ folder; import into an empty family.yml instead"
    existing, load_issues = load_tree(data_dir)
    if existing.people:
        return "the family already has people; import into an empty family (re-import is not supported)"
    if existing.sources:
        return "sources.yml already has sources; import into an empty family (re-import is not supported)"
    if sources_broken(load_issues):
        return "sources.yml cannot be read in full; fix it or move it away first"
    broken = next((i for i in load_issues if i.code == "E-BAD-FAMILY"), None)
    if broken is not None:  # an unreadable family.yml reads as empty; appending to it would bury the problem
        return f"family.yml cannot be read ({broken.message}); fix it or move it away first"
    if (result.sources or _has_media(result)) and any(i.code == "E-BAD-SITE-YML" for i in load_issues):
        return "site.yml cannot be read, and this import needs it to say schema_version: 4; fix it first"
    return None


def write_import_family(result: ImportResult, data_dir: Path, source: bytes, source_name: str) -> dict:
    """Write the imported people and couples as family.yml, keep the source in archive/, set leftovers aside."""
    from . import emit
    from .recordedit import without_empty_root
    from .safewrite import write_files

    data_dir = Path(data_dir)
    refusal = import_refusal(result, data_dir, source)
    if refusal:
        raise ImportRefused(refusal)
    specs = []
    couples: dict[tuple[str, str], list] = {}
    for person in result.people:
        spec = emit.spec_from_person(person)
        specs.append((person.id, spec))
        for entry in person.partnerships:
            if entry.with_id:
                couples.setdefault(tuple(sorted((person.id, entry.with_id))), []).append(entry)
        for other in person.spouse:
            couples.setdefault(tuple(sorted((person.id, other))), [])
    couple_media: dict[tuple[str, str], list] = {}
    for person in result.people:
        for other, refs in person.couple_media.items():
            pair = tuple(sorted((person.id, other)))
            couples.setdefault(pair, [])
            couple_media.setdefault(pair, []).extend(refs)
    couple_specs = [(a, b, {"events": emit.partnership_events(entries), "media": couple_media.get((a, b))}) for (a, b), entries in couples.items()]
    records = emit.family(specs, couple_specs)
    target = data_dir / "family.yml"
    previous = without_empty_root(target.read_text(encoding="utf-8")) if target.exists() else ""
    writes: dict[Path, str | bytes] = {target: (previous.rstrip("\n") + "\n\n" if previous.strip() else "") + records}
    leftovers = [(person.id, person.gedcom_extra) for person in result.people if person.gedcom_extra]
    if leftovers:
        lines = ["# GEDCOM lines the import could not map, by person. Nothing reads this file."]
        for pid, text in sorted(leftovers):
            lines += emit._bio(text, indent="", key=pid)
        writes[data_dir / "archive" / "gedcom-extra.yml"] = "\n".join(lines) + "\n"
    source_leftovers = [(sid, text) for sid, text in result.source_extra.items() if text]
    if source_leftovers:
        lines = ["# GEDCOM lines the import could not map, by source id. Nothing reads this file."]
        for sid, text in sorted(source_leftovers):
            lines += emit._bio(text, indent="", key=sid)
        writes[data_dir / "archive" / "gedcom-extra-sources.yml"] = "\n".join(lines) + "\n"
    if result.sources:
        writes[data_dir / "sources.yml"] = emit.sources(result.sources)
    if result.sources or _has_media(result):
        site = data_dir / "site.yml"
        writes[site] = _with_schema_version(site.read_bytes().decode("utf-8") if site.exists() else "", 4)
    digest = hashlib.sha256(source).hexdigest()[:8]
    archive = data_dir / "archive" / f"{Path(source_name).stem}-{digest}.ged"
    writes[archive] = source
    write_files(writes)  # all three files or none
    kept = []
    for name, wrote in (("gedcom-extra.yml", leftovers), ("gedcom-extra-sources.yml", source_leftovers)):
        old_extra = data_dir / "archive" / name
        if not wrote and old_extra.exists():
            # left by an earlier import: export would graft it onto these people or sources, so it moves aside rather than vanishes
            kept_extra = old_extra.with_name(old_extra.name + ".bak")
            old_extra.replace(kept_extra)
            kept.append(str(kept_extra))
    return {"people": len(result.people), "families": result.families, "archive": str(archive),
            "moved_extras": kept}
