"""Generation numbering for a family, and the check that one exists (shared by layout and `check`)."""
from __future__ import annotations

from collections import deque

from .model import Tree
from .relations import Relations, build_relations

class LayoutError(Exception):
    """The tree cannot be laid out (for example, it contains an ancestry cycle)."""


def _sibling_groups(unions, kids) -> dict[str, list[str]]:
    """For every person, all their children across couples: full and half siblings share a row."""
    by_parent: dict[str, set[str]] = {}
    for uid, members in unions.items():
        for pid in members:
            by_parent.setdefault(pid, set()).update(kids[uid])
    return {pid: sorted(children) for pid, children in sorted(by_parent.items()) if len(children) > 1}


def _settle(people, unions, kids, siblings) -> tuple[dict[str, int] | None, set[str]]:
    """The lowest rows that keep spouses and each sibling group on one row and every child below its parents.

    People who must share a row are merged into one group (union-find), and each couple's children must sit below
    the couple's group. Walking the groups in topological order gives each one the longest chain of parents above it,
    which is the row. A loop among the groups means no rows exist: (None, the couples whose partners sit on the loop).
    """
    root = {pid: pid for pid in people}

    def find(pid: str) -> str:
        while root[pid] != pid:
            root[pid] = root[root[pid]]
            pid = root[pid]
        return pid

    for group in [*unions.values(), *siblings.values()]:
        first = find(group[0])
        for pid in group[1:]:
            other = find(pid)
            if other != first:
                root[other] = first

    below: dict[str, set[str]] = {}
    for uid, members in unions.items():
        top = find(members[0])
        below.setdefault(top, set()).update(find(kid) for kid in kids[uid])
    groups = {find(pid) for pid in people}
    waiting = {g: 0 for g in groups}
    for children in below.values():
        for child in children:
            waiting[child] += 1
    row = {g: 0 for g in groups}
    ready = deque(g for g in groups if not waiting[g])
    while ready:
        group = ready.popleft()
        for child in below.get(group, ()):
            row[child] = max(row[child], row[group] + 1)
            waiting[child] -= 1
            if not waiting[child]:
                ready.append(child)
    stuck = {g for g in groups if waiting[g]}
    if not stuck:
        return {pid: row[find(pid)] for pid in people}, set()
    # what is left is the loops and everything below them; peel off the groups that lead to no loop
    leads = {g: sum(1 for c in below.get(g, ()) if c in stuck) for g in stuck}
    above: dict[str, list[str]] = {}
    for g in stuck:
        for child in below.get(g, ()):
            if child in stuck:
                above.setdefault(child, []).append(g)
    ends = deque(g for g in stuck if not leads[g])
    while ends:
        group = ends.popleft()
        stuck.discard(group)
        for parent in above.get(group, ()):
            leads[parent] -= 1
            if not leads[parent] and parent in stuck:
                ends.append(parent)
    return None, {uid for uid, members in unions.items() if find(members[0]) in stuck}


def assign_generations(people, unions, kids) -> dict[str, int]:
    """Row numbers: spouses share a row, children sit below their parents, and siblings share a row when they can.

    A marriage inside the family (an uncle and a niece) cannot also keep every sibling group on one row, so when the
    strict rules cannot all hold the sibling rule is given up and the people are drawn by their couples and parents
    alone. A person marrying their own ancestor or descendant still cannot be drawn and is reported.
    """
    gen, _ = _settle(people, unions, kids, _sibling_groups(unions, kids))
    if gen is not None:
        return gen
    relaxed, involved = _settle(people, unions, kids, {})
    if relaxed is not None:
        return relaxed
    raise LayoutError(
        "could not assign generations: spouses must share a row but their ancestry puts them in different "
        "generations (or the tree has an ancestry cycle); couples involved: " + ", ".join(sorted(involved))
    )


def couples_and_kids(tree: Tree, relations: Relations | None = None):
    relations = relations or build_relations(tree)
    unions = {cid: list(couple.partners) for cid, couple in sorted(relations.couples.items())}
    kids = {cid: list(relations.kids.get(cid, [])) for cid in unions}
    return relations, unions, kids


def generation_conflict(tree: Tree, relations: Relations | None = None) -> str | None:
    """Return a description of why generations cannot be assigned, or None if they can.

    Pass `relations` when they are already built for `tree`, to save building them again.
    """
    _, unions, kids = couples_and_kids(tree, relations)
    try:
        assign_generations(sorted(tree.people), unions, kids)
    except LayoutError as exc:
        return str(exc)
    return None
