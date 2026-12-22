"""`source add`, `cite` and `attach`: what each plan changes, and what it refuses."""
import pytest

from cronicl.checks import check_all
from cronicl.core.edit import EditError
from cronicl.core.safewrite import write_files
from cronicl.core.sourceedit import (
    Workspace, fact_spec, plan_attach, plan_cite, plan_cite_new, plan_source_add, plan_source_attach, preview, resolve_target,
)
from cronicl.core.store import load_tree

FAMILY = """\
ada:
  name: {given: Ada, surname: Lovelace}
  birth: {date: 1815-12-10, place: London, cite: Parish register}
  death: 1852-11-27
  events:
    - {type: residence, date: 1840, place: Ockham}
    - {type: residence, date: 1850, place: Esher}
    - {type: occupation, value: Countess}
will:
  name: {given: William, surname: King}
ada + will:
  events:
    - {type: marriage, date: 1835-07-08}
"""
SOURCES = "census:\n  title: 1851 Census\n"


def folder(tmp_path, write, *, sources=SOURCES, version=4, family=FAMILY):
    write(tmp_path, "family.yml", family)
    write(tmp_path, "site.yml", f"title: T\nschema_version: {version}\n")
    if sources is not None:
        write(tmp_path, "sources.yml", sources)
    return tmp_path


def apply(plan):
    write_files(plan.changes)


def codes(tmp_path):
    tree, load = load_tree(tmp_path)
    return sorted(i.code for i in check_all(tree, load))


@pytest.mark.parametrize(
    ("spec", "label", "steps"),
    [("ada", "ada", ()), ("ada.birth", "ada.birth", ("birth",)), ("ada.death", "ada.death", ("death",)),
     ("ada.occupation", "ada.occupation", ("events", 2)), ("ada.residence:2", "ada.residence:2", ("events", 1)),
     ("will + ada.marriage", "ada + will.marriage", ("events", 0)), ("will + ada", "ada + will", ())],
)
def test_targets_find_the_record_or_the_fact(tmp_path, write, spec, label, steps):
    tree, _ = load_tree(folder(tmp_path, write))
    found = resolve_target(tree, tmp_path, spec)
    assert (found.label, found.steps) == (label, steps) and found.path == tmp_path / "family.yml"


@pytest.mark.parametrize(
    ("spec", "message"),
    [("nobody", "no person"), ("ada.baptism", "no 'baptism' fact"), ("ada.residence", "residence:1 to residence:2"),
     ("ada.residence:3", "does not name a fact"), ("will.birth", "no birth recorded"), ("ada + nobody", "no person"),
     ("ada + ada.marriage", "no record for"), ("ada.marriage", "no 'marriage' fact")],
)
def test_a_bad_target_is_refused_and_the_valid_ones_are_listed(tmp_path, write, spec, message):
    tree, _ = load_tree(folder(tmp_path, write))
    with pytest.raises(EditError, match=message) as raised:
        resolve_target(tree, tmp_path, spec)
    if "facts of" in str(raised.value):
        assert "birth" in str(raised.value) or "none" in str(raised.value)


def test_source_add_makes_an_id_from_the_title_and_writes_it(tmp_path, write):
    folder(tmp_path, write)
    plan = plan_source_add(tmp_path, "Death certificate, Ada Lovelace", author="Registrar", repository="GRO")
    assert [p.name for p in plan.changes] == ["sources.yml"]
    apply(plan)
    tree, _ = load_tree(tmp_path)
    source = tree.sources["death-certificate-ada-lovelace"]
    assert (source.title, source.author, source.repository) == ("Death certificate, Ada Lovelace", "Registrar", "GRO")
    assert "census" in tree.sources and (tmp_path / "sources.yml").read_text().startswith(SOURCES)


