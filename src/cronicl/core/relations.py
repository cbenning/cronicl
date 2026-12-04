from __future__ import annotations

from dataclasses import dataclass, field

from .dates import plain_form
from .issues import Issue
from .model import Partnership, Tree


@dataclass
class CouplePartnership:
    """One merged partnership of a couple, as declared across both partners' files."""

    type: str = "unknown"
    start: str | None = None
    end: str | None = None
    end_reason: str | None = None
    place: str | None = None
    note: str | None = None


@dataclass
class Couple:
    id: str
    partners: list[str]
    partnerships: list[CouplePartnership] = field(default_factory=list)

    @property
    def ended(self) -> bool:
        return bool(self.partnerships) and self.partnerships[-1].end is not None


@dataclass
class Relations:
    """`parents` is who the tree draws above each person: their adoptive parents when any are recorded, otherwise
    their birth parents. `birth_parents` and `adoptive_parents` keep the two kinds apart."""

    parents: dict[str, list[str]] = field(default_factory=dict)
    birth_parents: dict[str, list[str]] = field(default_factory=dict)
    adoptive_parents: dict[str, list[str]] = field(default_factory=dict)
    raised_elsewhere: dict[str, list[str]] = field(default_factory=dict)  # a birth parent -> children an adoptive family raised
    birth_couple: dict[str, str] = field(default_factory=dict)
    couples: dict[str, Couple] = field(default_factory=dict)
    kids: dict[str, list[str]] = field(default_factory=dict)
    couples_of: dict[str, list[str]] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)


def all_parents(relations: Relations, pid: str) -> list[str]:
    """Every parent of `pid`, birth parents first (from their own `parents:` or someone else's `children:`), then
    adoptive parents. Kinship rules (loops, parent counts) use this: `parents` hides the birth line of an adoptee."""
    found = list(relations.birth_parents.get(pid, []))
    found += [p for p in relations.adoptive_parents.get(pid, []) if p not in found]
    return found


def all_children(relations: Relations, pid: str) -> list[str]:
    """Everyone who has `pid` among their parents of any kind, sorted."""
    people = set(relations.birth_parents) | set(relations.adoptive_parents)
    return sorted(child for child in people if pid in all_parents(relations, child))


def ancestors(relations: Relations, pid: str) -> set[str]:
    """Everyone above `pid` through any parent link (`pid` itself only when they are their own ancestor)."""
    return _walk(pid, lambda person: all_parents(relations, person))


def descendants(relations: Relations, pid: str) -> set[str]:
    """Everyone below `pid` through any parent link (`pid` itself only when they are their own ancestor)."""
    below: dict[str, list[str]] = {}
    for child in sorted(set(relations.birth_parents) | set(relations.adoptive_parents)):
        for parent in all_parents(relations, child):
            below.setdefault(parent, []).append(child)
    return _walk(pid, lambda person: below.get(person, []))


