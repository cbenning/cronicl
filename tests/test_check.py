from pathlib import Path

from cronicl.checks import check_all as check_tree
from cronicl.core.check import has_errors
from cronicl.core.issues import Issue
from cronicl.core.model import Event, Partnership
from cronicl.core.store import load_tree


def codes(issues):
    return sorted(i.code for i in issues)


def named(pid, **kw):
    return {"id": pid, "given": pid.title(), "surname": "Test", **kw}


def test_clean_tree_has_no_issues(make_tree):
    tree = make_tree([named("a"), named("b"), named("c", parents=["a", "b"], birth=Event(date="1990"))])
    assert check_tree(tree) == []


def test_dangling_parent(make_tree):
    tree = make_tree([named("a", parents=["nope"])])
    assert codes(check_tree(tree)) == ["E-DANGLING-REF"]


def test_dangling_spouse_and_marriage(make_tree):
    tree = make_tree([named("a", spouse=["ghost"], partnerships=[Partnership("phantom")])])
    assert codes(check_tree(tree)) == ["E-DANGLING-REF", "E-DANGLING-REF"]


def test_invalid_id(make_tree):
    tree = make_tree([named("Bad_Id")])
    assert "E-INVALID-ID" in codes(check_tree(tree))


def test_missing_name_is_a_warning(make_tree):
    tree = make_tree([{"id": "x"}])
    assert codes(check_tree(tree)) == ["W-NO-NAME"]


def test_unparsable_dates_are_warnings(make_tree):
    tree = make_tree(
        [
            named("a", birth=Event(date="around the turn of the century"), partnerships=[Partnership("b", type="marriage", start="sometime")]),
            named("b"),
        ]
    )
    assert codes(check_tree(tree)) == ["W-DATE-UNPARSED", "W-DATE-UNPARSED"]


def test_person_who_is_their_own_parent_is_a_cycle(make_tree):
    # Review focus 5.
    tree = make_tree([named("a", parents=["a"])])
    assert "E-CYCLE" in codes(check_tree(tree))


def test_longer_cycle(make_tree):
    tree = make_tree([named("a", parents=["b"]), named("b", parents=["a"])])
    issues = check_tree(tree)
    assert "E-CYCLE" in codes(issues)
    assert has_errors(issues)


def test_down_declared_cycle_is_found(make_tree):
    tree = make_tree([named("a", children=["b"]), named("b", children=["a"])])
    assert "E-CYCLE" in codes(check_tree(tree))


def test_relation_warnings_are_passed_through(make_tree):
    tree = make_tree([named("a"), named("b"), named("d"), named("c", parents=["a", "b", "d"])])
    assert codes(check_tree(tree)) == ["W-TOO-MANY-PARENTS"]


def test_load_issues_are_included_and_errors_detected(make_tree):
    tree = make_tree([named("a")])
    issues = check_tree(tree, [Issue("E-BAD-FRONTMATTER", "boom", "people/x.md")])
    assert has_errors(issues)
    assert codes(issues) == ["E-BAD-FRONTMATTER"]


def test_partnership_dates_are_checked(make_tree):
    tree = make_tree(
        [named("a", partnerships=[Partnership("b", type="marriage", start="sometime", end="later")]), named("b")]
    )
    assert codes(check_tree(tree)) == ["W-DATE-UNPARSED", "W-DATE-UNPARSED"]


def test_end_unknown_is_not_a_date_problem(make_tree):
    tree = make_tree([named("a", partnerships=[Partnership("b", type="marriage", end="unknown")]), named("b")])
    assert codes(check_tree(tree)) == []


def test_end_before_start_warns(make_tree):
    tree = make_tree(
        [named("a", partnerships=[Partnership("b", type="marriage", start="1990", end="1980")]), named("b")]
    )
    assert codes(check_tree(tree)) == ["W-END-BEFORE-START"]


def test_end_before_start_is_found_across_both_files(make_tree):
    tree = make_tree(
        [
            named("a", partnerships=[Partnership("b", type="marriage", start="1990")]),
            named("b", partnerships=[Partnership("a", end="1980")]),
        ]
    )
    assert codes(check_tree(tree)) == ["W-END-BEFORE-START"]


