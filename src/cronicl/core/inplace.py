"""Edit a family file without disturbing it: change only the characters that must change.

Positions come from YAML node marks, so comments, blank lines, order, quoting and line endings everywhere else stay
byte for byte as the owner wrote them. When a change cannot be made that way, `InplaceError` says what to edit by hand.
"""
from __future__ import annotations

import re

import yaml

from .yamltext import locate


class InplaceError(Exception):
    pass


def split_bom(text: str) -> tuple[str, str]:
    return ("﻿", text[1:]) if text.startswith("﻿") else ("", text)


def mapping_root(text: str):
    node = locate(text)
    if node is None or not isinstance(node, yaml.MappingNode):
        raise InplaceError("the file cannot be read as a mapping of records, so it cannot be edited automatically")
    return node


def id_span(node) -> tuple[int, int]:
    """The span of a scalar's text, inside its quotes when it has them. A block scalar (`|`, `>`) is refused: its span
    runs on over the line break, so replacing it would join the next line onto this one."""
    if node.style in ("|", ">"):
        raise InplaceError(f"line {node.start_mark.line + 1}: the value is written as a block (| or >); edit it by hand")
    start, end = node.start_mark.index, node.end_mark.index
    return (start + 1, end - 1) if node.style in ('"', "'") else (start, end)


def rename(text: str, old: str, new: str) -> tuple[str, int]:
    """Replace the person id `old` by `new` where it is an id: record keys, halves of couple keys, `parents` items."""
    bom, body = split_bom(text)
    root = mapping_root(body)
    spans: set[tuple[int, int]] = set()  # a set: a `parents` list shared through an alias is visited twice
    token = re.compile(rf"(?<![a-z0-9-]){re.escape(old)}(?![a-z0-9-])")
    for key_node, value_node in root.value:
        key = key_node.value
        start, end = id_span(key_node)
        if key == old:
            spans.add((start, end))
        elif "+" in key:
            for match in token.finditer(body[start:end]):
                spans.add((start + match.start(), start + match.end()))
        if isinstance(value_node, yaml.MappingNode):
            for inner_key, inner_value in value_node.value:
                if inner_key.value in ("parents", "adoptive-parents") and isinstance(inner_value, yaml.SequenceNode):
                    for item in inner_value.value:
                        if isinstance(item, yaml.ScalarNode) and item.value == old:
                            spans.add(id_span(item))
    out = body
    for start, end in sorted(spans, reverse=True):
        out = out[:start] + new + out[end:]
    return bom + out, len(spans)


def _record(body: str, pid: str):
    """The record's (key node, value node). When the id is written twice the last one is used, as the reader does."""
    root = mapping_root(body)
    found = None
    for key_node, value_node in root.value:
        if key_node.value == pid:
            found = key_node, value_node
    if found is None:
        raise InplaceError(f"no person record {pid!r} in this file")
    if uses_alias(body, found[1]):
        raise InplaceError(f"{pid}: the record uses a YAML anchor or alias (& or *); edit it by hand")
    return found


def has_anchor(body: str, node) -> bool:
    """True when the node's text starts with an anchor (`&a`), alone or after a tag (`!!map &a`)."""
    start = node.start_mark.index
    for word in body[start:min(node.end_mark.index, start + 1024)].split(None, 2)[:2]:
        if word.startswith("&"):
            return True
        if not word.startswith("!"):
            return False
    return False


def uses_alias(body: str, node, seen: set | None = None, parent=None) -> bool:
    """True when the node or anything in it has an anchor or is an alias: an edit there would change another record."""
    seen = set() if seen is None else seen
    if id(node) in seen or has_anchor(body, node):
        return True
    seen.add(id(node))
    if parent is not None and not (parent.start_mark.index <= node.start_mark.index and node.end_mark.index <= parent.end_mark.index):
        return True  # an alias: the node's text is somewhere else
    if isinstance(node, yaml.MappingNode):
        return any(uses_alias(body, k, seen, node) or uses_alias(body, v, seen, node) for k, v in node.value)
    if isinstance(node, yaml.SequenceNode):
        return any(uses_alias(body, v, seen, node) for v in node.value)
    return False


def content_end(body: str, node) -> int:
    """The index just past the node's own last character, before any comment or blank line that follows it."""
    if isinstance(node, yaml.ScalarNode):
        start, end = node.start_mark.index, node.end_mark.index
        return start + len(body[start:end].rstrip(" \t\r\n")) if node.style in ("|", ">") else end
    if node.flow_style or not node.value:
        return node.end_mark.index
    if isinstance(node, yaml.MappingNode):
        key, value = node.value[-1]
        return max(content_end(body, key), content_end(body, value))
    return content_end(body, node.value[-1])


