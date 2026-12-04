from __future__ import annotations

import codecs
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from .dates import from_gedcom
from .issues import Issue
from .model import Event, LifeEvent, Partnership, Person
from .slug import natural_key, person_slug, slugify, unique_id
from .store import load_tree


class GedcomError(Exception):
    """The GEDCOM file cannot be read."""


@dataclass
class Node:
    level: int
    tag: str
    value: str = ""
    xref: str | None = None
    children: list["Node"] = field(default_factory=list)


_LINE = re.compile(r"^\s*(\d+)\s+(?:(@[^@\s]+@)\s+)?(\S+)(?:\s(.*))?$")
_CHAR = re.compile(r"^\s*1\s+CHAR\s+(\S+)", re.M | re.I)


def decode_gedcom(data: bytes) -> str:
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8):].decode("utf-8", errors="strict")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    head = data[:4096].decode("ascii", errors="ignore")
    match = _CHAR.search(head)
    charset = match.group(1).upper() if match else "UTF-8"
    try:
        if charset in ("UTF-8", "UTF8"):
            return data.decode("utf-8")
        if charset in ("ASCII", "ANSI", "WINDOWS-1252", "CP1252", "IBM WINDOWS", "IBM-WINDOWS"):
            return data.decode("cp1252", errors="replace")
        if charset in ("UNICODE", "UTF-16"):
            return data.decode("utf-16")
    except UnicodeDecodeError as exc:
        raise GedcomError(f"file is not valid {charset}: {exc}") from exc
    if charset == "ANSEL":
        raise GedcomError("ANSEL encoding is not supported; re-export the file as UTF-8")
    raise GedcomError(f"unsupported character set {charset!r}")


def parse_nodes(text: str) -> tuple[list[Node], list[Issue]]:
    roots: list[Node] = []
    issues: list[Issue] = []
    stack: list[Node] = []
    for number, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        if not raw.strip():
            continue
        match = _LINE.match(raw)
        if not match:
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
        if upper == "CONT":
            parent.value += "\n" + value
            continue
        if upper == "CONC":
            parent.value += value
            continue
        node = Node(level, upper, value, xref)
        parent.children.append(node)
        stack.append(node)

    def unescape(node: Node) -> None:  # GEDCOM writes a literal @ as @@; only after CONT / CONC lines are joined
        node.value = node.value.replace("@@", "@")
        for child in node.children:
            unescape(child)

    for root in roots:
        unescape(root)
    return roots, issues


# ------------------------------------------------------------ import mapping

_NAME = re.compile(r"^\s*([^/]*)(?:/([^/]*)/)?\s*(.*?)\s*$")


@dataclass
class ImportResult:
    people: list[Person]
    families: int
    issues: list[Issue]
    skipped: dict[str, int]


class ImportRefused(Exception):
    """The data directory is not in a state where an import is safe."""


def _node_lines(node: Node) -> list[str]:
    head = str(node.level)
    if node.xref:
        head += f" {node.xref}"
    head += f" {node.tag}"
    parts = node.value.split("\n") if node.value else [""]
    lines = [head + (f" {parts[0]}" if parts[0] else "")]
    lines += [f"{node.level + 1} CONT {part}" for part in parts[1:]]
    for child in node.children:
        lines += _node_lines(child)
    return lines


def _lines(nodes: list[Node]) -> str | None:
    out: list[str] = []
    for node in nodes:
        out += _node_lines(node)
    return "\n".join(out) or None


class Sources:
    """The level-0 SOUR records of a file, by xref, and which of them a fact has used."""

    def __init__(self, texts: dict[str, str] | None = None) -> None:
        self.texts = texts or {}
        self.used: set[str] = set()

    @classmethod
    def from_nodes(cls, nodes: list[Node]) -> "Sources":
        texts: dict[str, str] = {}
        for node in nodes:
            if node.tag != "SOUR" or not node.xref:
                continue
            for tag in ("TITL", "ABBR", "TEXT"):
                found = next((c.value.strip() for c in node.children if c.tag == tag and c.value.strip()), None)
                if found:
                    texts[node.xref.strip("@")] = found
                    break
        return cls(texts)

    def cite(self, node: Node) -> str | None:
        """The citation text of a `SOUR` line: a pointer resolves to its record's title; inline text is itself."""
        value = node.value.strip()
        if _is_pointer(value):
            key = value.strip("@")
            if key in self.texts:
                self.used.add(key)
                return self.texts[key]
            return None
        return value or None


