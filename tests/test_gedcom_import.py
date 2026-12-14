import random

import pytest

from cronicl.core.gedcom import (
    ImportRefused,
    decode_gedcom,
    import_nodes,
    parse_nodes,
    write_import_family,
)
from cronicl.core.model import Partnership
from cronicl.core.relations import build_relations
from cronicl.core.store import load_tree


def load_result(path):
    data = path.read_bytes()
    nodes, _ = parse_nodes(decode_gedcom(data))
    return import_nodes(nodes), data


def by_gedcom_id(items):
    return {item.gedcom_id: item for item in items}


def from_text(text):
    nodes, _ = parse_nodes(text)
    return import_nodes(nodes)


def test_ids_are_slugged_and_collisions_numbered(sample_ged):
    result, _ = load_result(sample_ged)
    assert {p.gedcom_id: p.id for p in result.people} == {
        "I1": "smith-bob",
        "I2": "jones-jane",
        "I3": "smith-amy",
        "I4": "smith-tom",
        "I5": "smith-john",
        "I6": "brown-mary",
        "I7": "smith-bob-2",
        "I8": "unknown-i8",
    }
    assert result.families == 2


def test_person_fields_are_mapped(sample_ged):
    result, _ = load_result(sample_ged)
    people = by_gedcom_id(result.people)
    bob = people["I1"]
    assert (bob.given, bob.surname, bob.sex) == ("Bob", "Smith", "M")
    assert bob.birth.date == "1950-03-12" and bob.birth.place == "Vancouver, BC"
    assert bob.death.date == "2020-07-01" and bob.death.place == "Burnaby, BC"
    assert bob.parents == ["smith-john", "brown-mary"]
    assert bob.body == "Bob was a teacher\nwho loved the sea."
    occupation = [e for e in bob.events if e.type == "occupation"]
    assert [(e.value, e.date) for e in occupation] == [("Teacher", "BET 1975 AND 1990")]
    assert bob.gedcom_extra is None
    assert people["I2"].birth.date == "ABT 1952"
    assert people["I3"].death is not None and people["I3"].death.is_empty()
    assert people["I3"].parents == ["smith-bob", "jones-jane"]
    assert people["I4"].parents == ["smith-bob", "jones-jane"]


def test_marriage_goes_on_the_partner_with_the_smallest_id(sample_ged):
    result, _ = load_result(sample_ged)
    people = by_gedcom_id(result.people)
    assert people["I2"].partnerships == [
        Partnership("smith-bob", type="marriage", start="1975-06-20", place="Surrey, BC")
    ]
    assert people["I1"].partnerships == []
    assert people["I1"].spouse == [] and people["I2"].spouse == []


def test_skipped_records_are_counted_and_no_errors(sample_ged):
    result, _ = load_result(sample_ged)
    assert result.skipped == {"HEAD": 1, "TRLR": 1}
    assert [i for i in result.issues if i.severity == "error"] == []


def test_import_is_independent_of_record_order(sample_ged):
    nodes, _ = parse_nodes(decode_gedcom(sample_ged.read_bytes()))
    expected = {p.gedcom_id: (p.id, p.parents) for p in import_nodes(nodes).people}
    shuffled = list(nodes)
    random.Random(7).shuffle(shuffled)
    assert {p.gedcom_id: (p.id, p.parents) for p in import_nodes(shuffled).people} == expected


def test_unparsable_dates_are_kept_and_warned():
    result = from_text("0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 DATE 32 MAR 1950\n0 TRLR\n")
    assert result.people[0].birth.date == "32 MAR 1950"
    assert [i.code for i in result.issues] == ["W-DATE-UNPARSED"]


def test_chil_without_famc_sets_parents_and_warns():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /X/\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n0 TRLR\n"
    )
    child = by_gedcom_id(result.people)["I2"]
    assert child.parents == [by_gedcom_id(result.people)["I1"].id]
    assert "W-CHIL-WITHOUT-FAMC" in [i.code for i in result.issues]


FAM_HEAD = "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n"


def owner_of(text):
    return by_gedcom_id(from_text(text).people)["I1"]