def last_line_end(body: str, end_index: int, floor: int = 0) -> int:
    """The index just past the line holding the last real character before `end_index`.

    Comment lines just before `end_index` belong to what follows and are stepped back over, but never a line that
    starts before `floor` (pass `content_end` of the node): a line inside a block scalar may start with `#` too.
    """
    i = end_index
    while True:
        while i > 0 and body[i - 1] in " \t\r\n":
            i -= 1
        start = body.rfind("\n", 0, i) + 1
        if body[start:i].lstrip().startswith("#") and start > 0 and start >= floor:  # a comment that belongs to what follows
            i = start
            continue
        break
    nl = body.find("\n", i)
    return len(body) if nl == -1 else nl + 1


def node_line_end(body: str, node) -> int:
    """The index just past the node's last line (see `last_line_end`)."""
    return last_line_end(body, node.end_mark.index, content_end(body, node))


def newline_of(body: str) -> str:
    return "\r\n" if "\r\n" in body else "\n"


def _insert_line(body: str, at: int, indent: int, line: str) -> str:
    newline = newline_of(body)
    prefix = ""
    if at > 0 and body[at - 1] != "\n":
        prefix = newline  # the record's last line had no final newline
    return body[:at] + prefix + " " * indent + line + newline + body[at:]


def _children(value_node):
    if isinstance(value_node, yaml.MappingNode) and not value_node.flow_style and value_node.value:
        return {k.value: v for k, v in value_node.value}, value_node.value[0][0].start_mark.column
    return None, None


def _blank(value_node) -> bool:
    return isinstance(value_node, yaml.ScalarNode) and value_node.value == ""


def _fill_blank(body: str, node, word: str) -> str:
    """Give a blank scalar (`key:`, `key: ""`, `key: ''`, `key: !!null`, `key: |`) the value `word`, replacing all of it."""
    start, end = node.start_mark.index, node.end_mark.index
    end = start + len(body[start:end].rstrip("\r\n"))  # an empty block scalar's span runs on to the line end
    if end > start:
        return body[:start] + word + body[end:]
    return body[:start] + (" " if body[start - 1:start] == ":" else "") + word + body[start:]


def set_death_unknown(text: str, pid: str) -> str:
    """Add `death: unknown` to the person's record (after `birth` when there is one); unchanged when they have a death."""
    bom, body = split_bom(text)
    key_node, value_node = _record(body, pid)
    if _blank(value_node):
        at = last_line_end(body, key_node.end_mark.index)
        return bom + _insert_line(body, at, 2, "death: unknown")
    children, indent = _children(value_node)
    if children is None:
        raise InplaceError(f"{pid}: the record is written as {{...}} on one line; add `death: unknown` by hand")
    existing = children.get("death")
    if existing is not None:
        if isinstance(existing, yaml.ScalarNode) and not existing.value:  # blank, in any of its spellings
            return bom + _fill_blank(body, existing, "unknown")
        if isinstance(existing, yaml.MappingNode) and not existing.value:
            raise InplaceError(f"{pid}: death is an empty {{}}; write `death: unknown` by hand")
        return text
    anchor = children.get("birth") or children.get("sex") or children.get("name")
    if anchor is not None:
        at = node_line_end(body, anchor)
    else:
        first_key = value_node.value[0][0]
        at = body.rfind("\n", 0, first_key.start_mark.index) + 1
    return bom + _insert_line(body, at, indent, "death: unknown")


def set_living(text: str, pid: str) -> str:
    """Make the person's `living:` line `true`, adding it at the end of the record when it is missing."""
    bom, body = split_bom(text)
    key_node, value_node = _record(body, pid)
    if _blank(value_node):
        at = last_line_end(body, key_node.end_mark.index)
        return bom + _insert_line(body, at, 2, "living: true")
    children, indent = _children(value_node)
    if children is None:
        raise InplaceError(f"{pid}: the record is written as {{...}} on one line; add `living: true` by hand")
    existing = children.get("living")
    if existing is not None:
        if not isinstance(existing, yaml.ScalarNode):
            raise InplaceError(f"{pid}: `living` is not a single value; edit it by hand")
        if not existing.value:  # blank, in any of its spellings
            return bom + _fill_blank(body, existing, "true")
        start, end = id_span(existing)
        return text if existing.value == "true" else bom + body[:start] + "true" + body[end:]
    at = node_line_end(body, value_node)
    return bom + _insert_line(body, at, indent, "living: true")