def _event(node: Node, label: str, owner: str, extra: list[Node], issues: list[Issue], sources: "Sources | None" = None) -> Event:
    """Map a BIRT/DEAT/MARR node; unmapped sub-lines are appended to `extra`."""
    date = place = None
    cites: list[str] = []
    notes: list[str] = []
    leftovers: list[Node] = []
    for child in node.children:
        if child.tag == "SOUR" and sources is not None:
            text = sources.cite(child)
            if text:
                cites.append(text)
                if child.children:  # a PAGE, QUAY or the like: kept, tied to the source's text
                    leftovers.append(Node(child.level, "SOUR", text, None, child.children))
                continue
        if child.tag == "NOTE" and child.value.strip() and not _is_pointer(child.value.strip()) and not child.children:
            notes.append(child.value.strip())
            continue
        if child.tag == "DATE" and date is None:
            value, ok = from_gedcom(child.value)
            date = value or None
            if value and not ok and label == "death":
                # a DEAT with words for a date (Stillborn, Deceased, Bef. 1990) still says the person died
                notes.append(f"Date as recorded: {value}")
                date = "unknown"
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} kept as a note; the death is dated unknown"))
            elif value and not ok:
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} kept as text"))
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
    if cites:
        facts["cite"] = cites
    return Event(date=date, place=place, extra=facts)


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


def _end_date(node: Node, label: str, owner: str, extra: list[Node], issues: list[Issue]) -> str:
    """DIV/ANUL: the DATE becomes the partnership `end` (or "unknown"); PLAC and anything else is kept as passthrough."""
    date = None
    leftovers: list[Node] = []
    for child in node.children:
        if child.tag == "DATE" and date is None:
            value, ok = from_gedcom(child.value)
            date = value or None
            if value and not ok:
                issues.append(Issue("W-DATE-UNPARSED", f"{owner}: {label} date {value!r} kept as text"))
            if child.children:
                leftovers.append(child)
        else:
            leftovers.append(child)
    if leftovers:
        extra.append(Node(node.level, node.tag, "", None, leftovers))
    return date or "unknown"


def _fam_partnership(rel: dict, other: str) -> Partnership | None:
    if "marr" in rel or "div" in rel or "anul" in rel:
        start = rel.get("marr")
        entry = Partnership(other, "marriage", start.date if start else None, place=start.place if start else None)
        if start:
            entry.note, entry.cite = start.extra.get("note"), list(start.extra.get("cite", []))
        if "div" in rel:
            entry.end, entry.end_reason = rel["div"], "divorce"
        elif "anul" in rel:
            entry.end, entry.end_reason = rel["anul"], "annulment"
        return entry
    if "enga" in rel:
        engaged = rel["enga"]
        return Partnership(other, "engagement", engaged.date, place=engaged.place, note=engaged.extra.get("note"), cite=list(engaged.extra.get("cite", [])))
    return None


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


