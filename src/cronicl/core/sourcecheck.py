"""Checks for sources, citations and media: unknown and unused sources, files that are missing, unsafe or large, bad
links, and the version-4 shapes used in a version-3 folder.

Everything is read from the records as written (`Person.raw`), so a citation or media entry on any kind of fact is
seen, including a couple's events of a type cronicl does not otherwise read.
"""
from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit

from .issues import Issue
from .media import resolve, safe_relative
from .model import Person, Tree
from .sources import SOURCES_FILE, MediaRef, parse_cites, parse_media
from .yamltext import Mapping, Sequence

MAX_MEDIA_BYTES = 20_000_000


def _entries(events, owner: str, path: str) -> Iterator[tuple[Mapping, str, str]]:
    if isinstance(events, Sequence):
        for entry in events:
            if isinstance(entry, Mapping):
                yield entry, owner, path


def carriers(person: Person) -> Iterator[tuple[Mapping, str, str, bool]]:
    """Every mapping of a person's records that can hold `media` or `cite`, with how to name it, its file and whether
    it can cite (a person's own record and a couple's can attach media, but only a fact can cite a source)."""
    raw = person.raw
    if isinstance(raw, Mapping):
        yield raw, f"{person.id}: ", person.source, False
        for key in ("birth", "death"):
            if isinstance(raw.get(key), Mapping):
                yield raw[key], f"{person.id}: {key}: ", person.source, True
        for entry, owner, path in _entries(raw.get("events"), f"{person.id}: events: ", person.source):
            yield entry, owner, path, True
    for other, record, path, _line in person.couple_records:
        if isinstance(record, Mapping):
            owner = f"{person.id} + {other}: "
            yield record, owner, path, False
            for entry, entry_owner, entry_path in _entries(record.get("events"), f"{owner}events: ", path):
                yield entry, entry_owner, entry_path, True


def _version_4_uses(tree: Tree) -> list[Issue]:
    """One issue for each `media:` and each citation mapping, when site.yml does not say schema_version: 4."""
    out: list[Issue] = []
    for person in tree.people.values():
        for mapping, owner, path, can_cite in carriers(person):
            if "media" in mapping:
                out.append(Issue("E-NEEDS-SCHEMA-4", f"{owner}media needs schema_version: 4 in site.yml", path, mapping.lines.get("media")))
            cite = mapping.get("cite") if can_cite else None
            items, lines = (cite, cite.lines) if isinstance(cite, Sequence) else ([cite], [mapping.lines.get("cite")])
            out += [
                Issue("E-NEEDS-SCHEMA-4", f"{owner}a citation mapping needs schema_version: 4 in site.yml", path, line)
                for item, line in zip(items, lines)
                if isinstance(item, Mapping)
            ]
    return out


def link_problem(ref: MediaRef, owner: str, path: str) -> Issue | None:
    try:
        parts = urlsplit(ref.url)
        parts.port  # noqa: B018 - a bad port raises here
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname or "\\" in ref.url or any(c.isspace() for c in ref.url):
        return Issue("W-MEDIA-BAD-URL", f"{owner}{ref.url!r} is not an http or https address", path, ref.line)
    return None


def _file_problem(ref: MediaRef, owner: str, path: str, tree: Tree) -> Issue | None:
    if not safe_relative(ref.file):
        return Issue("W-MEDIA-UNSAFE", f"{owner}{ref.file!r} must be a path inside media/", path, ref.line)
    if tree.data_dir is None or ref.file in tree.pending_media:
        return None
    media_dir = tree.data_dir / "media"
    found = resolve(media_dir, ref.file)
    if found is None:
        candidate = media_dir / ref.file
        if candidate.exists() or candidate.is_symlink():
            try:
                inside = candidate.resolve().is_relative_to(media_dir.resolve())
            except (OSError, ValueError):
                inside = False
            if not inside:
                return Issue("W-MEDIA-UNSAFE", f"{owner}{ref.file!r} leaves media/", path, ref.line)
            return Issue("W-MEDIA-MISSING", f"{owner}{ref.file!r} is not a file", path, ref.line)
        return Issue("W-MEDIA-MISSING", f"{owner}{ref.file!r} is not in media/", path, ref.line)
    if found.stat().st_size > MAX_MEDIA_BYTES:
        return Issue("W-MEDIA-LARGE", f"{owner}{ref.file!r} is over 20 MB; a repository full of large scans gets slow", path, ref.line)
    return None


def _media_issue(ref: MediaRef, owner: str, path: str, tree: Tree) -> Issue | None:
    try:
        return link_problem(ref, owner, path) if ref.url else _file_problem(ref, owner, path, tree)
    except (OSError, ValueError, RuntimeError):  # a folder that cannot be read, a symlink loop: this entry only
        return Issue("W-MEDIA-MISSING", f"{owner}{ref.file!r} cannot be read", path, ref.line)


def _media_issues(refs: list[MediaRef], owner: str, path: str, tree: Tree) -> list[Issue]:
    found = (_media_issue(ref, owner, path, tree) for ref in refs)
    return [issue for issue in found if issue is not None]


def media_files(tree: Tree) -> set[str]:
    """Every file under `media/` that a person, couple, fact, citation or source names."""
    scratch: list[Issue] = []
    refs: list[MediaRef] = []
    for person in tree.people.values():
        for mapping, owner, path, can_cite in carriers(person):
            refs += parse_media(mapping.get("media"), scratch, owner, path, None)
            for citation in parse_cites(mapping.get("cite") if can_cite else None, tree.sources, scratch, owner, path, None):
                refs += citation.media
    for source in tree.sources.values():
        refs += source.files
    return {ref.file for ref in refs if ref.file}


def source_issues(tree: Tree) -> list[Issue]:
    out: list[Issue] = []
    scratch: list[Issue] = []  # the reader already reported what is wrong with the shape of these
    used: set[str] = set()
    for person in tree.people.values():
        for mapping, owner, path, can_cite in carriers(person):
            line = mapping.lines
            media = parse_media(mapping.get("media"), scratch, owner, path, line.get("media"))
            for citation in parse_cites(mapping.get("cite") if can_cite else None, tree.sources, scratch, owner, path, line.get("cite")):
                if citation.source is None:
                    continue
                used.add(citation.source)
                if citation.source not in tree.sources and not tree.sources_broken:
                    out.append(Issue("E-DANGLING-SOURCE", f"{owner}cite names {citation.source!r}, which is not a source in {SOURCES_FILE}", path, citation.line))
                media += citation.media
            out += _media_issues(media, owner, path, tree)
    for source in tree.sources.values():
        if source.id not in used and not tree.sources_broken:
            out.append(Issue("W-SOURCE-UNUSED", f"{source.id}: no fact cites this source", SOURCES_FILE, source.line))
        out += _media_issues(source.files + source.links, f"{source.id}: ", SOURCES_FILE, tree)
    if tree.schema_version < 4:
        out += _version_4_uses(tree)
    return out
