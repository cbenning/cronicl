"""Checks for sources, citations and media."""
import pytest

from cronicl.checks import check_all
from cronicl.core.sourcecheck import MAX_MEDIA_BYTES
from cronicl.core.store import load_tree

SOURCES = "census:\n  title: Census 1851\n"


def check(tmp_path, write, family, sources=SOURCES, version=4):
    write(tmp_path, "family.yml", family)
    if sources is not None:
        write(tmp_path, "sources.yml", sources)
    write(tmp_path, "site.yml", f"schema_version: {version}\n")
    tree, load = load_tree(tmp_path)
    return [(i.code, i.path, i.line) for i in check_all(tree, load)]


def media(tmp_path, write, entry, files=()):
    for name in files:
        write(tmp_path, f"media/{name}", "x")
    return check(tmp_path, write, f"a:\n  name: {{given: A}}\n  media:\n    - {entry}\n", sources=None)


def test_a_citation_of_an_unknown_source_is_an_error_at_its_line(tmp_path, write):
    found = check(tmp_path, write, "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: ghost}}\n")
    assert ("E-DANGLING-SOURCE", "family.yml", 3) in found


def test_an_unused_source_warns_at_its_line(tmp_path, write):
    found = check(tmp_path, write, "a: {name: {given: A}}\n", sources=SOURCES + "idle:\n  title: Idle\n")
    assert [f for f in found if f[0] == "W-SOURCE-UNUSED"] == [("W-SOURCE-UNUSED", "sources.yml", 1), ("W-SOURCE-UNUSED", "sources.yml", 3)]


def test_a_source_cited_only_by_a_couple_event_of_any_type_is_used(tmp_path, write):
    family = "a: {name: {given: A}}\nb: {name: {given: B}}\na + b:\n  events:\n    - {type: residence, cite: {source: census}}\n"
    assert not [f for f in check(tmp_path, write, family) if f[0].startswith(("W-SOURCE", "E-DANGLING"))]


def test_a_source_cited_by_a_citation_is_used_and_the_check_is_quiet(tmp_path, write):
    assert check(tmp_path, write, "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: census, page: 3}}\n") == []


@pytest.mark.parametrize("entry", ["../x.pdf", "/etc/passwd", "a//b.pdf", "{file: ../x}"])
def test_an_unsafe_media_path_warns(tmp_path, write, entry):
    assert [f[0] for f in media(tmp_path, write, entry)] == ["W-MEDIA-UNSAFE"]


def test_a_symlink_out_of_media_is_unsafe_and_never_read(tmp_path, write):
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "link.txt").symlink_to(outside)
    assert [f[0] for f in media(tmp_path, write, "link.txt")] == ["W-MEDIA-UNSAFE"]


def test_missing_and_present_files(tmp_path, write):
    assert [f[0] for f in media(tmp_path, write, "scans/a.pdf")] == ["W-MEDIA-MISSING"]
    assert media(tmp_path / "ok", write, "scans/a.pdf", files=["scans/a.pdf"]) == []


def test_a_folder_is_not_a_file(tmp_path, write):
    (tmp_path / "media" / "scans").mkdir(parents=True)
    assert [f[0] for f in media(tmp_path, write, "scans")] == ["W-MEDIA-MISSING"]


def test_a_large_file_warns_but_exactly_the_limit_does_not(tmp_path, write):
    (tmp_path / "media").mkdir()
    for name, size in (("big.pdf", MAX_MEDIA_BYTES + 1), ("edge.pdf", MAX_MEDIA_BYTES)):
        with open(tmp_path / "media" / name, "wb") as handle:
            handle.truncate(size)
    assert [f[0] for f in media(tmp_path, write, "big.pdf")] == ["W-MEDIA-LARGE"]
    assert media(tmp_path, write, "edge.pdf") == []


@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://", "https:///x", "ftp://x.org/a", "'https://exa mple.org'"])
def test_a_bad_link_warns(tmp_path, write, url):
    assert [f[0] for f in media(tmp_path, write, f"{{url: {url}}}")] == ["W-MEDIA-BAD-URL"]


