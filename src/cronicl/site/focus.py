from __future__ import annotations

import dataclasses

from ..core.model import Tree
from ..core.relations import Relations


# A focus layout is written for every person, so its size is what keeps the whole build linear in the number of
# people: without a bound, a tree with pedigree collapse puts nearly everyone in every focused tree. The people left
# out are still counted in `hidden`, so the viewer shows +N on the edge and a double-click refocuses there.
FOCUS_GENERATIONS = 5  # how far a focused tree reaches up and down
MAX_FOCUS_PEOPLE = 150  # a further generation is left out when it would take the tree past this many people


def _spouses(relations: Relations, members: set[str]) -> set[str]:
    out: set[str] = set()
    for member in members:
        for cid in relations.couples_of.get(member, []):
            out.update(relations.couples[cid].partners)
    return out


def focus_people(
    tree: Tree, relations: Relations, pid: str, generations: int = FOCUS_GENERATIONS, limit: int = MAX_FOCUS_PEOPLE
) -> set[str]:
    """The person, everyone above them, everyone below them, and the spouses of the person and their descendants.

    Siblings, aunts, uncles, cousins and step-relations are deliberately left out. The tree reaches at most
    `generations` up and down, and stops in either direction before a generation that would take it past `limit`
    people; parents, children and partners are always kept.
    """
    keep = {pid} | _spouses(relations, {pid})
    ancestors: set[str] = set()
    descendants: set[str] = set()
    up, down = {pid}, {pid}
    for level in range(1, generations + 1):
        if up:
            parents = {p for current in up for p in relations.parents.get(current, [])} - ancestors - {pid}
            if level > 1 and len(keep | parents) > limit:
                parents = set()
            ancestors |= parents
            keep |= parents
            up = parents
        if down:
            kids = {
                child
                for current in down
                for cid in relations.couples_of.get(current, [])
                for child in relations.kids.get(cid, [])
            } - descendants - {pid}
            added = kids | _spouses(relations, kids)
            if level > 1 and len(keep | added) > limit:
                kids, added = set(), set()
            descendants |= kids
            keep |= added
            down = kids
    return keep


def hidden_counts(relations: Relations, keep: set[str]) -> dict[str, int]:
    """For each kept person, how many parents, partners, children and siblings a focused tree leaves out.

    Only counts above zero are returned.
    """
    counts: dict[str, int] = {}
    for pid in keep:
        kin = set(relations.parents.get(pid, []))
        for cid in relations.couples_of.get(pid, []):
            kin.update(relations.couples[cid].partners)
            kin.update(relations.kids.get(cid, []))
        for parent in relations.parents.get(pid, []):
            for cid in relations.couples_of.get(parent, []):
                kin.update(relations.kids.get(cid, []))
        kin.discard(pid)
        missing = len(kin - keep)
        if missing:
            counts[pid] = missing
    return counts


def focus_tree(tree: Tree, relations: Relations, pid: str) -> Tree:
    """A copy of the tree restricted to the focus set, with relationships rebuilt from the derived couples."""
    keep = focus_people(tree, relations, pid)
    people = {}
    for person_id in sorted(keep):
        person = tree.people[person_id]
        spouses = sorted(
            {
                other
                for cid in relations.couples_of.get(person_id, [])
                for other in relations.couples[cid].partners
                if other != person_id and other in keep
            }
        )
        people[person_id] = dataclasses.replace(
            person,
            parents=[p for p in relations.parents.get(person_id, []) if p in keep],
            spouse=spouses,
            children=[],
            partnerships=[dataclasses.replace(p) for p in person.partnerships if p.with_id in keep],
            path=None,
        )
    return Tree(people=people, site=dict(tree.site))
