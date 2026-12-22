"""recordedit: lists, couples and whole records."""
import difflib

import pytest

from cronicl.core.recordedit import (
    EditRefused,
    add_couple_event,
    add_couple_record,
    add_person_record,
    couple_key,
    list_add,
    list_append,
    list_remove,
    list_replace,
    record_data,
    record_text,
    replace_record,
    set_value_any,
)
from cronicl.core.yamltext import load_text

FAMILY = """\
# the Byrons
byron-george:
  name: {given: George, surname: Byron}
  parents: [a-parent]
  events:
    - {type: occupation, value: Poet}
    - {type: residence, date: 1815, place: "London, England"}

milbanke-annabella:
  name: {given: Annabella, surname: Milbanke}
  parents:
    - first-parent
    - second-parent

# the child
lovelace-ada:
  name: {given: Ada, surname: Lovelace}
"""
GEORGE, ANNABELLA, ADA = "byron-george", "milbanke-annabella", "lovelace-ada"


def changed(old, new):
    return [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0) if line[:1] in "+-" and line[:3] not in ("+++", "---")]


def reads(text):
    result = load_text(text)
    assert result.error is None, result.error
    return result.data


def test_add_a_parent_to_a_flow_list():
    new = list_add(FAMILY, (GEORGE, "parents"), "b-parent")
    assert changed(FAMILY, new) == ["-  parents: [a-parent]", "+  parents: [a-parent, b-parent]"]


def test_add_a_parent_to_a_block_list():
    new = list_add(FAMILY, (ANNABELLA, "parents"), "third")
    assert changed(FAMILY, new) == ["+    - third"]
    assert list(reads(new)[ANNABELLA]["parents"]) == ["first-parent", "second-parent", "third"]


def test_add_to_an_empty_flow_list():
    assert list_add("a:\n  parents: []\n", ("a", "parents"), "p") == "a:\n  parents: [p]\n"


def test_a_missing_parents_list_is_created_in_place():
    new = list_add(FAMILY, (ADA, "parents"), "byron-george")
    assert changed(FAMILY, new) == ["+  parents: [byron-george]"]
    assert new.index("parents: [byron-george]") > new.index("name: {given: Ada")


def test_add_an_event_to_a_block_list():
    new = list_add(FAMILY, (GEORGE, "events"), {"type": "burial", "date": "1824-04-19", "place": "Hucknall, Nottinghamshire"})
    assert changed(FAMILY, new) == ['+    - {type: burial, date: 1824-04-19, place: "Hucknall, Nottinghamshire"}']
    assert len(reads(new)[GEORGE]["events"]) == 3


def test_a_missing_events_list_is_created():
    new = list_add(FAMILY, (ADA, "events"), {"type": "occupation", "value": "Mathematician"})
    assert reads(new)[ADA]["events"][0]["value"] == "Mathematician"
    assert "events:\n    - {type: occupation, value: Mathematician}" in new


def test_add_an_event_to_a_flow_list():
    text = "a:\n  events: [{type: x}]\n"
    new = list_add(text, ("a", "events"), {"type": "y"})
    assert reads(new)["a"]["events"][1]["type"] == "y" and new.startswith("a:\n  events: [{type: x}, {type: y}]")


def test_remove_list_items():
    new = list_remove(FAMILY, (ANNABELLA, "parents"), 0)
    assert changed(FAMILY, new) == ["-    - first-parent"]
    new = list_remove(FAMILY, (GEORGE, "events"), 1)
    assert changed(FAMILY, new) == ['-    - {type: residence, date: 1815, place: "London, England"}']
    new = list_remove(FAMILY, (GEORGE, "parents"), 0)  # the last item takes the key with it
    assert "parents" not in new.split("milbanke")[0]


def test_replace_an_event_item():
    new = list_replace(FAMILY, (GEORGE, "events"), 1, {"type": "residence", "date": "1816", "place": "Venice, Italy"})
    assert changed(FAMILY, new) == ['-    - {type: residence, date: 1815, place: "London, England"}', '+    - {type: residence, date: 1816, place: "Venice, Italy"}']


def test_replace_a_scalar_item():
    assert list_replace(FAMILY, (ANNABELLA, "parents"), 1, "other").count("other") == 1


