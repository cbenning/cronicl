"""GEDCOM import of sources, citations and media: SOUR, REPO and OBJE records become sources.yml, `cite` mappings and `media`."""
import pytest

from cronicl.checks import check_all
from cronicl.core.gedcom import ImportRefused, decode_gedcom, import_nodes, parse_nodes, write_import_family
from cronicl.core.store import load_tree

HEAD = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"

CENSUS = """\
0 @S1@ SOUR
1 TITL 1851 Census, Ockham, Surrey
1 AUTH Clerk
1 PUBL HO 107/1604
1 REPO @R1@
1 NOTE Seen 2026
1 OBJE
2 FILE sources/census.pdf
3 FORM pdf
0 @R1@ REPO
1 NAME The National Archives
"""

ADA = """\
0 @I1@ INDI
1 NAME Ada /Lovelace/
1 BIRT
2 DATE 10 DEC 1815
2 SOUR @S1@
3 PAGE folio 12
"""


def gedcom(*parts):
    return (HEAD + "".join(parts) + "0 TRLR\n").encode()


def run(tmp_path, *parts):
    data = gedcom(*parts)
    nodes, _ = parse_nodes(decode_gedcom(data))
    result = import_nodes(nodes)
    write_import_family(result, tmp_path, data, "in.ged")
    tree, issues = load_tree(tmp_path)
    return result, tree, issues


def test_source_with_page_and_media_becomes_a_source_and_citation(tmp_path):
    _, tree, issues = run(tmp_path, CENSUS, ADA)
    assert issues == []
    source = tree.sources["1851-census-ockham-surrey"]
    assert (source.title, source.author, source.publication, source.repository, source.note) == (
        "1851 Census, Ockham, Surrey", "Clerk", "HO 107/1604", "The National Archives", "Seen 2026")
    assert [f.file for f in source.files] == ["sources/census.pdf"]
    citation = tree.people["lovelace-ada"].birth.citations[0]
    assert (citation.source, citation.page) == ("1851-census-ockham-surrey", "folio 12")
    assert tree.people["lovelace-ada"].birth.extra["cite"] == ["1851 Census, Ockham, Surrey"]


def test_title_only_source_stays_plain_text(tmp_path):
    _, tree, _ = run(tmp_path, "0 @S1@ SOUR\n1 TITL Book\n", ADA.replace("3 PAGE folio 12\n", ""))
    assert tree.sources == {} and tree.schema_version == 3
    assert tree.people["lovelace-ada"].birth.extra["cite"] == ["Book"]
    assert not (tmp_path / "sources.yml").exists()


def test_title_only_but_the_pointer_has_a_page_is_a_source(tmp_path):
    _, tree, _ = run(tmp_path, "0 @S1@ SOUR\n1 TITL Book\n", ADA.replace("folio 12", "3"))
    assert list(tree.sources) == ["book"] and tree.people["lovelace-ada"].birth.citations[0].page == "3"
    assert tree.schema_version == 4


def test_same_title_twice_gives_distinct_ids_and_a_missing_title_uses_the_xref(tmp_path):
    people = (
        "0 @I1@ INDI\n1 NAME A /X/\n1 BIRT\n2 SOUR @S1@\n3 PAGE 1\n1 DEAT\n2 SOUR @S2@\n3 PAGE 2\n"
        "1 RESI\n2 SOUR @S3@\n3 PAGE 3\n"
    )
    _, tree, _ = run(tmp_path, "0 @S1@ SOUR\n1 TITL Parish Register\n0 @S2@ SOUR\n1 TITL Parish register\n0 @S3@ SOUR\n1 AUTH Nobody\n", people)
    assert sorted(tree.sources) == ["parish-register", "parish-register-2", "s3"]
    assert tree.sources["s3"].title is None and tree.sources["s3"].author == "Nobody"


def test_source_keeps_its_gedcom_xref_in_refs(tmp_path):
    _, tree, _ = run(tmp_path, CENSUS, ADA)
    assert tree.sources["1851-census-ockham-surrey"].gedcom_id == "S1"
    assert "refs: {gedcom: S1}" in (tmp_path / "sources.yml").read_text()