def test_source_add_numbers_a_clashing_id_and_refuses_a_clashing_given_id(tmp_path, write):
    folder(tmp_path, write)
    assert "1851-census-2" in plan_source_add(tmp_path, "1851 Census", source_id="1851-census-2").changes[tmp_path / "sources.yml"]
    write(tmp_path, "sources.yml", "1851-census:\n  title: One\n")
    assert "1851-census-2:" in plan_source_add(tmp_path, "1851 Census").changes[tmp_path / "sources.yml"]
    with pytest.raises(EditError, match="already a source"):
        plan_source_add(tmp_path, "Other", source_id="1851-census")
    with pytest.raises(EditError, match="not a valid id"):
        plan_source_add(tmp_path, "Other", source_id="Bad Id")
    with pytest.raises(EditError, match="needs a title"):
        plan_source_add(tmp_path, "  ")


def test_source_add_creates_sources_yml_and_moves_a_version_3_folder_to_4(tmp_path, write):
    folder(tmp_path, write, sources=None, version=3)
    plan = plan_source_add(tmp_path, "Parish book")
    assert sorted(p.name for p in plan.changes) == ["site.yml", "sources.yml"]
    apply(plan)
    assert "schema_version: 4" in (tmp_path / "site.yml").read_text() and codes(tmp_path) == ["W-SOURCE-UNUSED"]


def test_source_add_copies_a_file_and_links(tmp_path, write):
    folder(tmp_path / "f", write, sources=None)
    scan = tmp_path / "scan.PDF"
    scan.write_bytes(b"%PDF-1.4 x")
    plan = plan_source_add(tmp_path / "f", "Census", files=[str(scan)], links=["https://example.org/census"])
    assert plan.changes[tmp_path / "f" / "media" / "sources" / "census.pdf"] == b"%PDF-1.4 x"
    assert any("copy" in note and "10 bytes" in note for note in plan.notes)
    apply(plan)
    source = load_tree(tmp_path / "f")[0].sources["census"]
    assert [f.file for f in source.files] == ["sources/census.pdf"] and [link.url for link in source.links] == ["https://example.org/census"]
    assert "W-MEDIA-MISSING" not in codes(tmp_path / "f")


def test_a_file_already_under_media_is_referenced_and_not_copied(tmp_path, write):
    folder(tmp_path, write)
    inside = write(tmp_path, "media/scans/c.pdf", "x")
    plan = plan_source_add(tmp_path, "Census scan", files=[str(inside)])
    assert list(plan.changes) == [tmp_path / "sources.yml"] and "scans/c.pdf" in plan.changes[tmp_path / "sources.yml"]


def test_a_second_file_gets_a_numbered_name_and_a_taken_name_is_not_overwritten(tmp_path, write):
    folder(tmp_path, write, sources=None)
    write(tmp_path, "media/sources/census.pdf", "different")
    one, two = tmp_path / "a.pdf", tmp_path / "b.pdf"
    one.write_bytes(b"one")
    two.write_bytes(b"two")
    plan = plan_source_add(tmp_path, "Census", files=[str(one), str(two)])
    assert sorted(p.name for p in plan.changes if p.suffix == ".pdf") == ["census-2.pdf", "census-3.pdf"]
    assert (tmp_path / "media" / "sources" / "census.pdf").read_text() == "different"


def test_source_add_refuses_a_missing_file_a_bad_link_and_a_broken_sources_file(tmp_path, write):
    folder(tmp_path, write)
    with pytest.raises(EditError, match="not a file"):
        plan_source_add(tmp_path, "X", files=[str(tmp_path / "nope.pdf")])
    with pytest.raises(EditError, match="not an http"):
        plan_source_add(tmp_path, "X", links=["ftp://x.org"])
    write(tmp_path, "sources.yml", "a: [unclosed\n")
    with pytest.raises(EditError, match="sources.yml cannot be read"):
        plan_source_add(tmp_path, "X")


def test_cite_adds_a_citation_to_each_target_in_one_write(tmp_path, write):
    folder(tmp_path, write)
    plan = plan_cite(tmp_path, "census", ["ada.residence:1", "ada.occupation", "ada.birth"], page="folio 12")
    apply(plan)
    tree, _ = load_tree(tmp_path)
    ada = tree.people["ada"]
    assert [(c.source, c.page) for c in ada.events[0].citations] == [("census", "folio 12")]
    assert [c.source for c in ada.events[2].citations] == ["census"]
    assert [(c.source, c.text) for c in ada.birth.citations] == [(None, "Parish register"), ("census", "1851 Census")]
    assert codes(tmp_path) == []