def _is_pointer(value: str) -> bool:
    return value.startswith("@") and value.endswith("@")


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
        if sub.tag == "FAMC" and _is_pointer(sub.value.strip()):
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
    seen: set[str] = set()
    for child in node.children:
        tag = child.tag
        if tag == "NAME" and "NAME" not in seen:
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
        elif tag in _EVENT_TAGS:
            if tag == "ADOP":
                child, found_family, found_by = _adoption_family(child)
                if found_family and not adop_famc:
                    adop_famc, adop_by = found_family, found_by
            kind, takes_value = _EVENT_TAGS[tag]
            if any(sub.tag == "DATE" and sub.value.strip() and not from_gedcom(sub.value)[1] for sub in child.children):
                extra.append(child)  # a date cronicl cannot convert stays exactly as written, in gedcom_extra
                continue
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
                )
            )
        elif tag == "FAMC":
            famc.append(child)
        elif tag == "FAMS":
            continue  # derived from the FAM records
        elif tag == "NOTE" and child.value and not _is_pointer(child.value.strip()):
            notes.append(child.value)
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
        elif node.tag == "SOUR" and node.xref:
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
    for node in fam_nodes:
        xref = node.xref.strip("@")
        extra: list[Node] = []
        partners: list[str] = []
        roles: dict[str, str] = {}
        chil: list[str] = []
        rel_nodes: dict[str, list[Node]] = {}
        for child in node.children:
            tag = child.tag
            if tag in ("HUSB", "WIFE"):
                target = child.value.strip().strip("@")
                if target in id_by_xref and tag in roles:
                    # a family is one couple: the first HUSB and the first WIFE; another is set aside, never a third parent
                    issues.append(Issue("W-GEDCOM-EXTRA-PARTNER", f"{xref}: a second {tag} {child.value.strip()!r}; kept {tag} {person_by_id[roles[tag]].gedcom_id}, set this one aside"))
                    extra.append(child)
                elif target in id_by_xref:
                    if id_by_xref[target] not in partners:
                        partners.append(id_by_xref[target])
                        roles[tag] = id_by_xref[target]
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
            elif tag in ("MARR", "ENGA", "DIV", "ANUL"):
                rel_nodes.setdefault(tag, []).append(child)
            else:
                extra.append(child)
        rel: dict = {}
        for tag in ("MARR", "DIV", "ANUL", "ENGA"):
            # Only a node that asserts the event (payload Y, a DATE or a PLAC) can become a partnership field;
            # a bare tag, `N` and a NOTE-only node stay verbatim in `extra`. The first asserting node of a kind wins.
            asserting = []
            for found in rel_nodes.get(tag, []):
                if len(partners) >= 2 and _asserts_event(found):
                    asserting.append(found)
                else:
                    extra.append(found)
            for index, found in enumerate(asserting):
                if index > 0:
                    extra.append(found)  # repeats
                elif tag == "MARR":
                    rel["marr"] = _event(found, "marriage", xref, extra, issues, sources)
                elif tag == "DIV":
                    rel["div"] = _end_date(found, "divorce", xref, extra, issues)
                elif tag == "ANUL":
                    if "div" in rel:
                        extra.append(found)
                    else:
                        rel["anul"] = _end_date(found, "annulment", xref, extra, issues)
                elif "marr" in rel or "div" in rel or "anul" in rel:  # ENGA: only when it becomes the result
                    extra.append(found)
                else:
                    rel["enga"] = _event(found, "engagement", xref, extra, issues, sources)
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
        partnership = _fam_partnership(fam_rel[xref], max(partners)) if len(partners) >= 2 else None
        if partnership is not None and owner is not None:
            owner.partnerships.append(partnership)
        elif len(partners) >= 2 and owner is not None and not fam_children[xref]:
            owner.spouse.append(max(partners))
        extra_nodes = fam_extra[xref]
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

    for node in nodes:  # source records no fact used are set aside, as before
        if node.tag == "SOUR" and node.xref and node.xref.strip("@") not in sources.used:
            skipped["SOUR"] = skipped.get("SOUR", 0) + 1
    return ImportResult(people=people, families=len(fam_nodes), issues=issues, skipped=skipped)


def write_import_family(result: ImportResult, data_dir: Path, source: bytes, source_name: str) -> dict:
    """Write the imported people and couples as family.yml, keep the source in archive/, set leftovers aside."""
    from . import emit
    from .family import has_family

    data_dir = Path(data_dir)
    if (data_dir / "family").is_dir():
        raise ImportRefused("this family is split over a family/ folder; import into an empty family.yml instead")
    existing, load_issues = load_tree(data_dir)
    if existing.people:
        raise ImportRefused("the family already has people; import into an empty family (re-import is not supported)")
    broken = next((i for i in load_issues if i.code == "E-BAD-FAMILY"), None)
    if broken is not None:  # an unreadable family.yml reads as empty; appending to it would bury the problem
        raise ImportRefused(f"family.yml cannot be read ({broken.message}); fix it or move it away first")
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
    couple_specs = [(a, b, {"events": emit.partnership_events(entries)}) for (a, b), entries in couples.items()]
    records = emit.family(specs, couple_specs)
    target = data_dir / "family.yml"
    previous = target.read_text(encoding="utf-8") if target.exists() else ""
    target.write_text((previous.rstrip("\n") + "\n\n" if previous.strip() else "") + records, encoding="utf-8")
    leftovers = [(person.id, person.gedcom_extra) for person in result.people if person.gedcom_extra]
    if leftovers:
        lines = ["# GEDCOM lines the import could not map, by person. Nothing reads this file."]
        for pid, text in sorted(leftovers):
            lines += emit._bio(text, indent="", key=pid)
        (data_dir / "archive").mkdir(parents=True, exist_ok=True)
        (data_dir / "archive" / "gedcom-extra.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif (data_dir / "archive" / "gedcom-extra.yml").exists():
        (data_dir / "archive" / "gedcom-extra.yml").unlink()  # left by an earlier import: export would graft it onto these people
    digest = hashlib.sha256(source).hexdigest()[:8]
    archive = data_dir / "archive" / f"{Path(source_name).stem}-{digest}.ged"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(source)
    return {"people": len(result.people), "families": result.families, "archive": str(archive)}
