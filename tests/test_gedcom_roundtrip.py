"""Import, export and import again must neither lose nor invent anything (code review of PR #55)."""
import pytest

from cronicl.cli import main
from cronicl.core.store import load_tree

HEAD = "0 HEAD\n1 CHAR UTF-8\n"
PERSON = "0 @I1@ INDI\n1 NAME Pat /Pilgrim/\n"


def trip(tmp_path, ged_text, trips=3, encoding="utf-8"):
    """Run the file through `trips` import/export cycles in fresh folders; return the tree of each cycle."""
    trees = []
    text = ged_text
    for n in range(trips):
        folder = tmp_path / f"t{n}"
        folder.mkdir()
        source = folder / "in.ged"
        source.write_bytes(text.encode(encoding) if n == 0 else text.encode("utf-8"))
        assert main(["import-gedcom", str(source), "--dir", str(folder), "--apply"]) == 0
        trees.append(load_tree(folder)[0])
        out = folder / "out.ged"
        assert main(["export-gedcom", "--dir", str(folder), "--out", str(out), "--include-living"]) in (0, 1)
        text = out.read_text(encoding="utf-8")
    return trees


def events(tree):
    return [sorted((e.type, str(e.date), e.place) for e in p.events) for p in tree.people.values()]


@pytest.mark.parametrize("leftover", ["2 AGE 30", "2 SOUR @S1@\n3 PAGE 4", "2 PLAC Rome\n3 MAP\n4 LATI N41.9\n4 LONG E12.5", "2 TIME 10:00"])
def test_a_typed_even_with_a_line_that_is_set_aside_is_not_duplicated(tmp_path, leftover):
    ged = HEAD + PERSON + "1 EVEN\n2 TYPE pilgrimage\n2 DATE 1840\n" + leftover + "\n0 @S1@ SOUR\n1 TITL Book\n0 TRLR\n"
    trees = trip(tmp_path, ged)
    counts = [sum(len(p.events) for p in t.people.values()) for t in trees]
    assert counts == [1, 1, 1]
    assert events(trees[1]) == events(trees[0])


def test_the_value_of_a_typed_even_for_a_known_event_survives_export(tmp_path):
    ged = HEAD + PERSON + "1 EVEN 12 High Street\n2 TYPE residence\n2 DATE 1900\n0 TRLR\n"
    trees = trip(tmp_path, ged, trips=2)
    values = [[e.value for e in t.people["pilgrim-pat"].events] for t in trees]
    assert values[0] == ["12 High Street"] and values[1] == values[0]


FAM = HEAD + "0 @I1@ INDI\n1 NAME A /X/\n1 FAMS @F1@\n0 @I2@ INDI\n1 NAME B /Y/\n1 FAMS @F1@\n0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"


def partnerships(tree):
    return sorted((str(p.type), str(p.start), str(p.end), str(p.end_reason)) for person in tree.people.values() for p in person.partnerships)


def test_an_ended_engagement_keeps_its_dates(tmp_path):
    ged = FAM + "1 ENGA\n2 DATE 1990\n1 EVEN\n2 TYPE separation\n2 DATE 2000\n0 TRLR\n"
    trees = trip(tmp_path, ged)
    assert partnerships(trees[0]) == partnerships(trees[1]) == partnerships(trees[2])
    assert any("engagement" in row[0] and "1990" in row[1] for row in partnerships(trees[0]))


def test_a_broken_engagement_then_marriage_does_not_grow_partnerships(tmp_path):
    ged = FAM + "1 ENGA\n2 DATE 1980\n1 EVEN\n2 TYPE separation\n2 DATE 1981\n1 MARR\n2 DATE 1990\n0 TRLR\n"
    trees = trip(tmp_path, ged, trips=4)
    counts = [len(partnerships(t)) for t in trees]
    assert counts[1:] == [counts[0]] * 3, counts