def test_cite_on_a_couple_fact_and_a_fact_without_a_page(tmp_path, write):
    folder(tmp_path, write)
    apply(plan_cite(tmp_path, "census", ["will + ada.marriage"]))
    tree, _ = load_tree(tmp_path)
    assert [c.source for c in tree.people["ada"].partnerships[0].citations] == ["census"]


def test_citing_twice_is_a_no_op_unless_the_page_differs(tmp_path, write):
    folder(tmp_path, write)
    apply(plan_cite(tmp_path, "census", ["ada.death"], page="3"))
    again = plan_cite(tmp_path, "census", ["ada.death"], page="3")
    assert again.changes == {} and "already cites" in again.notes[0]
    assert plan_cite(tmp_path, "census", ["ada.death"], page="4").changes


def test_cite_checks_every_target_before_changing_anything(tmp_path, write):
    folder(tmp_path, write)
    with pytest.raises(EditError):
        plan_cite(tmp_path, "census", ["ada.birth", "ada.baptism"])
    with pytest.raises(EditError, match="no source 'ghost'"):
        plan_cite(tmp_path, "ghost", ["ada.birth"])
    with pytest.raises(EditError, match="whole record"):
        plan_cite(tmp_path, "census", ["ada"])


def test_cite_new_makes_the_source_and_cites_it(tmp_path, write):
    folder(tmp_path, write, version=3, sources=None)
    plan = plan_cite_new(tmp_path, "ada.death", "Death certificate", page="entry 214", links=["https://example.org/d"])
    assert sorted(p.name for p in plan.changes) == ["family.yml", "site.yml", "sources.yml"]
    apply(plan)
    tree, _ = load_tree(tmp_path)
    assert tree.people["ada"].death.citations[0].page == "entry 214" and "death-certificate" in tree.sources
    assert codes(tmp_path) == []


def test_attach_a_file_copies_it_under_the_person_and_lists_it(tmp_path, write):
    folder(tmp_path / "f", write, sources=None)
    photo = tmp_path / "portrait one.jpg"
    photo.write_bytes(b"jpeg")
    plan = plan_attach(tmp_path / "f", "ada", str(photo), title="Portrait")
    assert (tmp_path / "f" / "media" / "ada" / "portrait one.jpg") in plan.changes
    apply(plan)
    media = load_tree(tmp_path / "f")[0].people["ada"].media
    assert [(m.file, m.title) for m in media] == [("ada/portrait one.jpg", "Portrait")]
    assert codes(tmp_path / "f") == []


def test_attach_a_link_to_a_fact_and_to_a_couple(tmp_path, write):
    folder(tmp_path, write)
    apply(plan_attach(tmp_path, "ada.birth", "https://example.org/baptism"))
    apply(plan_attach(tmp_path, "ada + will", "https://example.org/wedding", title="Wedding"))
    tree, _ = load_tree(tmp_path)
    assert [m.url for m in tree.people["ada"].birth.media] == ["https://example.org/baptism"]
    assert [(m.url, m.title) for m in tree.people["ada"].couple_media["will"]] == [("https://example.org/wedding", "Wedding")]


def test_attach_copies_a_couples_file_under_a_folder_named_for_both(tmp_path, write):
    folder(tmp_path / "f", write)
    photo = tmp_path / "wedding.jpg"
    photo.write_bytes(b"j")
    assert (tmp_path / "f" / "media" / "ada+will" / "wedding.jpg") in plan_attach(tmp_path / "f", "will + ada", str(photo)).changes


def test_attaching_the_same_thing_twice_is_a_no_op(tmp_path, write):
    folder(tmp_path, write)
    apply(plan_attach(tmp_path, "ada", "https://example.org/x"))
    again = plan_attach(tmp_path, "ada", "https://example.org/x")
    assert again.changes == {} and "already has" in again.notes[0]


def test_attach_moves_a_version_3_folder_to_4_and_refuses_bad_input(tmp_path, write):
    folder(tmp_path, write, sources=None, version=3)
    assert "site.yml" in [p.name for p in plan_attach(tmp_path, "ada", "https://example.org/x").changes]
    with pytest.raises(EditError, match="not a file"):
        plan_attach(tmp_path, "ada", str(tmp_path / "missing.jpg"))
    with pytest.raises(EditError, match="not an http"):
        plan_attach(tmp_path, "ada", "https://")