def test_childless_family_with_only_a_divorce_is_a_marriage_that_ended():
    owner = owner_of(FAM_HEAD + "1 DIV Y\n0 TRLR\n")
    assert owner.id == "x-a"
    assert owner.partnerships == [Partnership("y-b", type="marriage", end="unknown", end_reason="divorce")]
    assert owner.spouse == []
    assert not owner.gedcom_extra


def test_div_date_becomes_end_on_the_marriage_partnership():
    owner = owner_of(
        FAM_HEAD + "1 MARR\n2 DATE 1 JAN 1950\n2 PLAC Reno\n1 DIV\n2 DATE 5 MAR 1960\n0 TRLR\n"
    )
    assert owner.partnerships == [
        Partnership("y-b", type="marriage", start="1950-01-01", end="1960-03-05", end_reason="divorce", place="Reno")
    ]
    assert owner.spouse == []


def test_div_without_a_date_is_an_unknown_end_and_keeps_other_lines():
    owner = owner_of(FAM_HEAD + "1 DIV Y\n2 PLAC Elko\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="marriage", end="unknown", end_reason="divorce")]
    assert "2 PLAC Elko" in owner.gedcom_extra


def test_div_n_is_not_a_divorce():
    owner = owner_of(FAM_HEAD + "1 DIV N\n0 TRLR\n")
    assert owner.partnerships == []
    assert owner.spouse == ["y-b"]
    assert "1 DIV N" in owner.gedcom_extra


def test_annulment_and_engagement():
    annulled = owner_of(FAM_HEAD + "1 MARR\n2 DATE 1950\n1 ANUL\n2 DATE 1951\n0 TRLR\n")
    assert annulled.partnerships == [
        Partnership("y-b", type="marriage", start="1950", end="1951", end_reason="annulment")
    ]
    engaged = owner_of(FAM_HEAD + "1 ENGA\n2 DATE 1949\n0 TRLR\n")
    assert engaged.partnerships == [Partnership("y-b", type="engagement", start="1949")]


def test_enga_next_to_marr_is_the_engagement_before_that_marriage():
    owner = owner_of(FAM_HEAD + "1 MARR\n2 DATE 1950\n1 ENGA\n2 DATE 1949\n0 TRLR\n")
    assert [(p.type, p.start) for p in owner.partnerships] == [("engagement", "1949"), ("marriage", "1950")]
    assert "ENGA" not in (owner.gedcom_extra or "")


def test_bare_marr_invents_nothing_but_marr_y_is_a_marriage():
    bare = owner_of(FAM_HEAD + "1 MARR\n0 TRLR\n")
    assert bare.partnerships == [] and bare.spouse == ["y-b"]
    asserted = owner_of(FAM_HEAD + "1 MARR Y\n0 TRLR\n")
    assert asserted.partnerships == [Partnership("y-b", type="marriage")]


def test_marriage_data_with_one_partner_is_preserved_as_extra():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /X/\n0 @F1@ FAM\n1 HUSB @I1@\n1 MARR\n2 DATE 1900\n0 TRLR\n"
    )
    person = result.people[0]
    assert person.partnerships == []
    assert "1 MARR" in person.gedcom_extra and "2 DATE 1900" in person.gedcom_extra


def test_second_famc_goes_to_extra():
    result = from_text(
        "0 @I0@ INDI\n1 NAME P /Q/\n0 @I9@ INDI\n1 NAME R /S/\n"
        "0 @I1@ INDI\n1 NAME A /X/\n1 FAMC @F1@\n1 FAMC @F2@\n"
        "0 @F1@ FAM\n1 HUSB @I0@\n1 CHIL @I1@\n0 @F2@ FAM\n1 HUSB @I9@\n1 CHIL @I1@\n0 TRLR\n"
    )
    person = by_gedcom_id(result.people)["I1"]
    assert person.parents == [by_gedcom_id(result.people)["I0"].id]
    assert "1 FAMC @F2@" in person.gedcom_extra


