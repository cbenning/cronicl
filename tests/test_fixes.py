"""Warning fixes: each is a proposed edit of the file text; nothing here writes anything."""
import pytest

from cronicl.checktext import check_texts, load_tree_from_texts
from cronicl.core.fixes import fix_options
from cronicl.core.living import is_living
from datetime import date

SITE = "title: T\nschema_version: 3\n"
TODAY = date(2026, 11, 15)


def issues(text):
    return check_texts(SITE, {"family.yml": text})


def options_for(text, code):
    tree, load = load_tree_from_texts(SITE, {"family.yml": text})
    found = [i for i in check_texts(SITE, {"family.yml": text}) if i.code == code]
    assert found, (code, [i.code for i in issues(text)])
    return found[0], fix_options(tree, {"family.yml": text}, found[0])


def applied(text, option):
    return option.files["family.yml"]


@pytest.mark.parametrize(
    "text, code",
    [
        ("a:\n  name: {given: A}\n  sex:\n", "W-BLANK"),
        ("a: {name: {given: A}, sex: }\n", "W-BLANK"),
        ("c: {name: {given: C}}\nk:\n  name: {given: K}\n  parents: [c, c]\n", "W-DUPLICATE-PARENT"),
        ("a:\n  name: {given: A}\n  birht: 1900\n", "W-UNKNOWN-KEY"),
        ("a: {name: {given: A}, sex: M}\n", "W-BAD-SEX"),
        ("a: {name: {given: A}}\nb: {name: {given: B}}\na + b:\n  events:\n    - {type: wedding, date: 1900}\n", "W-COUPLE-EVENT-TYPE"),
    ],
)
def test_a_fix_removes_its_own_warning_and_nothing_else(text, code):
    issue, options = options_for(text, code)
    assert options, code
    before = {i.code for i in issues(text)}
    for option in options:
        after = [i for i in check_texts(SITE, option.files)]
        assert not any(i.code == code and i.line == issue.line for i in after), (option.label, [(i.code, i.line) for i in after])
        assert {i.code for i in after} <= before, option.label


def test_the_unknown_key_fix_renames_to_the_suggestion():
    text = "a:\n  name: {given: A}\n  birht: 1900\n"
    _, [option] = options_for(text, "W-UNKNOWN-KEY")
    assert applied(text, option) == "a:\n  name: {given: A}\n  birth: 1900\n"


def test_the_duplicate_parent_fix_removes_the_repeat_only():
    text = "c: {name: {given: C}}\nd: {name: {given: D}}\nk:\n  name: {given: K}\n  parents: [c, d, c]\n"
    _, [option] = options_for(text, "W-DUPLICATE-PARENT")
    assert applied(text, option).endswith("parents: [c, d]\n")


def test_bad_sex_offers_each_word_and_none_is_the_default():
    _, options = options_for("a: {name: {given: A}, sex: M}\n", "W-BAD-SEX")
    assert [o.label for o in options] == ["male", "female", "unknown", "other"] and not any(o.default for o in options)
    assert "sex: female" in applied("", options[1]) or "sex: female" in options[1].files["family.yml"]


def test_a_blank_field_fix_removes_the_line():
    text = "a:\n  name: {given: A}\n  sex:\n  bio: x\n"
    _, [option] = options_for(text, "W-BLANK")
    assert applied(text, option) == "a:\n  name: {given: A}\n  bio: x\n"


def test_the_mistyped_couple_event_is_retyped():
    text = "a: {name: {given: A}}\nb: {name: {given: B}}\na + b:\n  events:\n    - {type: wedding, date: 1900}\n"
    _, [option] = options_for(text, "W-COUPLE-EVENT-TYPE")
    assert "type: marriage" in applied(text, option)


# ---- the privacy cases ask, and the safe answer is the default
@pytest.mark.parametrize(
    "text, code",
    [
        ("a:\n  name: {given: A}\n  birth: 1990\n  death: 'no'\n", "W-DATE-UNPARSED"),
        ("a:\n  name: {given: A}\n  birth: 1990\n  death: {note: still alive}\n", "W-DEATH-EMPTY"),
        ("a:\n  name: {given: A}\n  birth: 1990\n  death: 1950\n  living: true\n", "W-LIVING-AND-DEATH"),
    ],
)
def test_a_possible_death_always_asks_and_defaults_to_alive(text, code):
    issue, options = options_for(text, code)
    assert len(options) == 2
    default = [o for o in options if o.default]
    assert len(default) == 1 and options[0] is default[0]
    tree, _ = load_tree_from_texts(SITE, default[0].files)
    assert is_living(tree.people["a"], TODAY) is True and tree.people["a"].death is None
    other = options[1]
    tree, _ = load_tree_from_texts(SITE, other.files)
    if code != "W-LIVING-AND-DEATH":
        assert is_living(tree.people["a"], TODAY) is False  # "they died": written as unknown
    else:
        assert tree.people["a"].living is None and tree.people["a"].death is not None


def test_other_warnings_have_no_automatic_fix():
    text = "a:\n  name: {given: A}\n  birth: 12 March 1900\n"
    tree, _ = load_tree_from_texts(SITE, {"family.yml": text})
    issue = [i for i in issues(text) if i.code == "W-DATE-UNPARSED"][0]
    assert fix_options(tree, {"family.yml": text}, issue) == []