def test_iso_8859_15_is_decoded_as_iso_8859_15(tmp_path):
    ged = "0 HEAD\n1 CHAR ISO-8859-15\n0 @I1@ INDI\n1 NAME Žofie /Šimunek/\n1 NOTE 5 €, Œuvre\n0 TRLR\n"
    trees = trip(tmp_path, ged, trips=1, encoding="iso8859_15")
    person = next(iter(trees[0].people.values()))
    assert (person.given, person.surname) == ("Žofie", "Šimunek")
    assert "5 €, Œuvre" in (person.body or "")


def test_a_family_with_two_husbands_keeps_both_as_the_couple(tmp_path):
    ged = HEAD + "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @I3@ INDI\n1 NAME C /Z/\n1 FAMC @F1@\n" \
        "0 @F1@ FAM\n1 HUSB @I1@\n1 HUSB @I2@\n1 CHIL @I3@\n1 MARR\n2 DATE 2010\n0 TRLR\n"
    trees = trip(tmp_path, ged, trips=2)
    for tree in trees:
        assert sorted(tree.people["z-c"].parents) == ["x-a", "y-b"]
        assert partnerships(tree) == [("marriage", "2010", "None", "None")]


def test_two_husbands_and_a_wife_is_still_one_couple(tmp_path):
    ged = HEAD + "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @I3@ INDI\n1 NAME C /Z/\n" \
        "0 @F1@ FAM\n1 HUSB @I1@\n1 HUSB @I2@\n1 WIFE @I3@\n1 MARR\n2 DATE 2010\n0 @I4@ INDI\n1 NAME D /W/\n1 FAMC @F1@\n0 TRLR\n"
    for tree in trip(tmp_path, ged, trips=2):
        # the first husband and the wife are the couple, married in 2010; the second husband is nobody's partner or parent
        assert [(owner, p.with_id, p.type, p.start) for owner, person in tree.people.items() for p in person.partnerships] == [("x-a", "z-c", "marriage", "2010")]
        assert tree.people["w-d"].parents == ["x-a", "z-c"]
        assert not tree.people["y-b"].partnerships


def test_a_family_even_of_type_marriage_does_not_displace_the_real_marr(tmp_path):
    ged = FAM + "1 EVEN\n2 TYPE marriage\n2 NOTE banns read\n1 MARR\n2 DATE 1950\n2 PLAC York\n0 TRLR\n"
    tree = trip(tmp_path, ged, trips=2)[1]
    assert partnerships(tree) == [("marriage", "1950", "None", "None")]


def test_a_family_even_of_type_marriage_with_nothing_asserted_makes_no_marriage(tmp_path):
    ged = FAM + "1 EVEN\n2 TYPE marriage\n2 NOTE never married\n0 TRLR\n"
    tree = trip(tmp_path, ged, trips=1)[0]
    assert partnerships(tree) == []


@pytest.mark.parametrize("date", ["1750/49", "1900/99", "1750/60"])
def test_a_dual_year_whose_second_year_is_not_the_next_stays_text(date):
    from cronicl.core.dates import from_gedcom

    assert from_gedcom(date) == (date, False)


def test_a_real_dual_year_still_converts():
    from cronicl.core.dates import from_gedcom

    assert from_gedcom("12 MAR 1750/51") == ("1751-03-12", True)
    assert from_gedcom("1699/00") == ("1700", True)


def test_an_empty_file_is_refused_and_leaves_the_old_extra_alone(tmp_path):
    (tmp_path / "archive").mkdir()
    (tmp_path / "archive" / "gedcom-extra.yml").write_text("a: |\n  1 _X y\n", encoding="utf-8")
    ged = tmp_path / "e.ged"
    ged.write_bytes(b"")
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert main(["import-gedcom", str(ged), "--dir", str(tmp_path), "--apply"]) == 2
    assert (tmp_path / "archive" / "gedcom-extra.yml").exists()


def test_a_valid_file_with_no_people_is_accepted(tmp_path):
    ged = tmp_path / "e.ged"
    ged.write_text("0 HEAD\n1 CHAR UTF-8\n0 TRLR\n", encoding="utf-8")
    assert main(["init", "--dir", str(tmp_path)]) == 0
    assert main(["import-gedcom", str(ged), "--dir", str(tmp_path), "--apply"]) == 0


