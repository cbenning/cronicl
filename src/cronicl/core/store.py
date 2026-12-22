"""Loading a data folder: site.yml, and the family (family.yml or family/)."""
from __future__ import annotations

import re
from pathlib import Path

from .family import has_family, read_family
from .issues import Issue
from .model import Tree
from .sources import load_sources, sources_broken
from .yamltext import load_text


def load_site(data_dir: Path) -> tuple[dict, list[Issue]]:
    path = Path(data_dir) / "site.yml"
    if not path.exists():
        return load_site_text(None)
    try:
        raw = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as exc:
        return {"_unreadable": True}, [Issue("E-BAD-SITE-YML", f"cannot read site.yml: {type(exc).__name__}", "site.yml")]
    return load_site_text(raw)


def load_site_text(raw: str | None) -> tuple[dict, list[Issue]]:
    """site.yml from its text (None when there is no file)."""
    if raw is None:
        return {}, [Issue("W-NO-SITE-YML", "site.yml not found; using defaults")]
    unreadable = {"_unreadable": True}  # the owner's intent is unknown, so settings fail closed
    result = load_text(raw)
    if result.error:
        return unreadable, [Issue("E-BAD-SITE-YML", f"cannot parse site.yml: {result.error}", "site.yml", result.error_line)]
    if result.merge_keys:
        return unreadable, [Issue("E-BAD-SITE-YML", "merge keys (<<) are not supported in site.yml; write the values out", "site.yml", result.merge_keys[0])]
    data = result.data
    if not isinstance(data, dict):
        return unreadable, [Issue("E-BAD-SITE-YML", "site.yml must be a mapping", "site.yml")]
    issues: list[Issue] = [
        Issue("W-DUPLICATE-KEY", f"duplicate key {key!r}; the later value is used", "site.yml", line) for key, line in result.duplicates
    ]
    version = data.get("schema_version")
    if version is not None and not (isinstance(version, str) and version.strip() in ("3", "4")):
        issues.append(Issue("E-SCHEMA-VERSION", f"unsupported schema_version {version!r}", "site.yml"))
    return data, issues


def schema_version_of(site: dict) -> int:
    """The format version `site.yml` declares; a file that does not say is read as version 3."""
    version = site.get("schema_version")
    return int(version) if isinstance(version, str) and version.strip() in ("3", "4") else 3


def with_schema_version(text: str, version: int) -> str:
    """site.yml text saying `schema_version: <version>` unless it names a later one, the rest as it was."""
    if text.startswith("\ufeff"):
        return "\ufeff" + with_schema_version(text[1:], version)
    found = re.search(r"(?m)^schema_version:[ \t]*[\"']?(\d*)[\"']?", text)
    if found:
        if found.group(1) and int(found.group(1)) >= version:
            return text
        return text[:found.start()] + f"schema_version: {version}" + text[found.end():]
    newline = "\r\n" if "\r\n" in text else "\n"
    return text + ("" if not text or text.endswith("\n") else newline) + f"schema_version: {version}{newline}"


def load_tree(data_dir: Path) -> tuple[Tree, list[Issue]]:
    """The whole data folder: site settings and the family. A folder with no family file is an error that says how to start one."""
    data_dir = Path(data_dir)
    site, issues = load_site(data_dir)
    tree = Tree(site=site, schema_version=schema_version_of(site), data_dir=data_dir)
    tree.sources, source_issues = load_sources(data_dir, tree.schema_version)
    tree.sources_broken = sources_broken(source_issues)
    issues = issues + source_issues
    if not has_family(data_dir):
        if (data_dir / "family.yaml").exists():
            hint = "; found family.yaml: rename it to family.yml"
        else:
            hint = "; run `cronicl init` to start one"
        return tree, issues + [Issue("E-NO-FAMILY", f"no family.yml (or family/ folder) in {data_dir}{hint}", "family.yml")]
    people, record_issues = read_family(data_dir, tree.sources)
    issues = issues + record_issues
    for person in people:
        tree.people[person.id] = person
    return tree, issues