def test_add_a_person_record_at_the_end_with_a_blank_line():
    new = add_person_record(FAMILY, "new-person", {"name": {"given": "New", "surname": "Person"}, "sex": "female", "parents": [ADA]})
    assert new.startswith(FAMILY) and new.endswith("\nnew-person:\n  name: {given: New, surname: Person}\n  sex: female\n  parents: [lovelace-ada]\n")
    assert new[len(FAMILY)] == "\n"


def test_add_a_person_record_to_a_file_without_a_final_newline_and_with_crlf():
    text = "a:\r\n  name: {given: A}"
    new = add_person_record(text, "b", {"name": {"given": "B"}})
    assert new == "a:\r\n  name: {given: A}\r\n\r\nb:\r\n  name: {given: B}\r\n"


def test_add_to_an_empty_file():
    assert add_person_record("", "a", {"name": {"given": "A"}}) == "a:\n  name: {given: A}\n"


def test_couple_key_sorts_the_pair():
    assert couple_key("b", "a") == "a + b"


def test_a_couple_goes_directly_after_its_second_partner():
    new = add_couple_record(FAMILY, GEORGE, ADA, [{"type": "marriage", "date": "1835"}])
    key = couple_key(GEORGE, ADA)
    assert key == "byron-george + lovelace-ada"
    assert new.rstrip().endswith("events:\n    - {type: marriage, date: 1835}")  # Ada's record is last, so the couple is last
    assert changed(FAMILY, new)[0].startswith("+") and new.index(key) > new.index("lovelace-ada:")
    second = add_couple_record(FAMILY, GEORGE, ANNABELLA, [{"type": "marriage", "date": "1815"}])
    assert second.index("byron-george + milbanke-annabella") > second.index("milbanke-annabella:\n") and second.index("byron-george + milbanke") < second.index("# the child")


def test_a_couple_whose_partner_is_in_another_file_goes_at_the_end():
    new = add_couple_record("a:\n  name: {given: A}\n", "a", "elsewhere", [])
    assert new.endswith("\na + elsewhere: {}\n")


def test_adding_an_existing_couple_is_refused():
    text = FAMILY + "\nbyron-george + lovelace-ada: {}\n"
    with pytest.raises(EditRefused):
        add_couple_record(text, ADA, GEORGE, [])


def test_add_a_couple_event_to_an_existing_couple_in_either_order():
    text = FAMILY + "\nlovelace-ada + byron-george:\n  events:\n    - {type: marriage, date: 1835}\n"
    new = add_couple_event(text, GEORGE, ADA, {"type": "residence", "date": "1840"})
    data = reads(new)
    assert [k for k in data if "+" in k] == ["lovelace-ada + byron-george"]
    assert [e["type"] for e in data["lovelace-ada + byron-george"]["events"]] == ["marriage", "residence"]


def test_add_a_couple_event_creates_the_couple():
    new = add_couple_event(FAMILY, GEORGE, ANNABELLA, {"type": "marriage", "date": "1815-01-02", "place": "Seaham, England"})
    assert reads(new)["byron-george + milbanke-annabella"]["events"][0]["place"] == "Seaham, England"


def test_record_text_is_the_records_own_lines():
    assert record_text(FAMILY, ANNABELLA) == "milbanke-annabella:\n  name: {given: Annabella, surname: Milbanke}\n  parents:\n    - first-parent\n    - second-parent\n"


def test_replace_a_record_by_its_raw_text():
    raw = "milbanke-annabella:\n  name: {given: Anne, surname: Milbanke}\n"
    new = replace_record(FAMILY, ANNABELLA, raw)
    assert new.startswith("# the Byrons") and "# the child" in new and "given: Anne" in new and "first-parent" not in new


def test_replace_record_refuses_a_changed_key_or_broken_yaml():
    with pytest.raises(EditRefused):
        replace_record(FAMILY, ANNABELLA, "someone-else:\n  name: {given: X}\n")
    with pytest.raises(EditRefused):
        replace_record(FAMILY, ANNABELLA, "milbanke-annabella:\n  name: [unclosed\n")
    with pytest.raises(EditRefused):
        replace_record(FAMILY, ANNABELLA, "milbanke-annabella: {}\nextra: {}\n")


