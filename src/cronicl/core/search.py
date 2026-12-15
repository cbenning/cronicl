from __future__ import annotations

import re
import unicodedata
import weakref
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher

from .dates import date_year, format_years
from .model import Person, Tree
from .living import is_living
from .relations import Relations, build_relations

_W_NAME, _W_ID, _W_YEAR, _W_PLACE = 3.0, 2.0, 2.0, 1.0


@dataclass
class Hit:
    id: str
    name: str
    years: str
    place: str
    parents: list[str]
    living: bool
    score: float

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "years": self.years,
            "place": self.place,
            "parents": self.parents,
            "living": self.living,
            "score": round(self.score, 3),
        }


def tokenize(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(c for c in folded if not unicodedata.combining(c))
    return [t for t in re.sub(r"[\W_]+", " ", stripped).split() if t]


def match_score(query: str, token: str) -> float:
    if query == token:
        return 1.0
    if len(query) >= 2 and token.startswith(query):
        return 0.8
    if len(query) >= 3 and query in token:
        return 0.6
    if len(query) >= 3 and not query.isdigit():
        ratio = SequenceMatcher(None, query, token).ratio()
        if ratio >= 0.75:
            return ratio * 0.5
    return 0.0


def _fields(person: Person) -> list[tuple[float, list[str]]]:
    years: list[str] = []
    places: list[str] = []
    for event in (person.birth, person.death):
        if event is None:
            continue
        year = date_year(event.date)
        if year is not None:
            years.append(str(year))
        elif event.date:
            years += tokenize(event.date)
        if event.place:
            places += tokenize(event.place)
    for entry in person.partnerships:
        for value in (entry.start, entry.end):
            year = date_year(value)
            if year is not None:
                years.append(str(year))
        if entry.place:
            places += tokenize(entry.place)
    values: list[str] = []
    for entry in person.events:
        for value in (entry.date, entry.start, entry.end):
            year = date_year(value)
            if year is not None:
                years.append(str(year))
        if entry.place:
            places += tokenize(entry.place)
        if entry.value:
            values += tokenize(entry.value)
    names = tokenize(" ".join(part for part in (person.given, person.surname, person.nickname, *person.also) if part))
    return [
        (_W_NAME, names),
        (_W_ID, tokenize(person.id)),
        (_W_YEAR, years),
        (_W_PLACE, places),
        (_W_PLACE, values),
    ]


@dataclass
class _Index:
    tree: weakref.ref
    people: tuple[tuple[str, Person], ...]
    relations: Relations
    fields: dict[str, list[tuple[float, list[str]]]]


_last_index: _Index | None = None  # the most recently searched tree; the TUI searches the same one on every keystroke


def _index(tree: Tree) -> _Index:
    """The relations and search tokens of a tree, reused while the tree holds the very same Person objects.

    Edits replace Person objects (or the whole tree), so comparing them by identity is enough to notice a change.
    """
    global _last_index
    people = tuple(tree.people.items())
    last = _last_index
    if (
        last is not None
        and last.tree() is tree
        and len(last.people) == len(people)
        and all(old[0] == new[0] and old[1] is new[1] for old, new in zip(last.people, people))
    ):
        return last
    _last_index = _Index(weakref.ref(tree), people, build_relations(tree), {pid: _fields(person) for pid, person in people})
    return _last_index


def search_people(tree: Tree, query: str, *, today: date, limit: int = 20, cutoff_years: int = 100) -> list[Hit]:
    """People matching every word of `query`, best first. `living` follows the site's `privacy.cutoff_years`."""
    words = tokenize(query)
    if not words:
        raise ValueError("empty search query")
    index = _index(tree)
    relations = index.relations
    hits: list[Hit] = []
    for pid, person in index.people:
        fields = index.fields[pid]
        total = 0.0
        for word in words:
            best = 0.0
            for weight, tokens in fields:
                for token in tokens:
                    best = max(best, weight * match_score(word, token))
            if best == 0.0:
                total = 0.0
                break
            total += best
        if total == 0.0:
            continue
        birth = person.birth
        death = person.death
        place = (birth.place if birth and birth.place else None) or (death.place if death and death.place else None)
        hits.append(
            Hit(
                id=person.id,
                name=person.display_name,
                years=format_years(birth.date if birth else None, death.date if death else None),
                place=place or "",
                parents=[tree.people[p].display_name for p in relations.parents.get(person.id, [])],
                living=is_living(person, today, cutoff_years),
                score=total,
            )
        )
    hits.sort(key=lambda h: (-h.score, h.name.lower(), h.id))
    return hits[:limit]
