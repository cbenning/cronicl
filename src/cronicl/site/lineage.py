from __future__ import annotations

from ..core.dates import date_year, format_years
from ..core.model import Tree
from ..core.relations import Relations


def _node(tree: Tree, pid: str) -> dict:
    person = tree.people[pid]
    return {
        "id": pid,
        "name": person.display_name,
        "years": format_years(person.birth.date if person.birth else None, person.death.date if person.death else None),
    }


def _repeat(tree: Tree, pid: str) -> dict:
    """A person already listed higher up the outline: a short stub, so pedigree collapse cannot multiply the list."""
    return {**_node(tree, pid), "children": [], "note": "see above", "repeat": True}


MAX_GENERATIONS = 12  # a safety stop for very deep (or very tangled) files; real trees end long before


def ancestor_outline(tree: Tree, relations: Relations, pid: str, generations: int = MAX_GENERATIONS) -> list[dict]:
    """The person's parents, their parents and so on, in the same shape as `descendant_outline` (nested under "children").

    Only people who are recorded appear, and a person who is their own ancestor (a data error) ends the branch. Each
    ancestor is listed in full once, where they first appear; later appearances (cousin marriages) are stubs.
    """
    seen = {pid}

    def build(current: str, level: int) -> list[dict]:
        out = []
        if level > generations:
            return out
        for parent in relations.parents.get(current, []):
            if parent == pid or parent == current or parent not in tree.people:
                continue
            if parent in seen:
                out.append(_repeat(tree, parent))
                continue
            seen.add(parent)
            node = _node(tree, parent)
            node["children"] = build(parent, level + 1)
            out.append(node)
        return out

    return build(pid, 1)


def descendant_outline(tree: Tree, relations: Relations, pid: str, generations: int = MAX_GENERATIONS) -> list[dict]:
    """The person's children, their children and so on, each level ordered by birth year (unknown last).

    Each descendant is listed in full once, where they first appear; later appearances (a child of two descendants)
    are stubs. The outline stops after `generations` levels.
    """
    seen = {pid}

    def key(kid: str):
        person = tree.people[kid]
        year = date_year(person.birth.date) if person.birth else None
        return (year is None, year or 0, person.display_name.lower(), kid)

    def build(current: str, level: int) -> list[dict]:
        out: list[dict] = []
        if level > generations:
            return out
        kids: set[str] = set()
        for cid in relations.couples_of.get(current, []):
            kids.update(relations.kids.get(cid, []))
        for kid in sorted(kids, key=key):
            if kid == pid or kid == current:
                continue
            if kid in seen:
                out.append(_repeat(tree, kid))
                continue
            seen.add(kid)
            node = _node(tree, kid)
            node["children"] = build(kid, level + 1)
            out.append(node)
        return out

    return build(pid, 1)


def count_people(outline: list[dict]) -> int:
    """How many different people the outline lists (stubs for someone already listed are not counted again)."""
    return sum(0 if node.get("repeat") else 1 + count_people(node["children"]) for node in outline)