@pytest.mark.parametrize("record", [ANNABELLA, "last-one"])
@pytest.mark.parametrize(
    "raw",
    [
        "  KEY:\n    sex: female\n",  # indented, so it would nest under the record before it
        "KEY: x\n",  # text, not a record of fields
        "KEY:\n  sex: female\n...\n",  # a document end would cut off every record after it
        "KEY:\n  sex: female\n---\nother: {}\n",
    ],
)
def test_replace_record_refuses_text_that_is_no_longer_that_record(record, raw):
    text = FAMILY + "\nlast-one:\n  sex: male\n"
    with pytest.raises(EditRefused):
        replace_record(text, record, raw.replace("KEY", record))


def test_replacing_a_record_with_itself_changes_nothing():
    assert replace_record(FAMILY, ANNABELLA, record_text(FAMILY, ANNABELLA)) == FAMILY


def test_replace_record_keeps_the_files_line_endings():
    text = FAMILY.replace("\n", "\r\n")
    new = replace_record(text, ANNABELLA, "milbanke-annabella:\n  sex: female\n")
    assert "\n" not in new.replace("\r\n", "")


def test_an_event_goes_into_an_empty_couple_record():
    text = "a:\n  name: {given: A}\n\nb:\n  name: {given: B}\n\na + b: {}\n"
    new = add_couple_event(text, "b", "a", {"type": "marriage", "date": "1900"})
    assert new == text.replace("a + b: {}", "a + b: {events: [{type: marriage, date: 1900}]}")


def test_a_flow_list_that_would_grow_too_long_is_rewritten():
    long_name = "x" * 60
    text = f"a:\n  parents: [{long_name}-1, {long_name}-2]\n\nb: {{}}\n"
    new = list_add(text, ("a", "parents"), "p")
    assert reads(new)["a"]["parents"][-1] == "p" and new.endswith("\nb: {}\n")


def test_list_replace_turns_a_plain_item_into_a_mapping():
    text = "ada:\n  events:\n    - birthday\n    - {type: residence}\n"
    new = list_replace(text, ("ada", "events"), 0, {"type": "census", "date": "1851"})
    assert new == "ada:\n  events:\n    - {type: census, date: 1851}\n    - {type: residence}\n"


@pytest.mark.parametrize("parent", ["name: Bob", "birth: [x]", "birth: 1900"])
def test_adding_under_a_value_that_is_not_a_mapping_is_refused(parent):
    text = f"bob:\n  {parent}\n"
    key = parent.split(":")[0]
    with pytest.raises(EditRefused):
        list_add(text, ("bob", key, "cite"), "src")
    with pytest.raises(EditRefused):
        set_value_any(text, ("bob", key, "cite"), ["src"])


@pytest.mark.parametrize("birth", ["", "  birth: 1900\n", "  birth: {date: 1900}\n"])
def test_a_media_list_can_be_added_to_a_birth_that_is_missing_or_a_bare_date(birth):
    text = "a:\n  name: {given: A}\n" + birth
    out = list_append(text, ("a", "birth", "media"), "x.jpg")
    assert "media: [x.jpg]" in out or "- x.jpg" in out
    assert ("date: 1900" in out) == ("1900" in birth) and out.count("name") == 1


def test_a_single_bare_value_becomes_the_first_item_of_the_list():
    out = list_append("a:\n  birth: {date: 1900, cite: Parish register}\n", ("a", "birth", "cite"), {"source": "census", "page": "3"})
    assert record_data(out, "a")["birth"]["cite"] == ["Parish register", {"source": "census", "page": "3"}]
    out = list_append("a:\n  birth: {date: 1900, cite: {source: x}}\n", ("a", "birth", "cite"), {"source": "y"})
    assert record_data(out, "a")["birth"]["cite"] == [{"source": "x"}, {"source": "y"}]


def test_an_item_can_be_added_inside_an_entry_of_events():
    text = "a:\n  events:\n    - {type: residence, date: 1900}\n    - {type: occupation, value: Smith, cite: Book}\n"
    out = list_append(text, ("a", "events", 1, "cite"), {"source": "census"})
    assert record_data(out, "a")["events"][1]["cite"] == ["Book", {"source": "census"}]
    out = list_append(text, ("a", "events", 0, "media"), "x.jpg")
    assert record_data(out, "a")["events"][0]["media"] == ["x.jpg"]