@pytest.mark.parametrize(
    "name,given,surname",
    [
        ("Mary /de la Cruz/", "Mary", "de la Cruz"),
        ("/Smith/", None, "Smith"),
        ("Madonna", "Madonna", None),
        ("John /Smith/ Jr", "John Jr", "Smith"),
    ],
)
def test_name_shapes(name, given, surname):
    person = from_text(f"0 @I1@ INDI\n1 NAME {name}\n0 TRLR\n").people[0]
    assert (person.given, person.surname) == (given, surname)


def test_write_import_creates_the_family_file_and_archive(tmp_path, sample_ged):
    result, data = load_result(sample_ged)
    summary = write_import_family(result, tmp_path, data, "sample.ged")
    assert summary["people"] == 8 and summary["families"] == 2
    assert (tmp_path / "family.yml").exists() and not (tmp_path / "people").exists()
    assert summary["archive"].endswith(".ged")
    tree, issues = load_tree(tmp_path)
    rel = build_relations(tree)
    assert rel.kids["jones-jane+smith-bob"] == ["smith-amy", "smith-tom"]
    assert rel.couples["jones-jane+smith-bob"].partnerships[0].start == "1975-06-20"
    assert [i for i in issues + rel.issues if i.severity == "error"] == []


def test_write_import_refuses_when_the_family_already_has_people(tmp_path, sample_ged):
    result, data = load_result(sample_ged)
    write_import_family(result, tmp_path, data, "sample.ged")
    with pytest.raises(ImportRefused):
        write_import_family(result, tmp_path, data, "sample.ged")