def test_obje_under_indi_fam_and_event_become_media(tmp_path):
    parts = (
        "0 @M1@ OBJE\n1 FILE https://example.org/ada\n1 TITL Page about Ada\n",
        "0 @I1@ INDI\n1 NAME Ada /Lovelace/\n1 OBJE @M1@\n1 OBJE\n2 FILE portraits/ada.jpg\n2 FORM jpeg\n2 TITL Portrait\n",
        "1 BIRT\n2 DATE 1815\n2 OBJE\n3 FILE scans/birth.jpg\n",
        "0 @I2@ INDI\n1 NAME Will /King/\n",
        "0 @F1@ FAM\n1 HUSB @I2@\n1 WIFE @I1@\n1 MARR\n2 DATE 1835\n2 OBJE\n3 FILE certs/marriage.pdf\n1 OBJE\n2 FILE wedding.jpg\n",
    )
    _, tree, issues = run(tmp_path, *parts)
    ada = tree.people["lovelace-ada"]
    assert [(m.url, m.file, m.title) for m in ada.media] == [
        ("https://example.org/ada", None, "Page about Ada"), (None, "portraits/ada.jpg", "Portrait")]
    assert [m.file for m in ada.birth.media] == ["scans/birth.jpg"]
    owner, other = sorted(("lovelace-ada", "king-will"))
    assert [m.file for m in tree.people[owner].couple_media[other]] == ["wedding.jpg"]
    assert [m.file for m in tree.people[owner].partnerships[0].media] == ["certs/marriage.pdf"]
    assert {i.code for i in issues} <= {"W-MEDIA-MISSING"}  # the files are not in media/, nothing else is wrong


def test_citation_leftovers_stay_with_the_person_with_the_new_id(tmp_path):
    ada = ADA + "3 QUAY 3\n"
    _, tree, _ = run(tmp_path, CENSUS, ada)
    extra = (tmp_path / "archive" / "gedcom-extra.yml").read_text()
    assert "SOUR @1851-census-ockham-surrey@" in extra and "QUAY 3" in extra and "@S1@" not in extra


def test_source_level_leftovers_go_to_the_sources_extra_file_keyed_by_source_id(tmp_path):
    # a person called Parish has the same id as the source: the two never share a file
    people = "0 @I1@ INDI\n1 NAME Parish //\n1 BIRT\n2 SOUR @S1@\n3 PAGE 1\n"
    _, tree, _ = run(tmp_path, "0 @S1@ SOUR\n1 TITL Parish\n1 DATA\n2 EVEN BIRT\n", people)
    assert "parish" in tree.sources and "parish" in tree.people
    lines = (tmp_path / "archive" / "gedcom-extra-sources.yml").read_text().splitlines()
    assert lines[1].startswith("parish:") and any("DATA" in line for line in lines) and any("EVEN BIRT" in line for line in lines)
    assert not (tmp_path / "archive" / "gedcom-extra.yml").exists()


def test_import_sets_schema_version_4_only_when_sources_or_media_exist(tmp_path):
    _, tree, _ = run(tmp_path, "0 @I1@ INDI\n1 NAME A /B/\n")
    assert tree.schema_version == 3
    other = tmp_path / "a"
    other.mkdir()
    _, tree, issues = run(other, "0 @I1@ INDI\n1 NAME A /B/\n1 OBJE\n2 FILE x.jpg\n")
    assert tree.schema_version == 4 and not [i for i in issues if i.code == "E-NEEDS-SCHEMA-4"]
    third = tmp_path / "b"
    third.mkdir()
    (third / "site.yml").write_text("# my site\ntitle: Mine\nschema_version: 3\n")
    _, tree, _ = run(third, CENSUS, ADA)
    assert tree.schema_version == 4 and (third / "site.yml").read_text() == "# my site\ntitle: Mine\nschema_version: 4\n"


def test_an_existing_site_yml_without_a_version_gets_one(tmp_path):
    (tmp_path / "site.yml").write_text("title: Mine\n")
    _, tree, _ = run(tmp_path, CENSUS, ADA)
    assert (tmp_path / "site.yml").read_text() == "title: Mine\nschema_version: 4\n" and tree.schema_version == 4


def test_import_refuses_when_sources_yml_has_sources(tmp_path):
    (tmp_path / "sources.yml").write_text("old:\n  title: Old\n")
    (tmp_path / "site.yml").write_text("schema_version: 4\n")
    data = gedcom(CENSUS, ADA)
    nodes, _ = parse_nodes(decode_gedcom(data))
    with pytest.raises(ImportRefused, match="sources.yml"):
        write_import_family(import_nodes(nodes), tmp_path, data, "in.ged")
    assert not (tmp_path / "family.yml").exists()


def test_the_imported_folder_checks_clean_apart_from_missing_files(tmp_path):
    _, tree, issues = run(tmp_path, CENSUS, ADA)
    assert [i.code for i in check_all(tree, issues)] == ["W-MEDIA-MISSING"]


def test_unused_sources_are_skipped_and_counted(tmp_path):
    result, tree, _ = run(tmp_path, CENSUS, "0 @I1@ INDI\n1 NAME A /B/\n")
    assert tree.sources == {} and (result.skipped["SOUR"], result.skipped["REPO"]) == (1, 1)


