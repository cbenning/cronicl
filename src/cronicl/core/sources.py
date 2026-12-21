"""Sources, citations and media: `sources.yml` and the shapes that point at it from `family.yml`.

A source is a document, written once in `sources.yml` and cited by id. A citation says one fact comes from a source
(optionally with a page, a note and media of its own). A media entry is a file under `media/` or a web link.
Every reader here reports a bad shape and carries on, so one bad entry never hides the rest.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .issues import Issue
from .slug import is_valid_id
from .textvalues import is_extension, parse_bool, text_of
from .validate import hint
from .yamltext import Mapping, Sequence, load_text

SOURCE_KNOWN = {"title", "author", "publication", "repository", "note", "files", "links", "publish", "refs"}
CITATION_KNOWN = {"source", "page", "note", "media"}
MEDIA_KNOWN = {"file", "url", "title", "publish"}
SOURCES_FILE = "sources.yml"
URL_SCHEMES = ("http://", "https://")


@dataclass
class MediaRef:
    """One attached file (a path under `media/`) or web link."""

    file: str | None = None
    url: str | None = None
    title: str | None = None
    publish: bool | None = None  # None: follow the setting above it
    line: int | None = None


@dataclass
class Citation:
    """One citation. `text` is what a reader shows: the written text of a plain citation, or the title of the
    source (its id when there is no title) of a structured one, which also names that `source`."""

    source: str | None = None
    text: str = ""
    page: str | None = None
    note: str | None = None
    media: list[MediaRef] = field(default_factory=list)
    line: int | None = None


@dataclass
class Source:
    id: str
    title: str | None = None
    author: str | None = None
    publication: str | None = None
    repository: str | None = None
    note: str | None = None
    files: list[MediaRef] = field(default_factory=list)
    links: list[MediaRef] = field(default_factory=list)
    publish: bool | None = None
    gedcom_id: str | None = None
    extra: dict = field(default_factory=dict)
    line: int | None = None


def is_url(value: str) -> bool:
    return value.strip().casefold().startswith(URL_SCHEMES)


def _unknown_keys(mapping: Mapping, known: set, owner: str, path: str, issues: list[Issue]) -> None:
    for key in mapping:
        if key not in known and not is_extension(str(key)):
            issues.append(Issue("W-UNKNOWN-KEY", f"{owner}unknown key {key!r}{hint(str(key), known)}", path, mapping.lines.get(key)))


def _optional_bool(mapping: Mapping, owner: str, path: str, issues: list[Issue], code: str) -> bool | None:
    value = mapping.get("publish")
    if value is None or value == "":
        return None
    flag = parse_bool(value)
    if flag is None:
        issues.append(Issue(code, f"{owner}publish must be true or false", path, mapping.lines.get("publish")))
    return flag


def parse_media(
    value, issues: list[Issue], owner: str, path: str, line: int | None, shape_code: str = "E-RECORD-SHAPE", what: str = "media"
) -> list[MediaRef]:
    """The list under a `media:`, `files:` or `links:` key. An entry is text (a URL when it starts with http:// or
    https://, else a path under media/) or a mapping with exactly one of `file` or `url`."""
    if value is None or value == "":
        return []
    if not isinstance(value, Sequence):
        issues.append(Issue(shape_code, f"{owner}{what} must be a list of files and links", path, line))
        return []
    out: list[MediaRef] = []
    for entry, at in zip(value, value.lines):
        if isinstance(entry, str):
            text = entry.strip()
            if text:
                out.append(MediaRef(url=text, line=at) if is_url(text) else MediaRef(file=text, line=at))
        elif isinstance(entry, Mapping):
            _unknown_keys(entry, MEDIA_KNOWN, f"{owner}media: ", path, issues)
            file, url = text_of(entry.get("file")), text_of(entry.get("url"))
            if (file is None) == (url is None) or ("file" in entry and "url" in entry):
                issues.append(Issue(shape_code, f"{owner}a media entry needs exactly one of file or url", path, at))
                continue
            title = entry.get("title")
            if title not in (None, "") and not isinstance(title, str):
                issues.append(Issue(shape_code, f"{owner}a media title must be text", path, entry.lines.get("title", at)))
            out.append(
                MediaRef(file=file, url=url, title=text_of(title), line=at,
                         publish=_optional_bool(entry, owner, path, issues, shape_code))
            )
        else:
            issues.append(Issue(shape_code, f"{owner}a media entry must be text or a mapping with file or url", path, at))
    return out


def _citation(entry: Mapping, sources: dict[str, Source], issues: list[Issue], owner: str, path: str, line: int | None) -> Citation | None:
    _unknown_keys(entry, CITATION_KNOWN, f"{owner}cite: ", path, issues)
    source = text_of(entry.get("source"))
    if source is None:
        issues.append(Issue("E-RECORD-SHAPE", f"{owner}a citation mapping needs a source (the id of a source in sources.yml)", path, line))
        return None
    page, note = entry.get("page"), entry.get("note")
    for key, text in (("page", page), ("note", note)):
        if text not in (None, "") and not isinstance(text, str):
            issues.append(Issue("E-RECORD-SHAPE", f"{owner}cite {key} must be text", path, entry.lines.get(key, line)))
    found = sources.get(source)
    return Citation(
        source=source, text=(found.title if found is not None else None) or source, page=text_of(page), note=text_of(note), line=line,
        media=parse_media(entry.get("media"), issues, owner, path, entry.lines.get("media", line)),
    )


def parse_cites(value, sources: dict[str, Source], issues: list[Issue], owner: str, path: str, line: int | None) -> list[Citation]:
    """A `cite:` value: text, a citation mapping, or a list mixing both."""
    if value is None or value == "":
        return []
    items, lines = (list(value), value.lines) if isinstance(value, Sequence) else ([value], [line])
    out: list[Citation] = []
    for item, at in zip(items, lines):
        if isinstance(item, str):
            if item.strip():
                out.append(Citation(text=item.strip(), line=at))
        elif isinstance(item, Mapping):
            found = _citation(item, sources, issues, owner, path, at)
            if found is not None:
                out.append(found)
        else:
            issues.append(Issue("E-RECORD-SHAPE", f"{owner}a citation must be text or a mapping with a source", path, at))
    return out


def _source(key: str, value: Mapping, issues: list[Issue], line: int) -> Source | None:
    owner = f"{key}: "
    out = Source(id=key, line=line)
    for name in ("title", "author", "publication", "repository", "note"):
        field_value = value.get(name)
        if field_value is not None and field_value != "" and not isinstance(field_value, str):
            issues.append(Issue("E-SOURCE-SHAPE", f"{owner}{name} must be text", SOURCES_FILE, value.lines.get(name)))
        elif field_value == "":
            issues.append(Issue("W-BLANK", f"{owner}{name} is blank; give it a value or remove it", SOURCES_FILE, value.lines.get(name)))
        else:
            setattr(out, name, text_of(field_value))
    out.files = parse_media(value.get("files"), issues, owner, SOURCES_FILE, value.lines.get("files"), "E-SOURCE-SHAPE", "files")
    out.links = parse_media(value.get("links"), issues, owner, SOURCES_FILE, value.lines.get("links"), "E-SOURCE-SHAPE", "links")
    out.publish = _optional_bool(value, owner, SOURCES_FILE, issues, "E-SOURCE-SHAPE")
    refs = value.get("refs")
    if isinstance(refs, Mapping):
        out.gedcom_id = text_of(refs.get("gedcom"))
        _unknown_keys(refs, {"gedcom"}, f"{owner}refs: ", SOURCES_FILE, issues)
    elif refs not in (None, ""):
        issues.append(Issue("E-SOURCE-SHAPE", f"{owner}refs must be a mapping (gedcom)", SOURCES_FILE, value.lines.get("refs")))
    _unknown_keys(value, SOURCE_KNOWN, owner, SOURCES_FILE, issues)
    out.extra = {k: v for k, v in value.items() if k not in SOURCE_KNOWN}
    if "title" not in value:
        issues.append(Issue("W-SOURCE-NO-TITLE", f"{key}: source has no title", SOURCES_FILE, line))
    return out


def load_sources_text(raw: str | None, schema_version: int = 4) -> tuple[dict[str, Source], list[Issue]]:
    """`sources.yml` from its text (None when there is no file)."""
    if raw is None:
        return {}, []
    result = load_text(raw)
    if result.error:
        return {}, [Issue("E-BAD-SOURCES", f"cannot parse {SOURCES_FILE}: {result.error}", SOURCES_FILE, result.error_line)]
    if result.merge_keys:
        return {}, [Issue("E-BAD-SOURCES", "merge keys (<<) are not supported; write the values out", SOURCES_FILE, result.merge_keys[0])]
    if not isinstance(result.data, Mapping):
        return {}, [Issue("E-BAD-SOURCES", f"{SOURCES_FILE} must be a mapping of source ids", SOURCES_FILE, 1)]
    issues = [Issue("W-DUPLICATE-KEY", f"duplicate key {key!r}; the later value is used", SOURCES_FILE, line) for key, line in result.duplicates]
    sources: dict[str, Source] = {}
    for key, value in result.data.items():
        line = result.data.lines.get(key, 1)
        if not is_valid_id(key):
            issues.append(Issue("E-SOURCE-KEY", f"{key!r} is not a source id (lower-case letters, digits and hyphens, at most 64 characters)", SOURCES_FILE, line))
            continue
        if value == "":
            value = Mapping()
        if not isinstance(value, Mapping):
            issues.append(Issue("E-SOURCE-SHAPE", f"{key}: a source must be a mapping (title, files, links, ...)", SOURCES_FILE, line))
            continue
        found = _source(key, value, issues, line)
        if found is not None:
            sources[key] = found
    if sources and schema_version < 4:
        issues.append(Issue("E-NEEDS-SCHEMA-4", f"{SOURCES_FILE} needs schema_version: 4 in site.yml", SOURCES_FILE, 1))
    return sources, issues


def sources_broken(issues: list[Issue]) -> bool:
    """True when sources.yml, or an entry of it, was rejected: citations of an id may then name one that was not kept."""
    return any(issue.code in ("E-BAD-SOURCES", "E-SOURCE-KEY", "E-SOURCE-SHAPE") for issue in issues)


def load_sources(data_dir: Path, schema_version: int = 4) -> tuple[dict[str, Source], list[Issue]]:
    path = Path(data_dir) / SOURCES_FILE
    if not path.is_file():
        return {}, []
    try:
        raw = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        return {}, [Issue("E-BAD-SOURCES", f"cannot read {SOURCES_FILE}: {type(exc).__name__}", SOURCES_FILE)]
    return load_sources_text(raw, schema_version)