def test_a_missing_event_is_refused():
    with pytest.raises(EditRefused):
        list_append("a:\n  events:\n    - {type: residence}\n", ("a", "events", 4, "cite"), "x")


LONG_TEXT = (
    "ada:\n  # about ada\n  name: {given: Ada}   # her name\n"
    '  birth: {date: 1815-12-10, place: "London, England, United Kingdom"}   # born\n'
    "  # between\n  death: 1852-11-27   # died\n"
    "  events:\n    # events\n    - {type: residence, date: 1840, place: Ockham, cite: [Parish register, Rate book 1840]}   # c1\n"
    "    - {type: residence, date: 1850}\n"
)
CITE = {"source": "a-long-source-id-for-a-test", "page": "folio 12 part two of three"}


def comments(text):
    return [line.split("#", 1)[1].strip() for line in text.splitlines() if "#" in line]


def test_a_long_flow_fact_is_laid_out_alone_and_every_comment_stays():
    out = list_append(LONG_TEXT, ("ada", "birth", "cite"), CITE)
    assert comments(out) == comments(LONG_TEXT)
    assert out.splitlines()[:3] == LONG_TEXT.splitlines()[:3]
    assert "  birth:  # born\n    date: 1815-12-10\n" in out
    assert "    cite:\n      - {source: a-long-source-id-for-a-test, page: folio 12 part two of three}\n" in out
    assert out.endswith("    - {type: residence, date: 1850}\n")
    assert record_data(out, "ada")["birth"]["cite"] == [CITE]


def test_a_long_flow_event_is_laid_out_alone_and_every_comment_stays():
    out = list_append(LONG_TEXT, ("ada", "events", 0, "cite"), CITE)
    assert comments(out) == comments(LONG_TEXT)
    assert "  birth: {date: 1815-12-10" in out and "    - type: residence  # c1\n" in out
    assert record_data(out, "ada")["events"][0]["cite"] == ["Parish register", "Rate book 1840", CITE]
    assert record_data(out, "ada")["events"][1] == {"type": "residence", "date": "1850"}


def test_a_long_flow_list_in_a_block_fact_becomes_a_block_list():
    text = "ada:\n  birth:\n    date: 1815\n    cite: [Parish register of St Mary the Virgin, Ockham, Surrey, Rate book 1840]   # c\n"
    out = list_append(text, ("ada", "birth", "cite"), CITE)
    assert "    cite:  # c\n      - Parish register" in out
    assert record_data(out, "ada")["birth"]["cite"][-1] == CITE


def test_a_long_flow_fact_keeps_a_crlf_file_crlf():
    out = list_append(LONG_TEXT.replace("\n", "\r\n"), ("ada", "birth", "cite"), CITE)
    assert out.count("\n") == out.count("\r\n") and comments(out) == comments(LONG_TEXT.replace("\n", "\r\n"))


def test_a_one_line_record_is_still_rewritten_whole():
    text = "ada: {name: {given: Ada}, birth: {date: 1815, place: London, England, cite: [A, B, C, D, E, F, G, H, I, J, K, L]}}\n"
    out = list_append(text, ("ada", "birth", "cite"), CITE)
    assert record_data(out, "ada")["birth"]["cite"][-1] == CITE


BARE = (
    "ada:  # the countess\n  name: {given: Ada}\n  birth: 1815-12-10  # per the register\n"
    "  death: {date: 1852, cite: Parish register}  # died\n"
    "  events:\n    # moved a lot\n    - {type: residence, place: Ockham}  # 1850s\n"
)


def test_a_bare_date_birth_takes_its_first_citation_and_every_comment_stays():
    out = list_append(BARE, ("ada", "birth", "cite"), {"source": "reg"})
    assert comments(out) == comments(BARE)
    assert "  birth: {date: 1815-12-10, cite: [{source: reg}]}  # per the register\n" in out
    assert out.splitlines()[0] == BARE.splitlines()[0] and out.endswith(BARE.splitlines(keepends=True)[-1])