def test_the_preview_names_each_copy_and_shows_the_diff(tmp_path, write):
    folder(tmp_path, write)
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x" * 2500)
    text = preview(tmp_path, plan_attach(tmp_path, "ada", str(photo)))
    assert "copy" in text and "2.5 KB" in text and "+++ b/family.yml" in text and "media" in text
    assert "ada/p.jpg" in text


# ---- review fixes --------------------------------------------------------------------------------------------------
def test_one_fact_named_twice_is_cited_once(tmp_path, write):
    folder(tmp_path, write)
    plan = plan_cite(tmp_path, "census", ["ada.birth", "ada.birth", "will + ada.marriage", "ada + will.marriage"])
    apply(plan)
    tree, _ = load_tree(tmp_path)
    assert [c.source for c in tree.people["ada"].birth.citations] == [None, "census"]
    assert (tmp_path / "family.yml").read_text().count("source: census") == 2


def test_a_byte_order_mark_in_site_yml_does_not_double_the_version(tmp_path, write):
    folder(tmp_path, write, version=3)
    (tmp_path / "site.yml").write_bytes(b"\xef\xbb\xbfschema_version: 3\ntitle: T\n")
    apply(plan_source_add(tmp_path, "Census"))
    assert (tmp_path / "site.yml").read_text(encoding="utf-8").count("schema_version") == 1
    assert "W-DUPLICATE-KEY" not in codes(tmp_path)


def test_an_unreadable_schema_version_refuses(tmp_path, write):
    folder(tmp_path, write, version=5)
    with pytest.raises(EditError, match="schema_version"):
        plan_source_add(tmp_path, "Census")


def test_a_crlf_sources_file_stays_crlf_and_an_empty_mapping_is_replaced(tmp_path, write):
    folder(tmp_path, write, sources=None)
    (tmp_path / "sources.yml").write_bytes(b"census:\r\n  title: Census\r\n")
    apply(plan_source_add(tmp_path, "Parish"))
    raw = (tmp_path / "sources.yml").read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") and b"parish:" in raw
    (tmp_path / "sources.yml").write_text("{}\n")
    apply(plan_source_add(tmp_path, "Parish"))
    assert list(load_tree(tmp_path)[0].sources) == ["parish"]


def test_file_names_that_would_not_read_back_are_refused(tmp_path, write):
    folder(tmp_path, write)
    odd = tmp_path / "scan.txt "
    odd.write_text("x")
    with pytest.raises(EditError, match="usable file name"):
        plan_attach(tmp_path, "ada", str(odd))


def test_a_link_under_media_that_leaves_it_is_not_taken_for_the_same_file(tmp_path, write):
    folder(tmp_path / "f", write)
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    (tmp_path / "f" / "media" / "ada").mkdir(parents=True)
    (tmp_path / "f" / "media" / "ada" / "outside.txt").symlink_to(outside)
    apply(plan_attach(tmp_path / "f", "ada", str(outside)))
    assert (tmp_path / "f" / "media" / "ada" / "outside-2.txt").read_text() == "x"
    assert "W-MEDIA-UNSAFE" not in codes(tmp_path / "f")


def test_the_same_file_named_twice_is_one_file_of_the_source(tmp_path, write):
    folder(tmp_path, write)
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF")
    apply(plan_source_add(tmp_path, "Census 1851", files=[str(scan), str(scan)], repository=" "))
    source = load_tree(tmp_path)[0].sources["census-1851"]
    assert [f.file for f in source.files] == ["sources/census-1851.pdf"] and source.repository is None


def test_a_couple_is_told_to_cite_a_marriage_not_a_birth(tmp_path, write):
    folder(tmp_path, write)
    with pytest.raises(EditError, match=r"ada \+ will\.marriage"):
        plan_cite(tmp_path, "census", ["ada + will"])


