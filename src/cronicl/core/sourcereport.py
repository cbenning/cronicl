"""Reading sources back: which facts cite each one, as `source list`, `source show` and `show` print it."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .media import resolve
from .model import Tree
from .sourcecheck import carriers
from .sources import SOURCES_FILE, parse_cites
from .textvalues import normal_type


@dataclass
class Use:
    """One citation of a source: the fact (`ada.birth`), where it is written and its page."""

    fact: str
    path: str
    line: int | None
    page: str | None

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path


def fact_label(owner: str, mapping) -> str:
    """`ada.birth`, `ada.residence`, `a + b.marriage`, from how the checks name a record's facts."""
    head, _, kind = owner.rstrip(": ").partition(": ")
    if kind == "events":
        kind = normal_type(mapping.get("type")) or "event"
    return f"{head}.{kind}" if kind else head


def uses(tree: Tree) -> dict[str, list[Use]]:
    """Every citation of a source in the family, by source id, in the order the records are read."""
    found: dict[str, list[Use]] = {}
    seen: set[tuple[str, int | None, str | None]] = set()
    for person in tree.people.values():
        for mapping, owner, path, can_cite in carriers(person):
            if not can_cite:
                continue
            for citation in parse_cites(mapping.get("cite"), tree.sources, [], owner, path, mapping.lines.get("cite")):
                if citation.source is None:
                    continue
                key = (path, citation.line, citation.source)
                if key in seen:
                    continue
                seen.add(key)
                found.setdefault(citation.source, []).append(Use(fact_label(owner, mapping), path, citation.line, citation.page))
    return found


def source_rows(tree: Tree, unused_only: bool = False) -> list[dict]:
    cited = uses(tree)
    rows = [
        {
            "id": source.id, "title": source.title, "citations": len(cited.get(source.id, [])),
            "files": len(source.files), "links": len(source.links),
        }
        for source in sorted(tree.sources.values(), key=lambda s: s.id)
    ]
    return [row for row in rows if not unused_only or row["citations"] == 0]


def describe_source(tree: Tree, source_id: str) -> str:
    source = tree.sources[source_id]
    out = [f"{source.id}   {source.title or '(no title)'}"]
    if source.line:
        out.append(f"  record: {SOURCES_FILE}:{source.line}")
    for label, value in (("author", source.author), ("publication", source.publication), ("repository", source.repository)):
        if value:
            out.append(f"  {label}: {value}")
    if source.note:
        out.append(f"  note: {source.note}")
    media_dir = Path(tree.data_dir or ".") / "media"
    for ref in source.files:
        found = resolve(media_dir, ref.file or "") is not None
        out.append(f"  file: {ref.file}" + ("" if found else "  (not found under media/)") + (f"  {ref.title}" if ref.title else ""))
    for ref in source.links:
        out.append(f"  link: {ref.url}" + (f"  {ref.title}" if ref.title else ""))
    cited = uses(tree).get(source_id, [])
    if not cited:
        out.append("  cited by: nothing")
    else:
        out.append(f"  cited by {len(cited)}:")
        for use in cited:
            out.append(f"    {use.fact}  {use.where}" + (f"  {use.page}" if use.page else ""))
    return "\n".join(out) + "\n"