def test_renaming_a_typo_to_death_asks_and_the_default_leaves_the_person_alone():
    text = "a:\n  name: {given: A}\n  birth: 1990\n  deth: 2020\n"
    issue, options = options_for(text, "W-UNKNOWN-KEY")
    assert len(options) == 2 and options[0].default and not options[1].default
    tree, _ = load_tree_from_texts(SITE, {"family.yml": text})
    kept = options[0].files.get("family.yml", text)
    tree, _ = load_tree_from_texts(SITE, {"family.yml": kept})
    assert is_living(tree.people["a"], TODAY) is True
    renamed = options[1].files["family.yml"]
    tree, _ = load_tree_from_texts(SITE, {"family.yml": renamed})
    assert is_living(tree.people["a"], TODAY) is False


def test_other_typo_renames_still_have_a_single_fix():
    _, options = options_for("a:\n  name: {given: A}\n  birht: 1900\n", "W-UNKNOWN-KEY")
    assert len(options) == 1


# ---- fixes never lose data (#34)
@pytest.mark.parametrize("typo, target", [("birht", "birth"), ("deth", "death")])
def test_no_rename_onto_a_key_that_already_exists(typo, target):
    text = f"a:\n  name: {{given: A}}\n  {target}: 1900\n  {typo}: 1901\n"
    _, options = options_for(text, "W-UNKNOWN-KEY")
    assert options == []


def test_a_rename_inside_a_nested_mapping_also_checks_the_target():
    text = "a:\n  name: {given: A}\n  birth:\n    place: Here\n    plac: There\n"
    _, options = options_for(text, "W-UNKNOWN-KEY")
    assert options == []


def test_the_alive_fix_for_an_unparsed_death_says_what_else_it_removes():
    text = "a:\n  name: {given: A}\n  birth: 1990\n  death:\n    date: 'no'\n    place: Leeds\n    note: see letter\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    alive = options[0]
    assert alive.default and "place" in alive.label and "note" in alive.label
    died = [o for o in options if "unknown" in o.label][0]
    kept = died.files["family.yml"]
    assert "place: Leeds" in kept and "note: see letter" in kept and "date: 'unknown'" in kept


def test_an_unparsed_death_date_that_reads_as_gedcom_can_be_converted():
    text = "a:\n  name: {given: A}\n  birth: 1890\n  death:\n    date: 12 MAR 1950\n    place: Leeds\n    cite: [s1]\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    assert options[0].default and not any(o.default for o in options[1:])
    convert = [o for o in options if "1950-03-12" in o.label]
    assert len(convert) == 1
    new = convert[0].files["family.yml"]
    assert "date: 1950-03-12" in new and "place: Leeds" in new and "cite: [s1]" in new
    assert not [i for i in check_texts(SITE, convert[0].files) if i.code == "W-DATE-UNPARSED"]


def test_a_scalar_unparsed_death_that_reads_as_gedcom_can_be_converted():
    text = "a:\n  name: {given: A}\n  birth: 1890\n  death: 'mar 1950'\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    [convert] = [o for o in options if "1950-03" in o.label]
    assert convert.files["family.yml"].endswith("  death: '1950-03'\n")  # the quotes it had stay, as in a death mapping


def test_the_alive_fix_for_a_living_person_with_a_death_says_what_else_it_removes():
    text = "a:\n  name: {given: A}\n  living: true\n  death:\n    date: 1950\n    place: Leeds\n    cite: [s1]\n"
    _, [alive, died] = options_for(text, "W-LIVING-AND-DEATH")
    assert alive.default and "place" in alive.label and "cite" in alive.label and "date" not in alive.label
    assert "death" not in alive.files["family.yml"] and "living" not in died.files["family.yml"]


def test_the_alive_fix_for_a_death_with_only_a_date_has_nothing_more_to_name():
    text = "a:\n  name: {given: A}\n  living: true\n  death: 1950\n"
    _, [alive, _] = options_for(text, "W-LIVING-AND-DEATH")
    assert alive.label == "they are alive: remove the death line"


def test_writing_a_scalar_death_keeps_the_comment_after_it():
    text = "a:\n  name: {given: A}\n  birth: 1890\n  death: 12 MAR 1950  # from the gravestone\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    written = [o.files["family.yml"] for o in options if not o.default]
    assert len(written) == 2 and all("# from the gravestone" in new for new in written)
    assert written[0].endswith("death: unknown  # from the gravestone\n")
    assert written[1].endswith("death: 1950-03-12  # from the gravestone\n")


@pytest.mark.parametrize("phrase", ["FROM 12 MAR 1950", "TO 12 MAR 1950", "BET 12 MAR 1950 AND 1940"])
def test_a_converted_date_is_offered_only_when_it_reads_as_a_death_date(phrase):
    text = f"a:\n  name: {{given: A}}\n  birth: 1890\n  death: {phrase}\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    assert [o.label for o in options if "write it that way" in o.label] == []
    assert len(options) == 2


@pytest.mark.parametrize("phrase, shown", [("ABT 12 MAR 1950", "ABT 1950-03-12"), ("BET 1940 AND 12 MAR 1950", "BET 1940 AND 1950-03-12")])
def test_a_qualified_or_between_date_is_still_converted(phrase, shown):
    text = f"a:\n  name: {{given: A}}\n  birth: 1890\n  death: {phrase}\n"
    _, options = options_for(text, "W-DATE-UNPARSED")
    [convert] = [o for o in options if shown in o.label]
    assert not [i for i in check_texts(SITE, convert.files) if i.severity == "warning"]
