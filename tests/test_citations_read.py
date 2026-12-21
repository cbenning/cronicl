"""Structured citations and media in family.yml are read into the model; readers keep seeing display text."""
import pytest

from cronicl.core.store import load_tree

SOURCES = """\
census-1851-ockham:
  title: 1851 Census, Ockham, Surrey
death-cert-ada:
  title: Death certificate, Ada Lovelace
"""

FAMILY = """\
ada:
  name: {given: Ada, surname: Lovelace}
  birth:
    date: 1815-12-10
    cite:
      - {source: census-1851-ockham, page: folio 12, note: faint}
      - Parish register
    media: [scans/birth.jpg]
  death: {date: 1852-11-27, cite: {source: death-cert-ada, page: entry 214}}
  events:
    - {type: residence, place: Ockham, cite: {source: census-1851-ockham}, media: [{file: scans/house.jpg, title: House}]}
    - {type: occupation, value: Mathematician, cite: Letters}
  media:
    - https://example.org/ada
    - portraits/ada.jpg
bob:
  name: {given: Bob}
ada + bob:
  media: [wedding.jpg]
  events:
    - {type: marriage, date: 1835, cite: {source: census-1851-ockham, page: 3}, media: [certs/marriage.pdf]}
    - {type: residence, place: Ockham, cite: {source: death-cert-ada}}
"""


def load(tmp_path, write, family=FAMILY, sources=SOURCES):
    write(tmp_path, "family.yml", family)
    write(tmp_path, "sources.yml", sources)
    write(tmp_path, "site.yml", "schema_version: 4\n")
    tree, issues = load_tree(tmp_path)
    return tree, issues


def test_a_birth_citation_keeps_its_source_page_and_display_text(tmp_path, write):
    tree, issues = load(tmp_path, write)
    assert issues == []
    birth = tree.people["ada"].birth
    assert birth.extra["cite"] == ["1851 Census, Ockham, Surrey", "Parish register"]
    structured, plain = birth.citations
    assert (structured.source, structured.page, structured.note, structured.text) == ("census-1851-ockham", "folio 12", "faint", "1851 Census, Ockham, Surrey")
    assert (plain.source, plain.text) == (None, "Parish register")
    assert [m.file for m in birth.media] == ["scans/birth.jpg"]


def test_a_single_citation_mapping_on_a_death(tmp_path, write):
    death = load(tmp_path, write)[0].people["ada"].death
    assert death.extra["cite"] == ["Death certificate, Ada Lovelace"] and death.citations[0].page == "entry 214"


def test_events_carry_citations_and_media(tmp_path, write):
    residence, occupation = load(tmp_path, write)[0].people["ada"].events
    assert residence.cite == ["1851 Census, Ockham, Surrey"] and residence.citations[0].source == "census-1851-ockham"
    assert [(m.file, m.title) for m in residence.media] == [("scans/house.jpg", "House")]
    assert occupation.cite == ["Letters"] and occupation.citations[0].source is None


def test_person_and_couple_media(tmp_path, write):
    tree = load(tmp_path, write)[0]
    ada = tree.people["ada"]
    assert [(m.file, m.url) for m in ada.media] == [(None, "https://example.org/ada"), ("portraits/ada.jpg", None)]
    assert [m.file for m in ada.couple_media["bob"]] == ["wedding.jpg"]


def test_a_couple_event_carries_citations_and_media(tmp_path, write):
    marriage = load(tmp_path, write)[0].people["ada"].partnerships[0]
    assert marriage.cite == ["1851 Census, Ockham, Surrey"] and marriage.citations[0].page == "3"
    assert [m.file for m in marriage.media] == ["certs/marriage.pdf"]


@pytest.mark.parametrize("cite", ["{page: 3}", "{source: ''}", "{source: [a]}", "[[a]]", "{page: [3], source: census-1851-ockham}"])
def test_a_bad_citation_is_a_shape_error_and_reading_carries_on(tmp_path, write, cite):
    tree, issues = load(tmp_path, write, f"ada:\n  name: {{given: Ada}}\n  birth: {{date: 1900, cite: {cite}}}\n  death: 1950\n")
    assert [(i.code, i.line) for i in issues] == [("E-RECORD-SHAPE", 3)]
    assert tree.people["ada"].death is not None


def test_a_citation_of_an_unknown_source_shows_the_id(tmp_path, write):
    tree, issues = load(tmp_path, write, "ada:\n  birth: {date: 1900, cite: {source: ghost}}\n")
    assert issues == [] and tree.people["ada"].birth.extra["cite"] == ["ghost"]


def test_shape_errors_in_the_cite_of_an_unread_couple_event_type_are_still_reported(tmp_path, write):
    _, issues = load(tmp_path, write, "a: {name: {given: A}}\nb: {name: {given: B}}\na + b:\n  events:\n    - {type: census, cite: {page: 3}}\n")
    assert [(i.code, i.line) for i in issues] == [("E-RECORD-SHAPE", 5)]


def test_unknown_keys_in_a_citation_warn(tmp_path, write):
    _, issues = load(tmp_path, write, "a:\n  birth: {date: 1900, cite: {source: census-1851-ockham, pgae: 3}}\n")
    assert [(i.code, i.line) for i in issues] == [("W-UNKNOWN-KEY", 2)] and "page" in issues[0].message


def test_plain_text_cites_are_unchanged(tmp_path, write):
    tree, issues = load(tmp_path, write, "a:\n  birth: {date: 1900, cite: [one, two]}\n  death: {date: 1950, cite: three}\n", sources="")
    assert issues == []
    assert tree.people["a"].birth.extra["cite"] == ["one", "two"] and tree.people["a"].death.extra["cite"] == ["three"]
    assert all(c.source is None for c in tree.people["a"].birth.citations)


def test_a_birth_with_only_media_is_not_empty(tmp_path, write):
    tree, issues = load(tmp_path, write, "a:\n  birth: {media: [x.jpg]}\n")
    assert tree.people["a"].birth is not None and tree.people["a"].birth.media[0].file == "x.jpg"