@pytest.mark.parametrize("existing", ["a: [unclosed\n", "Bad Id:\n  title: precious\n"])
def test_import_refuses_an_unreadable_or_rejected_sources_yml(tmp_path, existing):
    (tmp_path / "sources.yml").write_text(existing)
    data = gedcom(CENSUS, ADA)
    nodes, _ = parse_nodes(decode_gedcom(data))
    with pytest.raises(ImportRefused, match="sources.yml"):
        write_import_family(import_nodes(nodes), tmp_path, data, "in.ged")
    assert (tmp_path / "sources.yml").read_text() == existing


def test_the_schema_version_edit_keeps_a_comment_and_the_line_endings(tmp_path):
    (tmp_path / "site.yml").write_bytes(b"title: Mine\r\nschema_version: 3 # old\r\n")
    run(tmp_path, CENSUS, ADA)
    assert (tmp_path / "site.yml").read_bytes() == b"title: Mine\r\nschema_version: 4 # old\r\n"


def test_a_newer_schema_version_is_left_alone(tmp_path):
    (tmp_path / "site.yml").write_text("schema_version: 5\n")
    run(tmp_path, CENSUS, ADA)
    assert (tmp_path / "site.yml").read_text() == "schema_version: 5\n"


def test_import_refuses_a_sources_yml_whose_entry_was_rejected(tmp_path):
    (tmp_path / "sources.yml").write_text("census: [my notes about the census]\n")
    data = gedcom(CENSUS, ADA)
    nodes, _ = parse_nodes(decode_gedcom(data))
    with pytest.raises(ImportRefused, match="sources.yml"):
        write_import_family(import_nodes(nodes), tmp_path, data, "in.ged")
    assert (tmp_path / "sources.yml").read_text() == "census: [my notes about the census]\n"


COUPLE = (
    "0 @I1@ INDI\n1 NAME A /X/\n1 FAMS @F1@\n0 @I2@ INDI\n1 NAME B /Y/\n1 FAMS @F1@\n"
    "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 MARR\n2 DATE 1900\n"
    "1 DIV\n2 DATE 1910\n2 SOUR @S1@\n3 PAGE decree 4\n2 OBJE\n3 FILE scans/decree.jpg\n"
    "0 @S1@ SOUR\n1 TITL Decree\n1 AUTH Court\n"
)


def test_a_divorce_keeps_its_own_citation_and_media(tmp_path):
    _, tree, _ = run(tmp_path, COUPLE)
    ended = tree.people["x-a"].partnerships[0]
    assert ended.end == "1910" and not ended.citations and not ended.media
    assert [(c.source, c.page) for c in ended.end_citations] == [("decree", "decree 4")]
    assert [m.file for m in ended.end_media] == ["scans/decree.jpg"]
    assert (tmp_path / "archive" / "gedcom-extra.yml").exists() is False


def test_a_divorce_citation_and_media_survive_export(tmp_path):
    from cronicl.core.gedcom_export import export_gedcom

    _, tree, _ = run(tmp_path, COUPLE)
    text, _ = export_gedcom(tree, include_living=True)
    lines = text.splitlines()
    at = lines.index("1 DIV")
    assert lines[at:at + 3] == ["1 DIV", "2 DATE 1910", "2 SOUR @S1@"] and "3 PAGE decree 4" in lines[at:]
    assert any(line.endswith("scans/decree.jpg") for line in lines[at:])
    assert "1 MARR" in lines and lines[lines.index("1 MARR") + 1] == "2 DATE 1900"


def test_media_only_on_a_divorce_still_sets_schema_version_4(tmp_path):
    (tmp_path / "site.yml").write_text("schema_version: 3\n")
    ged = COUPLE.replace("2 SOUR @S1@\n3 PAGE decree 4\n", "").replace("scans/decree.jpg", "https://example.org/d.jpg")
    _, tree, issues = run(tmp_path, ged)
    assert tree.schema_version == 4 and not [i for i in issues if i.code == "E-NEEDS-SCHEMA-4"]


def test_a_divorce_after_a_separation_keeps_only_its_own_evidence(tmp_path):
    from cronicl.core.family import read_family_texts

    text = (
        "a: {name: {given: A}}\nb: {name: {given: B}}\na + b:\n  events:\n    - {type: marriage, date: 1920}\n"
        "    - {type: separation, date: 1925, cite: Court book, media: [s.jpg]}\n"
        "    - {type: divorce, date: 1930, cite: Court book, media: [d.jpg]}\n"
    )
    people, _ = read_family_texts({"family.yml": text}, tmp_path, {})
    ended = next(p for person in people for p in person.partnerships)
    assert [c.text for c in ended.end_citations] == ["Court book"] and [m.file for m in ended.end_media] == ["d.jpg"]