def _walk(pid: str, step) -> set[str]:
    seen: set[str] = set()
    stack = [pid]
    while stack:
        for nxt in step(stack.pop()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def couple_id(partners: list[str]) -> str:
    ordered = sorted(partners)
    return "+".join(ordered) if len(ordered) > 1 else f"{ordered[0]}+"


_VAGUE_TYPES = (None, "unknown")
_MERGED_FIELDS = ("start", "end", "end_reason", "place", "note")


def _same_partnership(group: CouplePartnership, entry: Partnership) -> bool:
    types_agree = group.type == "unknown" or entry.type in _VAGUE_TYPES or group.type == entry.type
    return types_agree and _starts_agree(group.start, entry.start)


def _starts_agree(a: str | None, b: str | None) -> bool:
    """Missing agrees with anything; a less precise date agrees with a more precise one that starts with it."""
    if a is None or b is None:
        return True
    a, b = plain_form(a) or a, plain_form(b) or b
    return a.startswith(b) or b.startswith(a)


def _merge(group: CouplePartnership, entry: Partnership, pair: tuple[str, ...], issues: list[Issue]) -> None:
    if group.type == "unknown" and entry.type not in _VAGUE_TYPES:
        group.type = entry.type
    for name in _MERGED_FIELDS:
        value = getattr(entry, name)
        if value is None:
            continue
        current = getattr(group, name)
        if name == "start" and current is not None:
            # _same_partnership already established that the two starts agree: keep the more precise one.
            if len(plain_form(value) or value) > len(plain_form(current) or current):
                group.start = value
            continue
        if current is None:
            setattr(group, name, value)
        elif current != value:
            issues.append(
                Issue(
                    "W-PARTNERSHIP-CONFLICT",
                    f"{' and '.join(pair)}: differing {name} ({current!r} vs {value!r}); using the first",
                )
            )


def _start_key(group: CouplePartnership) -> tuple[bool, str]:
    return (group.start is None, plain_form(group.start) or (group.start or ""))


def build_relations(tree: Tree) -> Relations:
    people = tree.people
    issues: list[Issue] = []

    def line_of(pid: str, key: str | None = None) -> int | None:
        person = people[pid]
        raw = person.raw
        if key and raw is not None and hasattr(raw, "lines") and key in raw.lines:
            return raw.lines[key]
        return person.line

    def dangling(owner: str, field_name: str, target: str) -> None:
        issues.append(
            Issue(
                "E-DANGLING-REF",
                f"{owner}: {field_name} {target!r} does not exist",
                people[owner].location,
                line_of(owner, field_name.split(".")[0]),
            )
        )

    # Effective parents: declared `parents` first, then down-declared `children`, in sorted order.
    declared: dict[str, list[str]] = {pid: [] for pid in people}
    for pid in sorted(people):
        for parent in people[pid].parents:
            if parent not in people:
                dangling(pid, "parents", parent)
            elif parent not in declared[pid]:
                declared[pid].append(parent)
    for pid in sorted(people):
        for child in people[pid].children:
            if child not in people:
                dangling(pid, "children", child)
            elif pid not in declared[child]:
                declared[child].append(pid)
    for pid in sorted(declared):
        if len(declared[pid]) > 2:
            issues.append(
                Issue(
                    "W-TOO-MANY-PARENTS",
                    f"{pid}: {len(declared[pid])} parents declared; using {declared[pid][:2]}",
                    people[pid].location,
                    line_of(pid, "parents"),
                )
            )
            declared[pid] = declared[pid][:2]

    adoptive: dict[str, list[str]] = {pid: [] for pid in people}
    for pid in sorted(people):
        for parent in people[pid].adoptive_parents:
            if parent not in people:
                dangling(pid, "adoptive-parents", parent)
            elif parent not in adoptive[pid]:
                adoptive[pid].append(parent)
        if len(adoptive[pid]) > 2:
            issues.append(
                Issue(
                    "W-TOO-MANY-ADOPTIVE-PARENTS",
                    f"{pid}: {len(adoptive[pid])} adoptive parents declared; using {adoptive[pid][:2]}",
                    people[pid].location,
                    line_of(pid, "adoptive-parents"),
                )
            )
            adoptive[pid] = adoptive[pid][:2]
    birth = {pid: list(ids) for pid, ids in declared.items()}
    declared = {pid: adoptive[pid] or declared[pid] for pid in declared}  # the tree draws the adoptive family when there is one

    # Spouse and marriage pairs, declared on either end.
    pairs: set[tuple[str, ...]] = set()
    merged: dict[tuple[str, ...], list[CouplePartnership]] = {}
    in_order: set[tuple[str, ...]] = set()  # couples whose partnerships came from one record's events, already in order
    for pid in sorted(people):
        person = people[pid]
        for other in person.spouse:
            if other not in people:
                dangling(pid, "spouse", other)
            elif other == pid:
                issues.append(Issue("W-SELF-REFERENCE", f"{pid}: lists themselves as spouse", person.location))
            else:
                pairs.add(tuple(sorted((pid, other))))
        for marriage in person.partnerships:
            other = marriage.with_id
            if not other:
                issues.append(
                    Issue("W-PARTNERSHIP-NO-PARTNER", f"{pid}: partnership entry names no partner (with:)", person.location)
                )
            elif other not in people:
                dangling(pid, "partnerships.with", other)
            elif other == pid:
                issues.append(Issue("W-SELF-REFERENCE", f"{pid}: partnership with themselves", person.location))
            else:
                key = tuple(sorted((pid, other)))
                pairs.add(key)
                groups = merged.setdefault(key, [])
                if marriage.distinct:
                    in_order.add(key)
                for group in groups:
                    if not marriage.distinct and _same_partnership(group, marriage):
                        _merge(group, marriage, key, issues)
                        break
                else:
                    groups.append(
                        CouplePartnership(
                            type=marriage.type or "unknown",
                            start=marriage.start,
                            end=marriage.end,
                            end_reason=marriage.end_reason,
                            place=marriage.place,
                            note=marriage.note,
                        )
                    )

    couples: dict[str, Couple] = {}
    birth_couple: dict[str, str] = {}
    for child in sorted(declared):
        if not declared[child]:
            continue
        cid = couple_id(declared[child])
        couples.setdefault(cid, Couple(cid, sorted(declared[child])))
        birth_couple[child] = cid
    for key in sorted(pairs):
        cid = couple_id(list(key))
        couples.setdefault(cid, Couple(cid, list(key)))
    for key, groups in sorted(merged.items()):
        couples[couple_id(list(key))].partnerships = groups if key in in_order else sorted(groups, key=_start_key)

    kids: dict[str, list[str]] = {cid: [] for cid in couples}
    for child, cid in birth_couple.items():
        kids[cid].append(child)
    for cid in kids:
        kids[cid].sort()
    couples_of: dict[str, list[str]] = {pid: [] for pid in people}
    for cid, couple in couples.items():
        for pid in couple.partners:
            couples_of[pid].append(cid)
    for pid in couples_of:
        couples_of[pid].sort()

    raised_elsewhere: dict[str, list[str]] = {pid: [] for pid in people}
    for child in sorted(people):
        if adoptive[child]:
            for parent in birth[child]:
                if parent not in adoptive[child]:
                    raised_elsewhere[parent].append(child)

    return Relations(
        parents=declared,
        birth_parents=birth,
        adoptive_parents=adoptive,
        raised_elsewhere=raised_elsewhere,
        birth_couple=birth_couple,
        couples=couples,
        kids=kids,
        couples_of=couples_of,
        issues=issues,
    )
