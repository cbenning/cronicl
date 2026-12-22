"""The evidence commands: `source add/list/show`, `cite` and `attach`."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .core.edit import EditError
from .core.safewrite import write_files
from .core.sourceedit import Plan, plan_attach, plan_cite, plan_cite_new, plan_source_add, preview
from .core.sourcereport import describe_source, source_rows
from .core.store import load_tree


def _finish(args, plan: Plan) -> int:
    """Print what the plan does; write it with --apply."""
    root = Path(args.dir)
    if not plan.changes:
        print("\n".join(plan.notes))
        return 0
    if not args.apply:
        print(preview(root, plan))
        print("dry run; re-run with --apply (-a) to write these changes")
        return 0
    write_files(plan.changes)
    print("\n".join(plan.notes))
    return 0


def cmd_source_add(args) -> int:
    plan = plan_source_add(
        Path(args.dir), args.title, source_id=args.id, files=args.file or [], links=args.link or [],
        author=args.author, publication=args.publication, repository=args.repository,
    )
    return _finish(args, plan)


def cmd_source_list(args) -> int:
    tree, _ = load_tree(Path(args.dir))
    rows = source_rows(tree, unused_only=args.unused)
    if args.format == "json":
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    width = max((len(row["id"]) for row in rows), default=0)
    for row in rows:
        extras = [f"cited {row['citations']}x" if row["citations"] else "unused"]
        extras += [f"{row['files']} file{'' if row['files'] == 1 else 's'}"] if row["files"] else []
        extras += [f"{row['links']} link{'' if row['links'] == 1 else 's'}"] if row["links"] else []
        print(f"{row['id']:<{width}}  {row['title'] or '(no title)'}  [{', '.join(extras)}]")
    return 0


def cmd_source_show(args) -> int:
    tree, _ = load_tree(Path(args.dir))
    if args.id not in tree.sources:
        known = ", ".join(sorted(tree.sources)) or "none yet"
        raise EditError(f"no source {args.id!r}; the sources are: {known}")
    print(describe_source(tree, args.id), end="")
    return 0


def cmd_cite(args) -> int:
    root = Path(args.dir)
    if args.new is not None:
        if len(args.items) != 1:
            raise EditError("with --new, name one fact to cite: cronicl cite TARGET --new TITLE")
        plan = plan_cite_new(
            root, args.items[0], args.new, source_id=args.id, files=args.file or [], links=args.link or [], page=args.page,
            author=args.author, publication=args.publication, repository=args.repository,
        )
    else:
        if len(args.items) < 2:
            raise EditError("name a source and at least one fact: cronicl cite SOURCE TARGET... (or use --new TITLE)")
        if args.file or args.link or args.id:
            raise EditError("--file, --link and --id describe a new source; use them with --new")
        plan = plan_cite(root, args.items[0], args.items[1:], page=args.page)
    return _finish(args, plan)


def cmd_attach(args) -> int:
    return _finish(args, plan_attach(Path(args.dir), args.target, args.what, title=args.title))


def _apply(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-a", "--apply", action="store_true", help="write the changes (default: preview only)")


def _describe(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--author")
    parser.add_argument("--publication", help="publisher, date, archive reference")
    parser.add_argument("--repository", help="where the document is kept")
    parser.add_argument("--file", action="append", metavar="PATH", help="a file of the document; copied into media/sources/ (repeat for more)")
    parser.add_argument("--link", action="append", metavar="URL", help="where the document is online (repeat for more)")


def add_parsers(sub, common: argparse.ArgumentParser) -> None:
    """Register the commands on the main parser's subparsers."""
    p = sub.add_parser("source", parents=[common], help="the documents the family is evidenced by (sources.yml)")
    source_sub = p.add_subparsers(dest="source_command", required=True)

    q = source_sub.add_parser("add", parents=[common], help="add a source to sources.yml (preview unless --apply)")
    q.add_argument("title", help="what the document is, e.g. '1851 Census, Ockham, Surrey'")
    q.add_argument("--id", help="the source's id (default: made from the title)")
    _describe(q)
    _apply(q)
    q.set_defaults(func=cmd_source_add)

    q = source_sub.add_parser("list", parents=[common], help="list the sources and how often each is cited (read-only)")
    q.add_argument("--unused", action="store_true", help="only sources nothing cites")
    q.add_argument("--format", choices=["text", "json"], default="text")
    q.set_defaults(func=cmd_source_list)

    q = source_sub.add_parser("show", parents=[common], help="print one source and every fact that cites it (read-only)")
    q.add_argument("id", help="a source id (see `cronicl source list`)")
    q.set_defaults(func=cmd_source_show)

    p = sub.add_parser(
        "cite", parents=[common],
        help="cite a source on facts: `cite SOURCE TARGET...`, or make one: `cite TARGET --new TITLE` (preview unless --apply)",
    )
    p.add_argument("items", nargs="+", metavar="SOURCE TARGET", help="a source id, then facts such as ada.birth, ada.residence:2, 'a + b.marriage'")
    p.add_argument("--page", help="where in the source (a page, folio or entry)")
    p.add_argument("--new", metavar="TITLE", help="make a new source with this title and cite it on the one TARGET")
    p.add_argument("--id", help="with --new: the new source's id")
    _describe(p)
    _apply(p)
    p.set_defaults(func=cmd_cite)

    p = sub.add_parser("attach", parents=[common], help="attach a file or web link to a person, couple or fact (preview unless --apply)")
    p.add_argument("target", help="ada, 'a + b', ada.birth, ada.residence:2 ...")
    p.add_argument("what", metavar="FILE_OR_URL", help="a file (copied into media/<id>/) or an http(s) address")
    p.add_argument("--title", help="a caption")
    _apply(p)
    p.set_defaults(func=cmd_attach)
