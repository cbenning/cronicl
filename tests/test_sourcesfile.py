"""sources.yml: the loader, its checks and the media entry shapes."""
import pytest

from cronicl.core.issues import Issue
from cronicl.core.sources import load_sources_text, parse_media
from cronicl.core.store import load_tree
from cronicl.core.yamltext import load_text

CENSUS = """\
census-1851-ockham:
  title: 1851 Census, Ockham, Surrey
  repository: The National Archives
  publication: HO 107/1604
  files: [sources/census-1851-ockham.pdf]
  links: ["https://www.familysearch.org/ark:/61903/1:1:XXXX"]
"""


def codes(issues):
    return [(i.code, i.line) for i in issues]


def test_valid_source_loads_every_field():
    sources, issues = load_sources_text(CENSUS + "  author: Clerk\n  note: Seen 2026\n  publish: true\n  refs: {gedcom: S1}\n")
    assert issues == []
    source = sources["census-1851-ockham"]
    assert (source.title, source.repository, source.publication) == ("1851 Census, Ockham, Surrey", "The National Archives", "HO 107/1604")
    assert (source.author, source.note, source.publish, source.gedcom_id) == ("Clerk", "Seen 2026", True, "S1")
    assert [f.file for f in source.files] == ["sources/census-1851-ockham.pdf"]
    assert [link.url for link in source.links] == ["https://www.familysearch.org/ark:/61903/1:1:XXXX"]
    assert source.line == 1


@pytest.mark.parametrize("text", ["", "# nothing here\n", "{}\n"])
def test_an_empty_or_comment_only_file_is_fine(text):
    assert load_sources_text(text) == ({}, [])


def test_no_file_means_no_sources():
    assert load_sources_text(None) == ({}, [])


@pytest.mark.parametrize("text", ["- a\n- b\n", "just text\n"])
def test_not_a_mapping_is_a_bad_sources_file(text):
    sources, issues = load_sources_text(text)
    assert sources == {} and codes(issues) == [("E-BAD-SOURCES", 1)]


def test_unparseable_text_is_a_bad_sources_file_with_the_line():
    _, issues = load_sources_text("a:\n  title: [unclosed\n")
    assert [i.code for i in issues] == ["E-BAD-SOURCES"] and issues[0].line is not None


def test_bad_keys_are_reported_with_their_line():
    _, issues = load_sources_text("good:\n  title: T\nCensus 1851:\n  title: T\nUPPER:\n  title: T\n")
    assert codes(issues) == [("E-SOURCE-KEY", 3), ("E-SOURCE-KEY", 5)]


def test_a_source_must_be_a_mapping():
    _, issues = load_sources_text("a: just text\nb:\n  - x\n")
    assert codes(issues) == [("E-SOURCE-SHAPE", 1), ("E-SOURCE-SHAPE", 2)]


def test_a_list_where_text_is_expected_is_a_shape_error():
    sources, issues = load_sources_text("a:\n  title: [x]\n")
    assert codes(issues) == [("E-SOURCE-SHAPE", 2)] and sources["a"].title is None


def test_a_source_with_no_title_warns_once():
    _, issues = load_sources_text("a:\n  author: X\nb: {}\n")
    assert codes(issues) == [("W-SOURCE-NO-TITLE", 1), ("W-SOURCE-NO-TITLE", 3)]


def test_unknown_keys_warn_with_a_suggestion_but_x_keys_do_not():
    _, issues = load_sources_text("a:\n  title: T\n  titel: T\n  x-shelf: 4\n")
    assert codes(issues) == [("W-UNKNOWN-KEY", 3)] and "title" in issues[0].message


def test_a_blank_known_key_is_a_blank_warning():
    _, issues = load_sources_text("a:\n  title: T\n  author:\n")
    assert codes(issues) == [("W-BLANK", 3)]


def test_a_source_id_written_twice_warns_and_the_later_one_wins():
    sources, issues = load_sources_text("a:\n  title: One\na:\n  title: Two\n")
    assert codes(issues) == [("W-DUPLICATE-KEY", 3)] and sources["a"].title == "Two"


def test_a_source_id_may_equal_a_person_id(tmp_path, write):
    write(tmp_path, "family.yml", "ada:\n  name: {given: Ada}\n")
    write(tmp_path, "sources.yml", "ada:\n  title: Ada's diary\n")
    write(tmp_path, "site.yml", "schema_version: 4\n")
    tree, issues = load_tree(tmp_path)
    assert issues == [] and "ada" in tree.people and tree.sources["ada"].title == "Ada's diary"


def media(text, code="E-RECORD-SHAPE"):
    issues: list[Issue] = []
    return parse_media(load_text(text).data["media"], issues, "x: ", "family.yml", 1, code), issues


def test_media_entries_take_four_forms():
    refs, issues = media("media:\n  - scans/a.pdf\n  - https://example.org/a\n  - {file: b.jpg, title: B}\n  - {url: 'http://x.org/c', publish: true}\n")
    assert issues == []
    assert [(r.file, r.url, r.title, r.publish) for r in refs] == [
        ("scans/a.pdf", None, None, None),
        (None, "https://example.org/a", None, None),
        ("b.jpg", None, "B", None),
        (None, "http://x.org/c", None, True),
    ]
    assert [r.line for r in refs] == [2, 3, 4, 5]


@pytest.mark.parametrize("entry", ["{file: a.pdf, url: 'http://x.org'}", "{title: only}", "{file: ''}", "[x]", "{file: [a]}", "{file: a.pdf, url: ''}"])
def test_a_media_entry_needs_exactly_one_of_file_or_url(entry):
    refs, issues = media(f"media:\n  - {entry}\n")
    assert refs == [] and codes(issues) == [("E-RECORD-SHAPE", 2)]


def test_a_media_title_must_be_text():
    refs, issues = media("media:\n  - {file: a.pdf, title: [x]}\n")
    assert codes(issues) == [("E-RECORD-SHAPE", 2)]


def test_source_files_and_links_name_themselves_in_the_shape_error():
    _, issues = load_sources_text("a:\n  title: T\n  files: x.pdf\n  links: y\n")
    assert [i.message.split(" must")[0].rsplit(" ", 1)[-1] for i in issues] == ["files", "links"]


def test_media_that_is_not_a_list_is_a_shape_error_with_the_chosen_code():
    refs, issues = media("media: scans/a.pdf\n", "E-SOURCE-SHAPE")
    assert refs == [] and [i.code for i in issues] == ["E-SOURCE-SHAPE"]


def test_media_mapping_unknown_keys_and_bad_publish():
    _, issues = media("media:\n  - {file: a.pdf, titel: A, publish: maybe}\n")
    assert sorted(i.code for i in issues) == ["E-RECORD-SHAPE", "W-UNKNOWN-KEY"]


def test_a_version_3_folder_with_sources_is_one_needs_schema_4_error():
    _, issues = load_sources_text(CENSUS, schema_version=3)
    assert [(i.code, i.path, i.line) for i in issues] == [("E-NEEDS-SCHEMA-4", "sources.yml", 1)]


def test_load_tree_exposes_sources_and_their_issues(tmp_path, write):
    write(tmp_path, "family.yml", "ada:\n  name: {given: Ada}\n")
    write(tmp_path, "sources.yml", CENSUS + "bad id:\n  title: x\n")
    write(tmp_path, "site.yml", "schema_version: 4\n")
    tree, issues = load_tree(tmp_path)
    assert tree.sources["census-1851-ockham"].title == "1851 Census, Ockham, Surrey"
    assert [(i.code, i.path) for i in issues] == [("E-SOURCE-KEY", "sources.yml")]
