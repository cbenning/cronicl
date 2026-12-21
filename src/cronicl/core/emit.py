"""Writing family.yml text: one canonical, tidy layout for people and couples.

Everything here returns text. Values are quoted only when YAML needs it, so what is written reads back as exactly the
same text through `yamltext.load_text`.
"""
from __future__ import annotations

import re

from .dates import parse_span, plain_form, to_modern  # noqa: F401  (to_modern is re-exported)

_PLAIN_SAFE = re.compile(r"^[^\s\-?:,\[\]{}#&*!|>'\"%@`][^\n]*$")
# What YAML cannot hold as typed: characters outside its printable set (C0 and C1 controls, DEL, U+FFFE, U+FFFF,
# lone surrogates), the line breaks it reads as a new line even inside quotes (NEL, U+2028, U+2029), and the BOM.
# Tab and newline are left to each caller, which knows whether they are allowed where it writes.
_UNPRINTABLE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufeff\ufffe\uffff]")
_NEEDS_QUOTES = re.compile(r"(: |:$| #|[,\[\]{}]|[\t\n]|^\s|\s$)")
_NEEDS_QUOTES_BLOCK = re.compile(r"(: |:$| #|[\t\n]|^\s|\s$)")
_LONG = 100


def needs_escape(char: str) -> bool:
    """True for a character that must be written as an escape (`\\x85`, `\\ufffe`) in a double-quoted scalar.

    These are the characters outside YAML's printable set, the ones YAML reads as a line break (NEL, U+2028, U+2029)
    and the byte order mark. Tab and newline are not included: where they may stand as typed depends on the caller.
    """
    return bool(_UNPRINTABLE.match(char))


def has_unprintable(text: str) -> bool:
    """True when `text` holds a character `needs_escape` is true for: it cannot be written plain or as a block."""
    return bool(_UNPRINTABLE.search(text))


def quote(text: str, *, flow: bool = True) -> str:
    """A scalar safe to write in a flow mapping or list (flow=True) or after `key: ` in a block (flow=False)."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if text == "":
        return '""'
    needs = bool((_NEEDS_QUOTES if flow else _NEEDS_QUOTES_BLOCK).search(text)) or has_unprintable(text)
    if not needs and re.match(r"^[\-?:]($|\s)", text):
        needs = True
    if not needs and not _PLAIN_SAFE.match(text) and not re.match(r"^-\S", text):
        needs = True
    if not needs:
        return text
    out = ['"']
    for char in text:
        code = ord(char)
        if char == "\\":
            out.append("\\\\")
        elif char == '"':
            out.append('\\"')
        elif char == "\n":
            out.append("\\n")
        elif char == "\t":
            out.append("\\t")
        elif needs_escape(char):
            out.append(f"\\u{code:04x}" if code > 0xFF else f"\\x{code:02x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _flow(pairs: list[tuple[str, str]]) -> str:
    return "{" + ", ".join(f"{key}: {value}" for key, value in pairs) + "}"


def _media_item(ref) -> str:
    """A media entry (a MediaRef): bare text, or a mapping when it has a title."""
    value = ref.file or ref.url
    return _flow([("file" if ref.file else "url", quote(value)), ("title", quote(ref.title))]) if ref.title else quote(value)


def _media_list(refs) -> str:
    return "[" + ", ".join(_media_item(ref) for ref in refs) + "]"


def _cite_item(item) -> str:
    """A citation: plain text, or a mapping (source, page, note, media) of a structured one."""
    if isinstance(item, str):
        return quote(item)
    pairs = [(key, quote(item[key])) for key in ("source", "page", "note") if item.get(key)]
    if item.get("media"):
        pairs.append(("media", _media_list(item["media"])))
    return _flow(pairs)


def _cite_value(cite) -> str | None:
    cites = [cite] if isinstance(cite, (str, dict)) else list(cite or [])
    if not cites:
        return None
    return _cite_item(cites[0]) if len(cites) == 1 else "[" + ", ".join(_cite_item(c) for c in cites) + "]"


def _fact(date=None, place=None, note=None, cite=None, extra=None, media=None) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if date:
        pairs.append(("date", quote(date)))
    if place:
        pairs.append(("place", quote(place)))
    if note:
        pairs.append(("note", quote(note)))
    if cite := _cite_value(cite):
        pairs.append(("cite", cite))
    if media:
        pairs.append(("media", _media_list(media)))
    for key, value in (extra or {}).items():
        pairs.append((key, _any(value)))
    return pairs


def _any(value) -> str:
    """A value of any shape the model may carry in its extras, as flow YAML."""
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{quote(str(k))}: {_any(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_any(v) for v in value) + "]"
    return quote(str(value))


def _line(indent: str, key: str, pairs: list[tuple[str, str]], only_date: bool = False) -> list[str]:
    """`key: {a: 1, b: 2}` on one line, or as a block when it would be long; a lone date is written bare."""
    if only_date and len(pairs) == 1 and pairs[0][0] == "date":
        return [f"{indent}{key}: {pairs[0][1]}"]
    one = f"{indent}{key}: {_flow(pairs)}"
    if len(one) <= _LONG:
        return [one]
    return [f"{indent}{key}:"] + [f"{indent}  {k}: {v}" for k, v in pairs]


def _bio(text: str, indent: str = "  ", key: str = "bio") -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text:
        return []
    if has_unprintable(text) or any(line.endswith((" ", "\t")) for line in text.split("\n")):
        return [f"{indent}{key}: {quote(text)}"]
    head = "|" + ("2" if text[0] in " \t" else "")
    return [f"{indent}{key}: {head}"] + [f"{indent}  {line}" if line else "" for line in text.split("\n")]


def _plain_end(text):
    """A span's ends cannot carry a qualifier (`FROM 1900 TO ABT 1910` is not a date): keep the plain date."""
    if not text:
        return text
    text = text.strip()
    if text.startswith("~"):
        return text[1:].strip()
    return re.sub(r"^(?:ABT|CAL|EST|BEF|AFT)\s+", "", text, flags=re.I)