def test_an_old_extra_file_is_kept_as_a_backup_not_deleted(tmp_path, capsys):
    (tmp_path / "archive").mkdir()
    (tmp_path / "archive" / "gedcom-extra.yml").write_text("a: |\n  1 _X y\n", encoding="utf-8")
    ged = tmp_path / "p.ged"
    ged.write_text(HEAD + PERSON + "0 TRLR\n", encoding="utf-8")
    assert main(["init", "--dir", str(tmp_path)]) == 0
    capsys.readouterr()
    assert main(["import-gedcom", str(ged), "--dir", str(tmp_path), "--apply"]) == 0
    assert not (tmp_path / "archive" / "gedcom-extra.yml").exists()
    assert (tmp_path / "archive" / "gedcom-extra.yml.bak").read_text(encoding="utf-8") == "a: |\n  1 _X y\n"
    assert "gedcom-extra.yml.bak" in capsys.readouterr().out


RICH = """\
0 HEAD
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Ada /Lovelace/
1 OBJE
2 FILE portraits/ada.jpg
3 FORM jpeg
3 TITL Portrait
1 BIRT
2 DATE 10 DEC 1815
2 SOUR @S1@
3 PAGE folio 12
3 NOTE faint
3 QUAY 3
3 OBJE
4 FILE scans/birth.pdf
2 SOUR Plain register
1 RESI
2 SOUR @S2@
3 PAGE 4
0 @I2@ INDI
1 NAME Will /King/
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 MARR
2 DATE 1835
2 OBJE
3 FILE certs/marriage.pdf
1 OBJE
2 FILE https://example.org/wedding
0 @S1@ SOUR
1 TITL 1851 Census
1 AUTH Clerk
1 PUBL HO 107
1 REPO @R1@
1 NOTE Seen 2026
1 OBJE
2 FILE sources/census.pdf
1 DATA
2 EVEN BIRT
0 @S2@ SOUR
1 TITL Parish register
1 REPO @R1@
0 @R1@ REPO
1 NAME The National Archives
0 TRLR
"""


def shape(tree):
    """Everything about sources, citations and media that a trip must keep, by person."""

    def facts(ada):
        return [ada.birth, *ada.events]

    return {
        "sources": sorted((s.title, s.author, s.publication, s.repository, s.note, [f.file for f in s.files]) for s in tree.sources.values()),
        "cites": {
            pid: [[(c.text, c.source and tree.sources[c.source].title, c.page, c.note, [m.file for m in c.media]) for c in f.citations] for f in facts(p) if f]
            for pid, p in tree.people.items()
        },
        "media": {pid: ([(m.file, m.url, m.title) for m in p.media], {o: [m.file or m.url for m in refs] for o, refs in p.couple_media.items()},
                        [[m.file for m in f.media] for f in facts(p) if f] + [[m.file for m in e.media] for e in p.partnerships]) for pid, p in tree.people.items()},
    }


def test_sources_round_trip_without_loss(tmp_path):
    trees = trip(tmp_path, RICH)
    assert trees[0].schema_version == 4 and len(trees[0].sources) == 2
    assert shape(trees[1]) == shape(trees[0]) and shape(trees[2]) == shape(trees[0])
    census = next(s for s in trees[2].sources.values() if s.title == "1851 Census")
    assert census.repository == "The National Archives" and census.gedcom_id


def test_what_was_set_aside_of_a_source_survives_every_trip_and_of_a_citation_the_first(tmp_path):
    trip(tmp_path, RICH)
    for n in range(3):
        assert "EVEN BIRT" in (tmp_path / f"t{n}" / "archive" / "gedcom-extra-sources.yml").read_text()
    for n in range(2):  # a citation's lines are written back under the right SOUR; the next import keeps them as unmapped text
        assert "QUAY 3" in (tmp_path / f"t{n}" / "archive" / "gedcom-extra.yml").read_text()


