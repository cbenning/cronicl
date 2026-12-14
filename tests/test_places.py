from cronicl.core.model import Event, Partnership
from cronicl.site.places import place_index
from cronicl.core.relations import build_relations


def test_place_index(make_tree):
    tree = make_tree([
        {"id": "a", "given": "A", "birth": Event(date="1900", place="Guelph, Ontario"),
         "partnerships": [Partnership("b", type="marriage", start="1925", place="guelph, ontario ")]},
        {"id": "b", "given": "B", "death": Event(place="Surrey, BC")},
    ])
    assert place_index(tree, build_relations(tree)) == [
        {"place": "Guelph, Ontario", "slug": "guelph-ontario", "entries": [
            {"id": "a", "what": "born", "date": "1900"},
            {"id": "a", "what": "married", "date": "1925"},
            {"id": "b", "what": "married", "date": "1925"}]},
        {"place": "Surrey, BC", "slug": "surrey-bc", "entries": [{"id": "b", "what": "died", "date": None}]},
    ]


from cronicl.site.places import group_places


def _p(name):
    return {"place": name, "slug": name.lower().replace(", ", "-").replace(" ", "-"), "entries": []}


def test_places_group_by_the_last_part_of_the_name():
    places = [_p(n) for n in [
        "Germany", "Hamburg, Germany", "Hampton General Hospital", "Guelph, Ontario",
        "Nurtingen, Swabia, Baden-Wurttemberg, Germany", "Ontario, Canada", "Sooke, , British Columbia, Canada"]]
    groups = group_places(places)
    assert [(g["name"], [p["place"] for p in g["places"]]) for g in groups] == [
        ("Canada", ["Ontario, Canada", "Sooke, , British Columbia, Canada"]),
        ("Germany", ["Germany", "Hamburg, Germany", "Nurtingen, Swabia, Baden-Wurttemberg, Germany"]),
        ("Ontario", ["Guelph, Ontario"]),
        ("Other places", ["Hampton General Hospital"]),
    ]
    assert [g["slug"] for g in groups] == ["canada", "germany", "ontario", "other"]


def test_site_yml_can_fold_a_region_into_its_country():
    places = [_p("Guelph, Ontario"), _p("Ontario, Canada"), _p("Utrecht, Holland"), _p("Amsterdam, Netherlands")]
    groups = group_places(places, {"ontario": "Canada", "Holland": "Netherlands"})
    assert [(g["name"], len(g["places"])) for g in groups] == [("Canada", 2), ("Netherlands", 2)]


def test_place_entries_are_in_date_order_with_unknown_dates_last(make_tree):
    tree = make_tree([
        {"id": "a", "birth": Event(date="1990", place="Here")},
        {"id": "b", "birth": Event(date="~1850", place="Here")},
        {"id": "c", "birth": Event(place="Here")},
        {"id": "d", "birth": Event(date="1900-03", place="Here")},
        {"id": "e", "birth": Event(date="sometime", place="Here")},
    ])
    (place,) = place_index(tree, build_relations(tree))
    assert [e["id"] for e in place["entries"]] == ["b", "d", "a", "c", "e"]


def test_facts_name_places_and_inner_spaces_do_not_split_a_place(make_tree):
    from cronicl.core.model import LifeEvent

    tree = make_tree([
        {"id": "a", "given": "A", "birth": Event(date="1900", place="Guelph,  Ontario"),
         "events": [LifeEvent(type="burial", date="1980", place="Guelph, Ontario"),
                    LifeEvent(type="occupation", value="Miller", place="guelph,ontario")]},
    ])
    assert place_index(tree, build_relations(tree)) == [
        {"place": "Guelph,  Ontario", "slug": "guelph-ontario", "entries": [
            {"id": "a", "what": "born", "date": "1900"},
            {"id": "a", "what": "buried", "date": "1980"}]},
        {"place": "guelph,ontario", "slug": "guelph-ontario-2", "entries": [
            {"id": "a", "what": "worked as Miller", "date": None}]},
    ]


def test_check_and_build_agree_on_which_places_are_used(make_tree):
    from cronicl.core.model import LifeEvent
    from cronicl.site.mapdata import map_issues

    tree = make_tree([{"id": "a", "events": [LifeEvent(type="burial", place="Hucknall,  Notts")]}])
    site = {"places": {"Hucknall, Notts": ["53", "-1.2"]}}
    assert [p["place"] for p in place_index(tree, build_relations(tree))] == ["Hucknall,  Notts"]
    assert map_issues(site, tree.people) == []
