from __future__ import annotations

from collections import deque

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
    """A person listed in full somewhere else in the outline: a short stub, so pedigree collapse cannot multiply the list."""
    return {**_node(tree, pid), "children": [], "note": "listed elsewhere", "repeat": True}


MAX_GENERATIONS = 12  # a safety stop for very deep (or very tangled) files; real trees end long before


def _outline(tree: Tree, start: str, neighbours, generations: int) -> list[dict]:
    """The people one step further from `start`, and theirs, nested under "children" for `generations` levels.

    Everyone is listed in full once, under whoever reaches them in the fewest steps (a breadth-first walk decides
    this, so the cap on levels never hides someone's own relatives because a longer path got to them first); any other
    appearance, as in a cousin marriage, is a stub. `neighbours(pid)` gives the next people in the order to show.
    """
    depth = {start: 0}
    owner: dict[str, str] = {}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        if depth[current] >= generations:
            continue
        for person in neighbours(current):
            if person not in depth:
                depth[person], owner[person] = depth[current] + 1, current
                queue.append(person)

    def build(current: str) -> list[dict]:
        if depth[current] >= generations:
            return []
        out = []
        for person in neighbours(current):
            if owner.get(person) != current:
                out.append(_repeat(tree, person))
                continue
            out.append({**_node(tree, person), "children": build(person)})
        return out

    return build(start)


def ancestor_outline(tree: Tree, relations: Relations, pid: str, generations: int = MAX_GENERATIONS) -> list[dict]:
    """The person's parents, their parents and so on, in the same shape as `descendant_outline` (nested under "children").

    Only people who are recorded appear, and a person who is their own ancestor (a data error) ends the branch.
    """
    def parents(current: str) -> list[str]:
        return [p for p in relations.parents.get(current, []) if p not in (pid, current) and p in tree.people]

    return _outline(tree, pid, parents, generations)


def descendant_outline(tree: Tree, relations: Relations, pid: str, generations: int = MAX_GENERATIONS) -> list[dict]:
    """The person's children, their children and so on, each level ordered by birth year (unknown last)."""
    def key(kid: str):
        person = tree.people[kid]
        year = date_year(person.birth.date) if person.birth else None
        return (year is None, year or 0, person.display_name.lower(), kid)

    def children(current: str) -> list[str]:
        kids = {kid for cid in relations.couples_of.get(current, []) for kid in relations.kids.get(cid, [])}
        return sorted(kids - {pid, current}, key=key)

    return _outline(tree, pid, children, generations)


def count_people(outline: list[dict]) -> int:
    """How many different people the outline lists (stubs for someone already listed are not counted again)."""
    return sum(0 if node.get("repeat") else 1 + count_people(node["children"]) for node in outline)