def test_engagement_next_to_a_divorce_without_marriage_is_not_lost():
    owner = owner_of(FAM_HEAD + "1 ENGA\n2 DATE 1949\n2 PLAC Paris\n1 DIV\n2 DATE 1960\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="marriage", end="1960", end_reason="divorce")]
    assert "1 ENGA" in owner.gedcom_extra
    assert "2 DATE 1949" in owner.gedcom_extra and "2 PLAC Paris" in owner.gedcom_extra


def test_bare_or_note_only_div_asserts_nothing():
    for body in ("1 DIV\n", "1 DIV\n2 NOTE maybe\n"):
        owner = owner_of(FAM_HEAD + body + "0 TRLR\n")
        assert owner.partnerships == [], body
        assert owner.spouse == ["y-b"], body
        assert "1 DIV" in owner.gedcom_extra, body


def test_a_real_divorce_after_div_n_is_still_mapped():
    owner = owner_of(FAM_HEAD + "1 DIV N\n1 DIV\n2 DATE 1960\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="marriage", end="1960", end_reason="divorce")]
    assert "1 DIV N" in owner.gedcom_extra


def test_n_payload_wins_over_a_date_child():
    owner = owner_of(FAM_HEAD + "1 DIV N\n2 DATE 1960\n0 TRLR\n")
    assert owner.partnerships == []
    assert "1 DIV N" in owner.gedcom_extra


GED_EVENTS = """0 HEAD
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Ann /Dunn/
1 OCCU Carpenter
1 IMMI
2 DATE APR 1952
2 PLAC Halifax
1 BURI
2 DATE 1991
1 RESI
2 DATE 1960
1 RESI
2 DATE 1970
1 FACT Left-handed
0 TRLR
"""


def test_individual_events_are_imported():
    result = from_text(GED_EVENTS)
    ann = next(p for p in result.people if p.given == "Ann")
    assert [(e.type, e.date, e.place, e.value) for e in ann.events] == [
        ("occupation", None, None, "Carpenter"), ("immigration", "1952-04", "Halifax", None),
        ("burial", "1991", None, None), ("residence", "1960", None, None), ("residence", "1970", None, None)]
    assert "FACT Left-handed" in (ann.gedcom_extra or "") and "OCCU" not in (ann.gedcom_extra or "")


def test_text_on_an_event_line_is_kept_as_a_note():
    result = from_text("0 HEAD\n0 @I1@ INDI\n1 NAME Ann /Dunn/\n1 RESI Marital status: married\n2 DATE 1960\n1 IMMI Y\n1 CENS\n0 TRLR\n")
    ann = next(p for p in result.people if p.given == "Ann")
    assert [(e.type, e.note) for e in ann.events] == [("residence", "Marital status: married"), ("immigration", None), ("census", None)]


# Sources, notes under facts, and the name parts the exporter writes -------------------------------------------


def _import(text):
    from cronicl.core.gedcom import import_nodes, parse_nodes

    nodes, _ = parse_nodes(text)
    return import_nodes(nodes)


def test_a_source_pointer_under_a_fact_becomes_its_cite_from_the_title():
    result = _import(
        "0 @S1@ SOUR\n1 TITL Parish register, St Mary\n0 @I1@ INDI\n1 NAME A /B/\n"
        "1 BIRT\n2 DATE 1900\n2 SOUR @S1@\n2 NOTE born at dawn\n"
        "1 OCCU Baker\n2 SOUR @S1@\n2 SOUR Census 1911\n0 TRLR\n"
    )
    person = result.people[0]
    assert person.birth.extra["cite"] == ["Parish register, St Mary"] and person.birth.extra["note"] == "born at dawn"
    assert person.events[0].cite == ["Parish register, St Mary", "Census 1911"]
    assert "SOUR" not in (person.gedcom_extra or "") and result.skipped.get("SOUR", 0) == 0


def test_a_pointer_to_a_missing_source_stays_in_the_leftovers():
    person = _import("0 @I1@ INDI\n1 NAME A /B/\n1 BIRT\n2 DATE 1900\n2 SOUR @S9@\n0 TRLR\n").people[0]
    assert "2 SOUR @S9@" in person.gedcom_extra and "cite" not in (person.birth.extra or {})


def test_a_source_falls_back_to_abbr_then_text():
    person = _import(
        "0 @S1@ SOUR\n1 ABBR Short\n0 @S2@ SOUR\n1 TEXT Full text\n0 @I1@ INDI\n1 NAME A /B/\n"
        "1 BIRT\n2 SOUR @S1@\n2 SOUR @S2@\n0 TRLR\n"
    ).people[0]
    assert person.birth.extra["cite"] == ["Short", "Full text"]


def test_a_family_event_keeps_its_source_and_note():
    result = _import(
        "0 @S1@ SOUR\n1 TITL Marriage bond\n0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 MARR\n2 DATE 1930\n2 SOUR @S1@\n2 NOTE in the rain\n0 TRLR\n"
    )
    owner = next(p for p in result.people if p.partnerships)
    assert owner.partnerships[0].cite == ["Marriage bond"] and owner.partnerships[0].note == "in the rain"


def test_name_parts_and_other_names_are_read():
    person = _import(
        "0 @I1@ INDI\n1 NAME Augusta Ada /Byron/\n2 GIVN Augusta Ada\n2 SURN Byron\n2 NPFX Lady\n2 NSFX Jr\n2 NICK Ada\n"
        "1 NAME Ada /Lovelace/\n2 TYPE aka\n1 NAME Countess /Lovelace/\n2 TYPE married\n0 TRLR\n"
    ).people[0]
    assert (person.prefix, person.suffix, person.nickname) == ("Lady", "Jr", "Ada")
    assert person.also == ["Ada Lovelace", "Countess Lovelace"]
    assert person.given == "Augusta Ada" and person.surname == "Byron"


def test_doubled_at_signs_in_text_are_one_at_sign():
    person = _import("0 @I1@ INDI\n1 NAME A /B/\n1 NOTE mail me@@example.org\n0 TRLR\n").people[0]
    assert person.body == "mail me@example.org"


# Duplicate references, extra partners and unsafe targets (#36) -------------------------------------------------


def test_a_second_indi_with_the_same_reference_is_set_aside_with_a_warning():
    result = from_text(
        "0 @I1@ INDI\n1 NAME First /X/\n1 FAMC @F1@\n0 @I1@ INDI\n1 NAME Second /X/\n"
        "0 @I2@ INDI\n1 NAME Dad /X/\n0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I1@\n0 TRLR\n"
    )
    assert sorted(p.given for p in result.people) == ["Dad", "First"]
    assert [p.gedcom_id for p in result.people].count("I1") == 1
    first = by_gedcom_id(result.people)["I1"]
    assert first.parents == [by_gedcom_id(result.people)["I2"].id]
    assert [i.code for i in result.issues].count("W-GEDCOM-DUPLICATE-XREF") == 1
    assert result.skipped.get("INDI") == 1


def test_a_second_fam_with_the_same_reference_is_set_aside_with_a_warning():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @I3@ INDI\n1 NAME C /Z/\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 MARR\n2 DATE 1950\n"
        "0 @F1@ FAM\n1 HUSB @I3@\n1 WIFE @I2@\n1 MARR\n2 DATE 1960\n0 TRLR\n"
    )
    marriages = [(p.gedcom_id, q.with_id, q.start) for p in result.people for q in p.partnerships]
    assert marriages == [("I1", "y-b", "1950")]
    assert "W-GEDCOM-DUPLICATE-XREF" in [i.code for i in result.issues]
    assert result.families == 1 and result.skipped.get("FAM") == 1


def test_only_the_first_husb_and_wife_are_the_couple_and_the_rest_are_set_aside():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @I3@ INDI\n1 NAME C /Z/\n0 @I4@ INDI\n1 NAME K /X/\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 HUSB @I3@\n1 WIFE @I2@\n1 MARR\n2 DATE 1950\n1 CHIL @I4@\n0 TRLR\n"
    )
    people = by_gedcom_id(result.people)
    assert people["I4"].parents == ["x-a", "y-b"]
    couples = [(p.id, q.with_id) for p in result.people for q in p.partnerships]
    assert couples == [("x-a", "y-b")]
    assert "1 HUSB @I3@" in (people["I1"].gedcom_extra or "")
    assert "W-GEDCOM-EXTRA-PARTNER" in [i.code for i in result.issues]