def test_a_plain_text_cite_survives_a_round_trip_as_plain_text(tmp_path):
    trees = trip(tmp_path, HEAD + PERSON + "1 BIRT\n2 DATE 1900\n2 SOUR @S1@\n0 @S1@ SOUR\n1 TITL Parish book\n0 TRLR\n")
    for tree in trees:
        assert tree.sources == {} and tree.people["pilgrim-pat"].birth.extra["cite"] == ["Parish book"]


SOURCED = HEAD + "0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 SOUR @S1@\n3 PAGE 1\n{cite}0 @S1@ SOUR\n1 TITL T\n{source}{objects}0 TRLR\n"


def export_text(tmp_path, ged):
    from gedcom_check import problems

    folder = tmp_path / "x"
    folder.mkdir()
    (folder / "in.ged").write_text(ged, encoding="utf-8")
    assert main(["import-gedcom", str(folder / "in.ged"), "--dir", str(folder), "--apply"]) == 0
    out = folder / "out.ged"
    main(["export-gedcom", "--dir", str(folder), "--out", str(out), "--include-living"])
    text = out.read_text(encoding="utf-8")
    assert problems(text) == []
    return text, folder


def test_leftovers_of_an_object_record_stay_under_it_at_the_right_level(tmp_path):
    objects = "0 @O1@ OBJE\n1 FILE a.png\n2 _CROP 1\n1 NOTE keep me\n1 _FOO bar\n"
    text, _ = export_text(tmp_path, SOURCED.format(cite="3 OBJE @O1@\n", source="", objects=objects))
    lines = text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.endswith("OBJE") and line.startswith("3 _"))
    assert lines[at:at + 5] == ["3 _OBJE", "4 FILE a.png", "5 _CROP 1", "4 NOTE keep me", "4 _FOO bar"]
    assert text.count("FILE a.png") == 2  # once as the file, once kept with the lines that came with it


def test_children_of_an_object_pointer_are_set_aside(tmp_path):
    objects = "0 @O1@ OBJE\n1 FILE a.png\n"
    ged = SOURCED.format(cite="3 OBJE @O1@\n4 _PRIM Y\n", source="", objects=objects)
    text, folder = export_text(tmp_path, ged)
    assert "_PRIM Y" in text and "_PRIM Y" in (folder / "archive" / "gedcom-extra.yml").read_text()


def test_leftovers_of_a_source_level_object_stay_at_the_right_level(tmp_path):
    text, _ = export_text(tmp_path, SOURCED.format(cite="", source="1 OBJE @O1@\n", objects="0 @O1@ OBJE\n1 FILE a.png\n1 _FOO bar\n"))
    assert "\n1 _OBJE\n2 _FOO bar\n" in text


def test_a_dropped_extra_block_leaves_no_blank_line(tmp_path):
    text, _ = export_text(tmp_path, SOURCED.format(cite="", source="1 OBJE @NOPE@\n", objects=""))
    assert "" not in text.splitlines()


def test_a_second_repository_under_a_source_keeps_its_name(tmp_path):
    ged = SOURCED.format(cite="", source="1 REPO @R1@\n1 REPO @R2@\n", objects="0 @R1@ REPO\n1 NAME First\n0 @R2@ REPO\n1 NAME Second\n")
    text, folder = export_text(tmp_path, ged)
    assert "First" in text and "Second" in text
    assert load_tree(folder)[0].sources["t"].repository == "First"


def test_each_file_keeps_its_own_title(tmp_path):
    objects = "0 @O1@ OBJE\n1 TITL outer\n1 FILE a.png\n2 TITL inner\n1 FILE b.png\n"
    _, folder = export_text(tmp_path, SOURCED.format(cite="3 OBJE @O1@\n", source="", objects=objects))
    birth = load_tree(folder)[0].people["b-a"].birth.citations[0]
    assert [(m.file, m.title) for m in birth.media] == [("a.png", "inner"), ("b.png", "outer")]