@pytest.mark.parametrize("current", ["﻿{}\n", "# sources\n{}\n"])
def test_source_add_replaces_an_empty_mapping_with_a_bom_or_a_comment(tmp_path, write, current):
    folder(tmp_path, write, sources=None)
    (tmp_path / "sources.yml").write_text(current, encoding="utf-8")
    apply(plan_source_add(tmp_path, "Parish"))
    assert list(load_tree(tmp_path)[0].sources) == ["parish"]
    assert "{}" not in (tmp_path / "sources.yml").read_text(encoding="utf-8")


def test_cite_keeps_the_comments_of_a_bare_date_birth(tmp_path, write):
    folder(tmp_path, write, family="ada:  # the countess\n  birth: 1815-12-10  # per the register\n")
    apply(plan_cite(tmp_path, "census", ["ada.birth"], page="4"))
    text = (tmp_path / "family.yml").read_text()
    assert "# the countess" in text and "# per the register" in text and "source: census" in text


@pytest.mark.parametrize("current", ["{}  # none\n", "{ }\n", "---\n{}\n", "# a\n---\n{}\n", "{}\n...\n", "﻿# a\n{}\n"])
def test_source_add_takes_any_spelling_of_no_sources_yet(tmp_path, write, current):
    folder(tmp_path, write, sources=None)
    (tmp_path / "sources.yml").write_text(current, encoding="utf-8")
    apply(plan_source_add(tmp_path, "Parish"))
    assert list(load_tree(tmp_path)[0].sources) == ["parish"]


# ---- what the TUI uses ---------------------------------------------------------------------------------------------
def test_a_document_or_link_is_added_to_a_source(tmp_path, write):
    folder(tmp_path, write)
    scan = tmp_path / "scan.PDF"
    scan.write_bytes(b"%PDF")
    apply(plan_source_attach(tmp_path, "census", str(scan)))
    apply(plan_source_attach(tmp_path, "census", "https://example.org/c"))
    source = load_tree(tmp_path)[0].sources["census"]
    assert [f.file for f in source.files] == ["sources/census.pdf"] and [x.url for x in source.links] == ["https://example.org/c"]
    assert (tmp_path / "media" / "sources" / "census.pdf").read_bytes() == b"%PDF"
    assert "already has" in plan_source_attach(tmp_path, "census", str(scan)).notes[0]
    assert codes(tmp_path) == ["W-SOURCE-UNUSED"]
    with pytest.raises(EditError, match="no source"):
        plan_source_attach(tmp_path, "ghost", "https://example.org")


def test_facts_are_named_the_way_cite_names_them():
    record = {"events": [{"type": "residence"}, {"type": "Residence"}, {"type": "occupation"}, {"note": "no type"}]}
    assert fact_spec("ada", record, ("ada", "birth", "date")) == "ada.birth"
    assert fact_spec("ada", record, ("ada", "events", 1, "place")) == "ada.residence:2"
    assert fact_spec("ada", record, ("ada", "events", 2)) == "ada.occupation"
    assert fact_spec("ada + will", record, ("ada + will", "events", 2)) == "ada + will.occupation"
    assert fact_spec("ada + will", record, ("ada + will", "birth")) is None
    assert fact_spec("ada", record, ("ada", "events", 3)) is None
    assert fact_spec("ada", record, ("ada", "name", "given")) is None and fact_spec("ada", record, ("ada",)) is None


def test_a_plan_reads_what_a_workspace_holds_and_does_not_copy_a_file_twice(tmp_path, write):
    folder(tmp_path, write)
    tree, issues = load_tree(tmp_path)
    waiting = {}
    space = Workspace(tmp_path, tree, issues, lambda path: path.read_text() if path.is_file() else "", waiting.get)
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"one")
    first = plan_attach(space, "ada", str(scan))
    waiting.update({path: data for path, data in first.changes.items() if isinstance(data, bytes)})
    again = plan_attach(space, "ada.birth", str(scan))
    assert not [p for p in again.changes if p.suffix == ".pdf"]  # the same bytes are already waiting under that name
    scan.write_bytes(b"two")
    other = plan_attach(space, "ada.death", str(scan))
    assert [p.relative_to(tmp_path).as_posix() for p in other.changes if p.suffix == ".pdf"] == ["media/ada/scan-2.pdf"]