def test_a_child_listed_in_two_families_without_famc_is_linked_to_the_first():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /X/\n0 @I2@ INDI\n1 NAME B /Y/\n0 @I3@ INDI\n1 NAME K /X/\n"
        "0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I3@\n0 @F2@ FAM\n1 WIFE @I2@\n1 CHIL @I3@\n0 TRLR\n"
    )
    assert by_gedcom_id(result.people)["I3"].parents == ["x-a"]
    conflicts = [i for i in result.issues if i.code == "W-CHIL-CONFLICT"]
    assert len(conflicts) == 1 and "F2" in conflicts[0].message and "F1" in conflicts[0].message


def test_write_import_refuses_a_family_file_that_does_not_parse(tmp_path, sample_ged):
    result, data = load_result(sample_ged)
    broken = "smith-bob:\n  name: {given: Bob\n"
    (tmp_path / "family.yml").write_text(broken, encoding="utf-8")
    with pytest.raises(ImportRefused, match="family.yml"):
        write_import_family(result, tmp_path, data, "sample.ged")
    assert (tmp_path / "family.yml").read_text(encoding="utf-8") == broken


def test_a_stale_set_aside_file_is_removed_by_an_import_with_nothing_set_aside(tmp_path):
    (tmp_path / "archive").mkdir()
    stale = tmp_path / "archive" / "gedcom-extra.yml"
    stale.write_text("b-a: |\n  1 _OLD x\n", encoding="utf-8")
    text = "0 HEAD\n0 @I1@ INDI\n1 NAME A /B/\n0 TRLR\n"
    write_import_family(from_text(text), tmp_path, text.encode(), "x.ged")
    assert not stale.exists()


# Events, notes and dates that used to be lost (#37) --------------------------------------------------------------


def test_a_burial_with_a_date_cronicl_cannot_read_keeps_it_as_text_like_a_birth():
    result = from_text("0 @I1@ INDI\n1 NAME A /B/\n1 BURI\n2 DATE 32 MAR 1950\n2 PLAC Leeds\n1 CHR\n2 DATE Spring 1890\n0 TRLR\n")
    person = result.people[0]
    assert [(e.type, e.date, e.place) for e in person.events] == [("burial", "32 MAR 1950", "Leeds"), ("christening", "Spring 1890", None)]
    assert not person.gedcom_extra
    assert [i.code for i in result.issues] == ["W-DATE-UNPARSED", "W-DATE-UNPARSED"]


