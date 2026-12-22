"""`cronicl show ID`: one person the way the site sees them, with where each record lives."""
from __future__ import annotations

from .dates import format_date, format_years
from .model import Tree
from .relations import Relations


def _name(tree: Tree, pid: str) -> str:
    person = tree.people[pid]
    return f"{person.display_name} ({pid})"


def _evidence(tree: Tree, citations, media, indent: str) -> list[str]:
    """One line per citation (the source's title, the page, the source's files) and per attached file or link."""
    lines = []
    for citation in citations:
        source = tree.sources.get(citation.source) if citation.source else None
        text = citation.text or (source.title if source and source.title else citation.source) or ""
        page = f", {citation.page}" if citation.page else ""
        files = [ref.file or ref.url for ref in (source.files + source.links if source else [])]
        lines.append(f"{indent}cite: {text}{page}" + (f"  [{', '.join(files)}]" if files else ""))
    for ref in media:
        lines.append(f"{indent}media: {ref.file or ref.url}" + (f"  {ref.title}" if ref.title else ""))
    return lines


def _couple_evidence(tree: Tree, pid: str, partner: str | None) -> list[str]:
    """What the partnership entries of both partners (and the couple record's `media:`) cite and attach."""
    lines: list[str] = []
    for owner, other in ((pid, partner), (partner, pid)):
        if not owner or not other:
            continue
        lines += _evidence(tree, [], tree.people[owner].couple_media.get(other, []), "    ")
        for entry in tree.people[owner].partnerships:
            if entry.with_id == other:
                lines += _evidence(tree, entry.citations + entry.end_citations, entry.media + entry.end_media, "    ")
    return lines


def describe(tree: Tree, relations: Relations, pid: str) -> str:
    person = tree.people[pid]
    years = format_years(person.birth.date if person.birth else None, person.death.date if person.death else None)
    out = [f"{_name(tree, pid)}   {years}".rstrip()]
    if person.source:
        out.append(f"  record: {person.source}:{person.line}")
    if person.nickname or person.also:
        out.append("  also known as: " + ", ".join([n for n in [person.nickname, *person.also] if n]))
    for label, event in (("born", person.birth), ("died", person.death)):
        if event is not None:
            bits = [format_date(event.date)] if event.date else []
            if event.place:
                bits.append(f"in {event.place}")
            if bits:
                out.append(f"  {label}: " + " ".join(bits))
            out += _evidence(tree, event.citations, event.media, "    ")
    out += _evidence(tree, [], person.media, "  ")
    parents = relations.parents.get(pid, [])
    adoptive = relations.adoptive_parents.get(pid, [])
    if parents:
        out.append(("  adoptive parents: " if adoptive else "  parents: ") + ", ".join(_name(tree, p) for p in parents))
    birth = relations.birth_parents.get(pid, [])
    if adoptive and birth:
        out.append("  birth parents: " + ", ".join(_name(tree, p) for p in birth))
    for cid in relations.couples_of.get(pid, []):
        couple = relations.couples[cid]
        kids = relations.kids.get(cid, [])
        if len(couple.partners) < 2:  # a single-parent group: children with no other parent, and no partner to name
            if kids:
                out.append("  children with no other parent recorded: " + ", ".join(_name(tree, k) for k in kids))
            continue
        partner = next((p for p in couple.partners if p != pid), None)
        who = _name(tree, partner) if partner else "?"
        facts = []
        for entry in couple.partnerships:
            word = {"marriage": "married", "civil-union": "civil union", "engagement": "engaged", "partnership": "partners"}.get(entry.type or "", "together")
            facts.append(word + (f" {entry.start}" if entry.start else "") + (f" in {entry.place}" if entry.place else ""))
            if entry.end:
                facts.append((entry.end_reason or "ended") + (f" {entry.end}" if entry.end != "unknown" else ""))
        record = ""
        for other, _, source, line in getattr(tree.people[couple.partners[0]], "couple_records", []):
            if other == couple.partners[1]:
                record = f"   [couple record: {source}:{line}]"
        out.append(f"  partner: {who}" + (f" — {'; '.join(facts)}" if facts else "") + record)
        out += _couple_evidence(tree, pid, partner)
        if kids:
            out.append("    children: " + ", ".join(_name(tree, k) for k in kids))
    siblings = sorted({c for p in parents for cid in relations.couples_of.get(p, []) for c in relations.kids.get(cid, []) if c != pid})
    if siblings:
        out.append("  siblings: " + ", ".join(_name(tree, s) for s in siblings))
    for event in person.events:
        when = format_date(event.date) if event.date else format_date(f"FROM {event.start} TO {event.end}" if event.start and event.end else (f"FROM {event.start}" if event.start else (f"TO {event.end}" if event.end else "")))
        bits = [event.type.replace("-", " ") or "event"] + ([event.value] if event.value else []) + ([when] if when else []) + ([f"in {event.place}"] if event.place else [])
        out.append("  event: " + " ".join(bits))
        out += _evidence(tree, event.citations, event.media, "    ")
    if person.gedcom_id or person.gallery_id:
        out.append("  refs: " + ", ".join(f"{k} {v}" for k, v in (("gedcom", person.gedcom_id), ("gallery", person.gallery_id)) if v))
    return "\n".join(out) + "\n"