def test_unknown_type_and_reason_warn_but_are_kept(make_tree):
    tree = make_tree(
        [named("a", partnerships=[Partnership("b", type="handfasting", end="1990", end_reason="drifted")]), named("b")]
    )
    assert codes(check_tree(tree)) == ["W-END-REASON-UNKNOWN", "W-PARTNERSHIP-TYPE-UNKNOWN"]


def test_unknown_home_is_reported(make_tree):
    tree = make_tree([{"id": "a", "given": "A"}])
    tree.site = {"home": "nobody"}
    assert "W-HOME-UNKNOWN" in [i.code for i in check_tree(tree)]


def test_portrait_checks(tmp_path, write):
    write(tmp_path, "site.yml", "title: T\nschema_version: 3\n")
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "big.png").write_bytes(b"0" * 1_000_001)
    (tmp_path / "media" / "doc.svg").write_bytes(b"<svg/>")
    (tmp_path / "secret.jpg").write_bytes(b"s")
    (tmp_path / "media" / "link.jpg").symlink_to(tmp_path / "secret.jpg")
    cases = (("a", "../x.jpg"), ("b", "gone.jpg"), ("c", "big.png"), ("d", "doc.svg"), ("e", "link.jpg"))
    write(tmp_path, "family.yml", "".join(f"{pid}:\n  name: {{given: {pid.upper()}}}\n  portrait: {value}\n" for pid, value in cases))
    tree, load_issues = load_tree(tmp_path)
    by_line = {i.line: i.code for i in check_tree(tree, load_issues) if "PORTRAIT" in i.code}
    # each record is 3 lines; the issue names the record's first line
    assert by_line == {1: "E-PORTRAIT-PATH", 4: "W-PORTRAIT-MISSING", 7: "W-PORTRAIT-LARGE", 10: "W-PORTRAIT-TYPE", 13: "E-PORTRAIT-PATH"}


def test_event_checks(make_tree):
    from cronicl.core.model import LifeEvent

    tree = make_tree([{"id": "a", "given": "A", "events": [
        LifeEvent(type="", value="x"),
        LifeEvent(type="residence", start="1960", end="1950"),
        LifeEvent(type="burial", date="soon"),
        LifeEvent(type="moved-house", date="1940"),
    ]}])
    assert sorted(i.code for i in check_tree(tree)) == ["W-DATE-UNPARSED", "W-END-BEFORE-START", "W-EVENT-NO-TYPE"]


def test_bad_site_links_are_reported(make_tree):
    tree = make_tree([{"id": "a", "given": "A"}])
    tree.site = {"edit_url": "https://example.org/x", "contact": "javascript:alert(1)"}
    assert [i.code for i in check_tree(tree)].count("W-BAD-LINK") == 2


def test_a_cycle_through_birth_parents_is_found_when_adoptive_parents_exist(make_tree):
    tree = make_tree([named("a", parents=["b"], adoptive_parents=["c"]), named("b", parents=["a"]), named("c")])
    assert "E-CYCLE" in codes(check_tree(tree))


def test_a_cycle_through_adoptive_parents_is_found(make_tree):
    tree = make_tree([named("a", adoptive_parents=["b"]), named("b", adoptive_parents=["a"])])
    assert "E-CYCLE" in codes(check_tree(tree))


def test_every_member_of_a_cycle_is_reported_and_no_one_outside_it(make_tree):
    # c is a descendant of the loop and d an ancestor of it; neither is their own ancestor.
    people = [named("d"), named("a", parents=["c", "d"]), named("b", parents=["a"]), named("c", parents=["b"]), named("e", parents=["c"]), named("s", parents=["s"])]
    for order in (people, people[::-1]):
        issues = [i for i in check_tree(make_tree(order)) if i.code == "E-CYCLE"]
        assert [i.message.split(":")[0] for i in issues] == ["a", "b", "c", "s"]