def event_pairs(entry: dict) -> list[tuple[str, str]]:
    """An events entry (type, date | start/end, place, value, note, cite, extras) as ordered key/value text."""
    pairs = [("type", quote(entry.get("type") or ""))]
    date = entry.get("date")
    if not date and (entry.get("start") or entry.get("end")):
        start, end = _plain_end(entry.get("start")), _plain_end(entry.get("end"))
        date = f"FROM {start} TO {end}" if start and end else (f"FROM {start}" if start else f"TO {end}")
    if date:
        pairs.append(("date", quote(date)))
    for key in ("place", "value", "note"):
        if entry.get(key):
            pairs.append((key, quote(entry[key])))
    if cite := _cite_value(entry.get("cite")):
        pairs.append(("cite", cite))
    if entry.get("media"):
        pairs.append(("media", _media_list(entry["media"])))
    for key, value in (entry.get("extra") or {}).items():
        pairs.append((key, _any(value)))
    return pairs


def _events(entries: list[dict], indent: str = "  ") -> list[str]:
    if not entries:
        return []
    out = [f"{indent}events:"]
    for entry in entries:
        pairs = event_pairs(entry)
        one = f"{indent}  - {_flow(pairs)}"
        if len(one) <= _LONG + 20:
            out.append(one)
        else:
            out.append(f"{indent}  - {pairs[0][0]}: {pairs[0][1]}")
            out += [f"{indent}    {k}: {v}" for k, v in pairs[1:]]
    return out


def person(pid: str, spec: dict) -> str:
    """One person record. `spec` keys: name{given,surname,prefix,suffix,nickname,also,extra}, sex (a word), birth/death
    (a date string or {date, place, note, cite, extra}), parents, adoptive_parents, events, portrait, living (True), refs{gedcom,gallery},
    x{key: value} extras, bio."""
    lines = [f"{pid}:"]
    name = spec.get("name") or {}
    pairs = [(k, quote(name[k])) for k in ("given", "surname", "prefix", "suffix", "nickname") if name.get(k)]
    if name.get("also"):
        pairs.append(("also", "[" + ", ".join(quote(n) for n in name["also"]) + "]"))
    for key, value in (name.get("extra") or {}).items():
        pairs.append((key, _any(value)))
    if pairs:
        lines += _line("  ", "name", pairs)
    if spec.get("sex") and spec["sex"] != "unknown":
        lines.append(f"  sex: {quote(spec['sex'], flow=False)}")
    for key in ("birth", "death"):
        value = spec.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            lines.append(f"  {key}: {quote(value, flow=False)}")
        else:
            lines += _line("  ", key, _fact(**value), only_date=True)
    if spec.get("parents"):
        lines.append("  parents: [" + ", ".join(quote(p) for p in spec["parents"]) + "]")
    if spec.get("adoptive_parents"):
        lines.append("  adoptive-parents: [" + ", ".join(quote(p) for p in spec["adoptive_parents"]) + "]")
    lines += _events(spec.get("events") or [])
    if spec.get("portrait"):
        lines.append(f"  portrait: {quote(spec['portrait'], flow=False)}")
    if spec.get("media"):
        lines.append(f"  media: {_media_list(spec['media'])}")
    if spec.get("living"):
        lines.append("  living: true")
    refs = [(k, quote(spec["refs"][k])) for k in ("gedcom", "gallery") if (spec.get("refs") or {}).get(k)]
    if refs:
        lines.append(f"  refs: {_flow(refs)}")
    for key, value in (spec.get("x") or {}).items():
        lines.append(f"  {key}: {_any(value)}")
    lines += _bio(spec.get("bio") or "")
    return "\n".join(lines) + "\n"


