from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .dates import parse_date, plain_form, runs_backwards
from .familycheck import family_person_issues
from .issues import Issue
from .generations import generation_conflict
from .media import ALLOWED, MAX_BYTES, resolve, safe_relative
from .model import Person, Tree
from .relations import all_parents, build_relations
from .sourcecheck import source_issues
from .slug import is_valid_id


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


def _data_dir(person: Person):
    """The data folder a person was read from (family.yml sits in it)."""
    depth = len(Path(person.source).parts) if person.source else 2
    return person.path.parents[depth - 1]


def _check_portrait(person: Person, out: list[Issue]) -> None:
    """One issue at most, in this order: unsafe path, wrong type, missing file, oversized file."""
    value, where = person.portrait, person.location
    if not safe_relative(value):
        out.append(Issue("E-PORTRAIT-PATH", f"{person.id}: portrait {value!r} must be a path inside media/", where))
        return
    if not value.lower().endswith(ALLOWED):
        out.append(Issue("W-PORTRAIT-TYPE", f"{person.id}: portrait {value!r} is not one of {', '.join(ALLOWED)}", where))
        return
    if person.path is None:
        return
    media = _data_dir(person) / "media"
    found = resolve(media, value)
    if found is None:
        candidate = media / value
        if candidate.exists() or candidate.is_symlink():
            out.append(Issue("E-PORTRAIT-PATH", f"{person.id}: portrait {value!r} leaves media/", where))
        else:
            out.append(Issue("W-PORTRAIT-MISSING", f"{person.id}: portrait file {value!r} is not in media/", where))
        return
    if found.stat().st_size > MAX_BYTES:
        out.append(Issue("W-PORTRAIT-LARGE", f"{person.id}: portrait {value!r} is over 1 MB; shrink it before publishing", where))


def _cycle_members(parents: dict[str, list[str]]) -> set[str]:
    """Everyone who is their own ancestor: every member of a loop of two or more people (a strongly connected
    component, found with Tarjan's algorithm), and anyone listed as their own parent. The result does not depend on
    the order records were read in."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    bad: set[str] = {pid for pid, ups in parents.items() if pid in ups}
    for start in sorted(parents):
        if start in index:
            continue
        index[start] = low[start] = len(index)
        stack.append(start)
        on_stack.add(start)
        work = [(start, iter(parents[start]))]
        while work:
            node, ups = work[-1]
            for nxt in ups:
                if nxt not in index:
                    index[nxt] = low[nxt] = len(index)
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, iter(parents.get(nxt, []))))
                    break
                if nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    component = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == node:
                            break
                    if len(component) > 1:
                        bad.update(component)
    return bad


def _check_person(person: Person, issues: list[Issue], linked: frozenset = frozenset()) -> None:
    """The checks on a person's own fields; their dates, events and couples are checked from the raw record (familycheck)."""
    where = person.location
    if not is_valid_id(person.id):
        issues.append(Issue("E-INVALID-ID", f"person id {person.id!r} is not a valid id", where))
    if not (person.given or person.surname) and person.id not in linked:  # a nameless partner or parent is a placeholder
        issues.append(Issue("W-NO-NAME", f"{person.id}: person has no name", where))
    if person.sex not in ("M", "F", "U"):
        issues.append(Issue("W-BAD-SEX", f"{person.id}: sex {person.sex!r} is not M, F or U", where))
    if person.portrait:
        _check_portrait(person, issues)


def _year(event) -> int | None:
    """The year of a plain (unqualified) date; None for anything vague, so only certain contradictions are reported."""
    parsed = parse_date(event.date) if event is not None and event.date else None
    return parsed.year if parsed is not None and parsed.qualifier is None and not parsed.approx else None


def _line_of(person: Person, key: str):
    raw = getattr(person, "raw", None)
    lines = getattr(raw, "lines", None) or {}
    return lines.get(key, person.line) if person.source else None


def _date_sanity(tree: Tree, relations, issues: list[Issue]) -> None:
    """Contradictions between plain dates: birth after death, a child before a parent or long after a parent's death."""
    for pid, person in sorted(tree.people.items()):
        born, died = _year(person.birth), _year(person.death)
        born_plain = plain_form(person.birth.date) if _year(person.birth) is not None else None
        died_plain = plain_form(person.death.date) if _year(person.death) is not None else None
        if born is not None and died is not None and runs_backwards(born_plain, died_plain):
            issues.append(Issue("W-BIRTH-AFTER-DEATH", f"{pid}: born ({born_plain}) after dying ({died_plain})", person.location, _line_of(person, "death")))
        if born is None:
            continue
        for parent_id in relations.birth_parents.get(pid, []):  # adopters' dates say nothing about a birth
            parent = tree.people.get(parent_id)
            if parent is None:
                continue
            parent_born, parent_died = _year(parent.birth), _year(parent.death)
            if parent_born is not None and born < parent_born:
                issues.append(Issue("W-CHILD-BEFORE-PARENT", f"{pid}: born ({born}) before their parent {parent_id} ({parent_born})", person.location, _line_of(person, "birth")))
            elif parent_died is not None and born > parent_died + 1:
                issues.append(Issue("W-CHILD-AFTER-PARENT-DEATH", f"{pid}: born ({born}) more than a year after their parent {parent_id} died ({parent_died})", person.location, _line_of(person, "birth")))


def guard(label: str, step, issues: list[Issue], path: str | None = None) -> None:
    """Run one validation step; an unexpected exception becomes an issue instead of hiding every other finding."""
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - the point is to survive any bug in a rule
        issues.append(Issue("E-VALIDATOR", f"{label}: validation failed: {exc}", path))


def check_tree(tree: Tree, load_issues: list[Issue] | None = None) -> list[Issue]:
    issues: list[Issue] = list(load_issues or [])
    try:
        relations = build_relations(tree)
    except Exception as exc:  # noqa: BLE001
        issues.append(Issue("E-VALIDATOR", f"relations: validation failed: {exc}"))
        return sorted(issues, key=lambda i: (i.path or "", i.code, i.message))
    issues += relations.issues

    linked = {p for table in (relations.birth_parents, relations.adoptive_parents) for ps in table.values() for p in ps} | {p for p in tree.people if relations.couples_of.get(p)}
    linked = frozenset(linked)

    def person_step(person: Person) -> None:
        local: list[Issue] = []
        _check_person(person, local, linked)
        issues.extend(replace(i, line=person.line) if person.source and i.line is None else i for i in local)
        issues.extend(family_person_issues(person))

    for person in tree.people.values():
        guard(person.id, lambda person=person: person_step(person), issues, person.location)

    guard("dates", lambda: _date_sanity(tree, relations, issues), issues)
    guard("sources", lambda: issues.extend(source_issues(tree)), issues, "sources.yml")

    def cycles_step() -> None:
        # every parent link: a loop through a birth line hidden by adoption counts
        cycle_members = _cycle_members({pid: all_parents(relations, pid) for pid in tree.people})
        for pid in sorted(cycle_members):
            issues.append(Issue("E-CYCLE", f"{pid}: person is their own ancestor", tree.people[pid].location, tree.people[pid].line))
        if not cycle_members:
            conflict = generation_conflict(tree, relations)
            if conflict:
                issues.append(Issue("E-GENERATION-CONFLICT", conflict))

    guard("cycles", cycles_step, issues)

    return sorted(issues, key=lambda i: (i.path or "", i.code, i.message))