def test_a_good_link_is_quiet(tmp_path, write):
    assert media(tmp_path, write, "https://example.org/records/1") == []


def test_media_is_checked_on_source_files_and_links_and_on_citation_media(tmp_path, write):
    sources = "census:\n  title: C\n  files: [gone.pdf]\n  links: [{url: 'ftp://x'}]\n"
    family = "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: census, media: [missing.jpg]}}\n"
    found = check(tmp_path, write, family, sources=sources)
    assert sorted(found) == [("W-MEDIA-BAD-URL", "sources.yml", 4), ("W-MEDIA-MISSING", "family.yml", 3), ("W-MEDIA-MISSING", "sources.yml", 3)]


def test_the_new_shapes_in_a_version_3_folder_are_one_error_each_and_other_checks_still_run(tmp_path, write):
    family = (
        "a:\n  name: {given: A}\n  media: [x.jpg]\n  birth: {date: 1900, cite: {source: ghost}, media: [y.jpg]}\n"
        "  events:\n    - {type: residence, media: [z.jpg]}\nb: {name: {given: B}}\n"
        "a + b:\n  media: [w.jpg]\n  events:\n    - {type: marriage, cite: [Text, {source: ghost}]}\n"
    )
    found = check(tmp_path, write, family, sources=None, version=3)
    assert sorted(line for code, _, line in found if code == "E-NEEDS-SCHEMA-4") == [3, 4, 4, 6, 9, 11]
    assert ("E-DANGLING-SOURCE", "family.yml", 4) in found


def test_unknown_keys_in_media_and_citations_warn_once(tmp_path, write):
    family = "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: census, pgae: 3}, media: [{file: x, titel: y}]}\n"
    found = check(tmp_path, write, family)
    assert [f for f in found if f[0] == "W-UNKNOWN-KEY"] == [("W-UNKNOWN-KEY", "family.yml", 3), ("W-UNKNOWN-KEY", "family.yml", 3)]


def test_a_mixed_cite_list_raises_no_shape_error(tmp_path, write):
    found = check(tmp_path, write, "a:\n  name: {given: A}\n  birth: {date: 1900, cite: [Parish register, {source: census}]}\n")
    assert found == []


def test_a_citation_of_a_source_that_failed_to_load_is_not_also_dangling(tmp_path, write):
    family = "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: census}}\n"
    found = [f[0] for f in check(tmp_path, write, family, sources="Bad Id:\n  title: T\ncensus:\n  title: C\n")]
    assert "E-SOURCE-KEY" in found and "E-DANGLING-SOURCE" not in found and "W-SOURCE-UNUSED" not in found


def test_a_broken_sources_file_does_not_make_citations_dangle(tmp_path, write):
    family = "a:\n  name: {given: A}\n  birth: {date: 1900, cite: {source: census}}\n"
    found = [f[0] for f in check(tmp_path, write, family, sources="a: [unclosed\n")]
    assert "E-BAD-SOURCES" in found and "E-DANGLING-SOURCE" not in found


def test_a_person_or_couple_record_cannot_cite(tmp_path, write):
    family = "a:\n  name: {given: A}\n  cite: {source: ghost}\n"
    assert "E-DANGLING-SOURCE" not in [f[0] for f in check(tmp_path, write, family)]


@pytest.mark.parametrize("url", ["https://exa\\mple.org/x", "http://:80/x", "https://@/x"])
def test_a_link_without_a_host_or_with_a_backslash_warns(tmp_path, write, url):
    assert [f[0] for f in media(tmp_path, write, f"{{url: '{url}'}}")] == ["W-MEDIA-BAD-URL"]


def test_a_symlink_loop_in_media_is_one_warning_not_a_crash(tmp_path, write):
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "loop").symlink_to("loop")
    assert [f[0] for f in media(tmp_path, write, "loop")] in (["W-MEDIA-MISSING"], ["W-MEDIA-UNSAFE"])