def couple(a: str, b: str, spec: dict | None = None) -> str:
    """One couple record (`a + b`, ids sorted). `spec` keys: events (list of entries), media, note, x."""
    a, b = sorted((a, b))
    spec = spec or {}
    entries, note, extras, media = spec.get("events") or [], spec.get("note"), spec.get("x") or {}, spec.get("media")
    if not (entries or note or extras or media):
        return f"{a} + {b}: {{}}\n"
    lines = [f"{a} + {b}:"] + _events(entries)
    if media:
        lines.append(f"  media: {_media_list(media)}")
    if note:
        lines.append(f"  note: {quote(note, flow=False)}")
    for key, value in extras.items():
        lines.append(f"  {key}: {_any(value)}")
    return "\n".join(lines) + "\n"


def sources(items) -> str:
    """The whole `sources.yml`: one record for each source (model `Source`), in the order given."""
    blocks = []
    for source in items:
        lines = [f"{source.id}:"]
        for key in ("title", "author", "publication", "repository"):
            if getattr(source, key):
                lines.append(f"  {key}: {quote(getattr(source, key), flow=False)}")
        if source.note:
            lines.append(f"  note: {quote(source.note, flow=False)}")
        for key, refs in (("files", source.files), ("links", source.links)):
            if refs:
                lines.append(f"  {key}: {_media_list(refs)}")
        if source.gedcom_id:
            lines.append(f"  refs: {_flow([('gedcom', quote(source.gedcom_id))])}")
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)


def family(people: list[tuple[str, dict]], couples: list[tuple[str, str, dict]], header: str = "") -> str:
    """The whole file: people by id, each couple directly after its second partner (the later id), blank lines between."""
    by_second: dict[str, list] = {}
    loose: list = []
    known = {pid for pid, _ in people}
    for a, b, spec in sorted(couples, key=lambda c: tuple(sorted(c[:2]))):
        first, second = sorted((a, b))
        (by_second.setdefault(second, []) if second in known and first in known else loose).append((first, second, spec))
    blocks: list[str] = []
    for pid, spec in sorted(people):
        blocks.append(person(pid, spec))
        blocks += [couple(first, second, cspec) for first, second, cspec in by_second.get(pid, [])]
    blocks += [couple(first, second, cspec) for first, second, cspec in loose]
    body = "\n".join(blocks)
    return (header.rstrip("\n") + "\n\n" if header else "") + body


def cite_spec(citations, texts) -> list:
    """The `cite` of an emit spec: a mapping for each structured citation, the text for a plain one."""
    if not citations:
        return list(texts or [])
    return [
        c.text if c.source is None else {"source": c.source, "page": c.page, "note": c.note, "media": c.media} for c in citations
    ]


def spec_from_person(p) -> dict:
    """The emit spec of a model `Person` (as the GEDCOM importer produces it)."""

    def vital(event, empty_means_unknown=False):
        if event is None:
            return None
        extra = dict(event.extra)
        note, texts = extra.pop("note", None), extra.pop("cite", None)
        cite = cite_spec(event.citations, texts)
        date = to_modern(event.date)
        only_date = date and not (event.place or note or cite or extra or event.media)
        if only_date:
            return date
        if not (date or event.place or note or cite or extra or event.media):
            return "unknown" if empty_means_unknown else None  # `DEAT Y`: died, nothing else known
        return {"date": date, "place": event.place, "note": note, "cite": cite, "extra": extra, "media": event.media}

    events = []
    for e in p.events:
        events.append(
            {"type": e.type, "date": to_modern(e.date), "start": to_modern(e.start), "end": to_modern(e.end), "place": e.place, "value": e.value,
             "note": e.note, "cite": cite_spec(e.citations, e.cite), "extra": e.extra, "media": e.media}
        )
    return {
        "name": {"given": p.given, "surname": p.surname, "prefix": p.prefix, "suffix": p.suffix, "nickname": p.nickname,
                 "also": list(p.also), "extra": dict(p.name_extra)},
        "sex": {"M": "male", "F": "female"}.get(p.sex, "unknown"),
        "birth": vital(p.birth),
        "death": vital(p.death, empty_means_unknown=True),
        "parents": list(p.parents),
        "adoptive_parents": list(p.adoptive_parents),
        "events": events,
        "portrait": p.portrait,
        "media": p.media,
        "living": p.living is True,
        "refs": {"gedcom": p.gedcom_id, "gallery": p.gallery_id},
        "x": dict(p.extra),
        "bio": p.body,
    }


def partnership_events(partnerships) -> list[dict]:
    """Couple `events` for a list of model Partnerships, in date order: a begin event, then its end event."""

    def key(p):
        return (p.start is None, plain_form(to_modern(p.start)) or "")

    events: list[dict] = []
    for p in sorted(partnerships, key=key):
        kind = p.type if p.type and p.type != "unknown" else "partnership"
        events.append(
            {"type": kind, "date": to_modern(p.start), "place": p.place, "note": p.note, "cite": cite_spec(p.citations, p.cite), "media": p.media}
        )
        if p.end is not None:
            events.append({"type": p.end_reason or "end", "date": to_modern(p.end), "cite": cite_spec(p.end_citations, []), "media": p.end_media})
    return events


__all__ = ["quote", "needs_escape", "has_unprintable", "person", "couple", "family", "sources", "cite_spec", "spec_from_person", "event_pairs", "partnership_events", "parse_span"]