def test_a_bare_cite_becomes_a_list_and_every_comment_stays():
    out = list_append(BARE, ("ada", "death", "cite"), {"source": "reg"})
    assert comments(out) == comments(BARE)
    assert record_data(out, "ada")["death"]["cite"] == ["Parish register", {"source": "reg"}]


def test_a_bare_cite_on_an_event_keeps_the_comments():
    text = "ada:\n  events:\n    - type: residence\n      cite: Rate book  # c\n    # next\n    - {type: death}\n"
    out = list_append(text, ("ada", "events", 0, "cite"), {"source": "reg"})
    assert comments(out) == ["c", "next"]
    assert record_data(out, "ada")["events"][0]["cite"] == ["Rate book", {"source": "reg"}]


def test_a_record_with_an_alias_is_refused_not_flattened():
    text = "ada:\n  birth: &b {date: 1815, place: London}\nbob:\n  birth: *b  # same day\n"
    for who in ("ada", "bob"):
        with pytest.raises(EditRefused, match="anchor or alias"):
            list_append(text, (who, "birth", "cite"), {"source": "reg"})


def test_a_flow_fact_with_comments_inside_is_extended_by_the_whole_record_fallback():
    text = "ada:\n  birth: {date: 1815-12-10, # first\n    place: London,\n    # mid\n    cite: [{source: a}]}  # end\n"
    out = list_append(text, ("ada", "birth", "cite"), CITE)
    assert record_data(out, "ada")["birth"]["cite"] == [{"source": "a"}, CITE]
    text = "ada:\n  birth:  # why\n    {date: 1815-12-10, place: London, cite: [{source: a, page: '1'}]}\n"
    assert record_data(list_append(text, ("ada", "birth", "cite"), CITE), "ada")["birth"]["cite"][-1] == CITE


def test_a_flow_cite_that_is_the_first_key_of_a_block_item_is_laid_out_alone():
    text = "ada:\n  events:\n    # e\n    - cite: [Parish register of St Mary the Virgin, Ockham, Surrey, Rate book 1840]  # c\n      type: residence\n"
    out = list_append(text, ("ada", "events", 0, "cite"), CITE)
    assert comments(out) == ["e", "c"] and "    - cite:  # c\n        - Parish register" in out
    assert record_data(out, "ada")["events"][0]["type"] == "residence"


def test_a_hash_inside_a_bare_value_is_not_a_comment_and_nothing_else_is_lost():
    text = (
        "ada:  # the countess\n  birth: 1815-12-10  # per the register\n"
        '  death:\n    date: 1852\n    cite: "Register #12"  # c\n    place: London  # where\n'
    )
    out = list_append(text, ("ada", "death", "cite"), {"source": "reg"})
    assert all(f"# {note}" in out for note in ("the countess", "per the register", "c", "where"))
    assert record_data(out, "ada")["death"]["cite"] == ["Register #12", {"source": "reg"}]
    quoted = list_append("ada:\n  birth: 'a # b'  # c\n  death: 1900  # d\n", ("ada", "birth", "cite"), {"source": "reg"})
    assert "# c" in quoted and "  death: 1900  # d\n" in quoted and record_data(quoted, "ada")["birth"]["date"] == "a # b"
    empty = list_append('ada:\n  birth: ""  # c\n  death: 1900  # d\n', ("ada", "birth", "cite"), {"source": "reg"})
    assert comments(empty) == ["c", "d"]


def test_a_block_scalar_cite_is_extended_and_the_comments_around_it_stay():
    text = "ada:\n  events:\n    - cite: |\n        Rate book\n      type: residence  # e\n      date: 1840  # d\n    # kept\n    - {type: residence}\n"
    out = list_append(text, ("ada", "events", 0, "cite"), {"source": "reg"})
    assert comments(out) == ["e", "d", "kept"]
    assert record_data(out, "ada")["events"][0]["cite"] == ["Rate book\n", {"source": "reg"}]


def test_a_comment_between_a_key_and_its_bare_value_goes_to_the_whole_record_fallback():
    text = "ada:\n  birth:\n    # why\n    1815\n"
    assert record_data(list_append(text, ("ada", "birth", "cite"), {"source": "reg"}), "ada")["birth"]["date"] == "1815"