def test_an_even_with_a_type_is_a_person_event():
    person = owner_of(
        "0 @I1@ INDI\n1 NAME A /X/\n1 EVEN Earl\n2 TYPE title\n2 DATE 1900\n"
        "1 EVEN\n2 TYPE pilgrimage\n2 DATE ABT 1840\n2 PLAC Rome\n2 NOTE On foot\n2 AGE 30\n0 TRLR\n"
    )
    assert [(e.type, e.date, e.place, e.value, e.note) for e in person.events] == [
        ("title", "1900", None, "Earl", None), ("pilgrimage", "ABT 1840", "Rome", None, "On foot"),
    ]
    assert person.gedcom_extra == "1 _EVEN\n2 TYPE pilgrimage\n2 AGE 30"  # the unmapped line keeps its event's type


def test_couple_evens_begin_and_end_partnerships():
    owner = owner_of(FAM_HEAD + "1 EVEN\n2 TYPE civil-union\n2 DATE 2005\n2 PLAC Leeds\n1 EVEN\n2 TYPE separation\n2 DATE 2010\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="civil-union", start="2005", place="Leeds", end="2010", end_reason="separation")]
    assert not owner.gedcom_extra
    owner = owner_of(FAM_HEAD + "1 EVEN\n2 TYPE partnership\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="partnership")]
    owner = owner_of(FAM_HEAD + "1 EVEN\n2 TYPE Marriage\n2 DATE 1950\n1 EVEN\n2 TYPE Divorce\n2 DATE 1960\n0 TRLR\n")
    assert owner.partnerships == [Partnership("y-b", type="marriage", start="1950", end="1960", end_reason="divorce")]
    owner = owner_of(FAM_HEAD + "1 EVEN\n2 TYPE Divorce\n2 NOTE never divorced\n0 TRLR\n")  # a TYPE alone does not say it happened
    assert owner.partnerships == [] and "2 TYPE Divorce" in owner.gedcom_extra
    owner = owner_of(FAM_HEAD + "1 EVEN\n2 TYPE residence\n2 DATE 1905\n0 TRLR\n")  # not a partnership: set aside as before
    assert owner.partnerships == [] and "2 TYPE residence" in owner.gedcom_extra


def test_shared_note_records_are_resolved():
    result = from_text(
        "0 @I1@ INDI\n1 NAME A /B/\n1 NOTE @N1@\n1 BIRT\n2 DATE 1900\n2 NOTE @N2@\n"
        "0 @N1@ NOTE A long life\n1 CONT by the sea.\n0 @N2@ NOTE At home\n0 @N3@ NOTE Unused\n0 TRLR\n"
    )
    person = result.people[0]
    assert person.body == "A long life\nby the sea."
    assert person.birth.extra["note"] == "At home"
    assert not person.gedcom_extra and result.skipped.get("NOTE") == 1


def test_an_escaped_at_sign_note_is_text_not_a_pointer():
    person = owner_of("0 @I1@ INDI\n1 NAME A /X/\n1 NOTE @@home@@\n1 BIRT\n2 DATE 1900\n2 NOTE @@work@@\n0 TRLR\n")
    assert person.body == "@home@" and person.birth.extra["note"] == "@work@"


def test_an_interpreted_date_keeps_its_phrase_as_a_note():
    person = owner_of("0 @I1@ INDI\n1 NAME A /X/\n1 BIRT\n2 DATE INT 1850 (eighteen fifty)\n0 TRLR\n")
    assert person.birth.date == "1850" and person.birth.extra["note"] == "Date as recorded: eighteen fifty"


def test_a_julian_date_is_kept_as_text_and_warned():
    result = from_text("0 @I1@ INDI\n1 NAME A /X/\n1 BIRT\n2 DATE @#DJULIAN@ 12 FEB 1700\n0 TRLR\n")
    assert result.people[0].birth.date == "@#DJULIAN@ 12 FEB 1700"
    [issue] = result.issues
    assert issue.code == "W-DATE-UNPARSED" and "calendar" in issue.message
