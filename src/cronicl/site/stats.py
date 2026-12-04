from __future__ import annotations

import hashlib

from ..core.model import Tree
from ..core.relations import Relations
from ..core.slug import folds_cleanly, slugify, unique_id


def surname_key(surname: str) -> str:
    """What people are grouped by: the folded slug ("Müller" and "MULLER" are one), or, when folding would drop
    letters (Cyrillic, CJK), the case-folded name itself."""
    text = " ".join(surname.split())
    slug = slugify(text)
    return slug if slug and folds_cleanly(text) else text.casefold()


def surname_anchors(tree: Tree) -> dict[str, str]:
    """A unique People-page anchor for every surname key in the tree; "none" is kept for people with no surname."""
    keys = {surname_key(p.surname) for p in tree.people.values() if p.surname and p.surname.strip()}
    taken = {"none"}
    anchors: dict[str, str] = {}
    for key in sorted(keys, key=lambda k: (slugify(k) != k, k)):  # names that are their own slug claim it first
        base = slugify(key) or "n-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]
        anchors[key] = unique_id(base, taken)
        taken.add(anchors[key])
    return anchors


def _generations(relations: Relations, pids: list[str]) -> int:
    """The longest chain of parent links, counted in people."""
    memo: dict[str, int] = {}

    def depth(pid: str, visiting: frozenset[str]) -> int:
        if pid in memo:
            return memo[pid]
        best = 0
        for parent in relations.parents.get(pid, []):
            if parent not in visiting:  # a parent cycle is reported by check; do not loop on it
                best = max(best, depth(parent, visiting | {pid}))
        memo[pid] = best + 1
        return memo[pid]

    return max((depth(pid, frozenset()) for pid in pids), default=0)


def site_stats(tree: Tree, relations: Relations, timeline: dict) -> dict:
    """The numbers on the home page: people, generations, the span of years and every surname."""
    shown: dict[str, str] = {}
    counts: dict[str, int] = {}
    for pid in sorted(tree.people):
        surname = (tree.people[pid].surname or "").strip()
        if not surname:
            continue
        key = surname_key(surname)
        shown.setdefault(key, surname)
        counts[key] = counts.get(key, 0) + 1
    anchors = surname_anchors(tree)
    ordered = sorted(counts, key=lambda key: (-counts[key], key))
    span = timeline.get("range", {})
    return {
        "people": len(tree.people),
        "generations": _generations(relations, sorted(tree.people)),
        "first_year": span.get("min"),
        "last_year": span.get("max"),
        "surnames": [{"surname": shown[key], "slug": anchors[key], "count": counts[key]} for key in ordered],
    }
