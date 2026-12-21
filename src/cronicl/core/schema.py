from __future__ import annotations

_ID = {"type": "string", "pattern": "^[a-z0-9]+(-[a-z0-9]+)*$", "maxLength": 64}


# ---- the schema of family.yml (draft 2020-12). Values are text however they are typed, so every scalar is allowed.
_TEXT = {"type": ["string", "number", "boolean", "null"]}
_X = {"^[xX][-_]": {}}  # the owner's own keys, allowed everywhere


def _object(properties: dict, required: list | None = None) -> dict:
    out = {"type": "object", "properties": properties, "patternProperties": _X, "additionalProperties": False}
    if required:
        out["required"] = required
    return out


_MEDIA_ENTRY = {
    "oneOf": [
        _TEXT,
        {**_object({"file": _TEXT, "url": _TEXT, "title": _TEXT, "publish": _TEXT}), "oneOf": [{"required": ["file"]}, {"required": ["url"]}]},
    ],
    "description": "a path under media/, a web address, or a mapping with exactly one of file or url (and title, publish)",
}
_EMPTY = {"type": "string", "maxLength": 0}  # a key left blank reads as absent
_MEDIA = {"oneOf": [{"type": "null"}, _EMPTY, {"type": "array", "items": _MEDIA_ENTRY}]}
_CITATION = _object({"source": {**_TEXT, "minLength": 1}, "page": _TEXT, "note": _TEXT, "media": _MEDIA}, required=["source"])
_CITE = {
    "oneOf": [_TEXT, _CITATION, {"type": "array", "items": {"oneOf": [_TEXT, _CITATION]}}],
    "description": "text, a citation of a source in sources.yml, or a list of both",
}
_FACT = {
    "oneOf": [
        _TEXT,
        _object({"date": _TEXT, "place": _TEXT, "note": _TEXT, "cite": _CITE, "media": _MEDIA}),
    ],
    "description": "a date, or a mapping with date, place, note, cite and media",
}
_EVENT = _object(
    {
        "type": {"type": "string", "description": "a slug such as occupation, residence, burial; couples: marriage, divorce, ..."},
        "date": {**_TEXT, "description": "YYYY[-MM[-DD]], ABT/BEF/AFT/BET .. AND .., FROM .. TO .., or unknown"},
        "place": _TEXT,
        "value": _TEXT,
        "note": _TEXT,
        "cite": _CITE,
        "media": _MEDIA,
    },
    required=["type"],
)

FAMILY_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "cronicl family.yml",
    "description": "Every top-level key is a person id, or two person ids joined by + (a couple).",
    "type": "object",
    "patternProperties": {
        "^(?=.{1,64}$)[a-z0-9]+(-[a-z0-9]+)*$": {"$ref": "#/$defs/person"},
        r"^\s*[a-z0-9]+(-[a-z0-9]+)*\s*\+\s*[a-z0-9]+(-[a-z0-9]+)*\s*$": {"$ref": "#/$defs/couple"},
    },
    "additionalProperties": False,
    "$defs": {
        "person": {
            "oneOf": [
                {"type": "null"},
                {"type": "string", "maxLength": 0},
                _object(
                    {
                        "name": _object(
                            {
                                "given": _TEXT,
                                "surname": _TEXT,
                                "prefix": _TEXT,
                                "suffix": _TEXT,
                                "nickname": _TEXT,
                                "also": {"oneOf": [_TEXT, {"type": "array", "items": _TEXT}]},
                            }
                        ),
                        "sex": {"oneOf": [{"type": "string", "pattern": '^([mM][aA][lL][eE]|[fF][eE][mM][aA][lL][eE]|[uU][nN][kK][nN][oO][wW][nN]|[oO][tT][hH][eE][rR])$', "description": "male, female, unknown or other, in any case"}, {"type": "null"}]},
                        "birth": _FACT,
                        "death": _FACT,
                        "parents": {"oneOf": [{"type": "null"}, {"type": "array", "items": _TEXT, "maxItems": 2}]},
                        "adoptive-parents": {"oneOf": [{"type": "null"}, {"type": "array", "items": _TEXT, "maxItems": 2}]},
                        "events": {"oneOf": [{"type": "null"}, {"type": "array", "items": _EVENT}]},
                        "portrait": _TEXT,
                        "media": _MEDIA,
                        "living": _TEXT,
                        "refs": _object({"gedcom": _TEXT, "gallery": _TEXT}),
                        "bio": _TEXT,
                    }
                ),
            ]
        },
        "couple": {
            "oneOf": [
                {"type": "null"},
                {"type": "string", "maxLength": 0},
                _object({"events": {"oneOf": [{"type": "null"}, {"type": "array", "items": _EVENT}]}, "note": _TEXT, "media": _MEDIA}),
            ]
        },
    },
}


SOURCES_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "cronicl sources.yml",
    "description": "Every top-level key is a source id; a fact cites it with `cite: {source: id}` in family.yml.",
    "type": "object",
    "patternProperties": {"^(?=.{1,64}$)[a-z0-9]+(-[a-z0-9]+)*$": {"$ref": "#/$defs/source"}},
    "additionalProperties": False,
    "$defs": {
        "source": {
            "oneOf": [
                {"type": "null"},
                _EMPTY,
                _object(
                    {
                        "title": _TEXT,
                        "author": _TEXT,
                        "publication": _TEXT,
                        "repository": _TEXT,
                        "note": _TEXT,
                        "files": _MEDIA,
                        "links": _MEDIA,
                        "publish": _TEXT,
                        "refs": {"oneOf": [{"type": "null"}, _EMPTY, _object({"gedcom": _TEXT})]},
                    }
                ),
            ]
        }
    },
}
