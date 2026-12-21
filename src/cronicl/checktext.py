"""Loading and checking a family from text (it sits beside checks.py because the site settings are checked too), so a proposed edit can be checked before anything is written."""
from __future__ import annotations

from pathlib import Path

from .checks import check_all
from .core.family import read_family_texts
from .core.issues import Issue
from .core.model import Tree
from .core.sources import load_sources_text, sources_broken
from .core.store import load_site_text, schema_version_of


def load_tree_from_texts(
    site_text: str | None, files: dict[str, str], data_dir: Path = Path("."), sources_text: str | None = None
) -> tuple[Tree, list[Issue]]:
    """The tree and the loader's issues for `files` (relative name -> text), the text of site.yml (None: no file)
    and the text of sources.yml (None: no file)."""
    site, issues = load_site_text(site_text)
    tree = Tree(site=site, schema_version=schema_version_of(site), data_dir=Path(data_dir))
    tree.sources, source_issues = load_sources_text(sources_text, tree.schema_version)
    tree.sources_broken = sources_broken(source_issues)
    issues = issues + source_issues
    people, record_issues = read_family_texts(files, data_dir, tree.sources)
    for person in people:
        tree.people[person.id] = person
    return tree, issues + record_issues


def check_texts(site_text: str | None, files: dict[str, str], data_dir: Path = Path("."), sources_text: str | None = None) -> list[Issue]:
    """Everything `cronicl check` would report for these texts."""
    tree, load = load_tree_from_texts(site_text, files, data_dir, sources_text)
    return check_all(tree, load)
