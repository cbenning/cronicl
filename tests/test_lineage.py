from cronicl.site.lineage import MAX_GENERATIONS, ancestor_outline, count_people, descendant_outline
from cronicl.core.model import Event
from cronicl.core.relations import build_relations


def people():
    return [
        {"id": "gg", "given": "GG"},
        {"id": "g", "given": "G", "parents": ["gg"]},
        {"id": "p", "given": "P", "parents": ["g"]},
        {"id": "q", "given": "Q"},
        {"id": "me", "given": "Me", "parents": ["p", "q"]},
        {"id": "k2", "given": "Kay", "birth": Event(date="1990"), "parents": ["me"]},
        {"id": "k1", "given": "Jay", "birth": Event(date="1985"), "parents": ["me"]},
        {"id": "gk", "given": "GK", "parents": ["k1"]},
    ]


def ids(nodes):
    return [{n["id"]: ids(n["children"])} for n in nodes]


def test_ancestor_outline_has_the_same_shape_as_the_descendant_outline(make_tree):
    tree = make_tree(people())
    rel = build_relations(tree)
    assert ids(ancestor_outline(tree, rel, "me")) == [{"p": [{"g": [{"gg": []}]}]}, {"q": []}]
    assert ids(ancestor_outline(tree, rel, "k1")) == [{"me": [{"p": [{"g": [{"gg": []}]}]}, {"q": []}]}]  # no fourth-generation cut
    assert ancestor_outline(tree, rel, "gg") == []
    node = ancestor_outline(tree, rel, "me")[0]
    assert node["name"] == "P" and set(node) == {"id", "name", "years", "children"}
    assert count_people(ancestor_outline(tree, rel, "me")) == 4


def test_descendant_outline_orders_by_birth_and_counts(make_tree):
    tree = make_tree(people())
    rel = build_relations(tree)
    outline = descendant_outline(tree, rel, "me")
    assert [(n["id"], [c["id"] for c in n["children"]]) for n in outline] == [("k1", ["gk"]), ("k2", [])]
    assert count_people(outline) == 3 and descendant_outline(tree, rel, "gk") == []
    assert outline[0]["years"] == "b. 1985" and outline[0]["name"] == "Jay"


def test_lineage_builders_survive_a_cycle(make_tree):
    tree = make_tree([{"id": "x", "given": "X", "parents": ["y"]}, {"id": "y", "given": "Y", "parents": ["x"]}])
    rel = build_relations(tree)
    assert [n["id"] for n in ancestor_outline(tree, rel, "x")] == ["y"] and isinstance(descendant_outline(tree, rel, "x"), list)


def ladder(generations):
    """Two people per generation, both children of the previous two: the worst case of pedigree collapse."""
    out = [{"id": "a0", "given": "A0"}, {"id": "b0", "given": "B0"}]
    for g in range(1, generations):
        parents = [f"a{g - 1}", f"b{g - 1}"]
        out += [{"id": f"a{g}", "given": f"A{g}", "parents": parents}, {"id": f"b{g}", "given": f"B{g}", "parents": parents}]
    return out


def all_nodes(nodes):
    for node in nodes:
        yield node
        yield from all_nodes(node["children"])


def test_descendant_outline_lists_each_person_once_under_pedigree_collapse(make_tree):
    tree = make_tree(ladder(8))
    rel = build_relations(tree)
    outline = descendant_outline(tree, rel, "a0")
    nodes = list(all_nodes(outline))
    full = [n["id"] for n in nodes if not n.get("repeat")]
    assert len(full) == len(set(full)) == 14  # a1..a7 and b1..b7, each expanded once
    assert count_people(outline) == 14
    stubs = [n for n in nodes if n.get("repeat")]
    assert stubs and all(n["children"] == [] and n["note"] == "listed elsewhere" for n in stubs)
    assert len(nodes) <= 2 * 14  # each person at most once in full and once per extra parent couple as a stub


def test_ancestor_outline_counts_each_ancestor_once(make_tree):
    tree = make_tree(ladder(8))
    rel = build_relations(tree)
    outline = ancestor_outline(tree, rel, "a7")
    full = [n["id"] for n in all_nodes(outline) if not n.get("repeat")]
    assert len(full) == len(set(full)) == 14 and count_people(outline) == 14


def test_outlines_stop_after_the_generation_cap(make_tree):
    tree = make_tree(ladder(40))
    rel = build_relations(tree)
    down = descendant_outline(tree, rel, "a0")
    up = ancestor_outline(tree, rel, "a39")
    assert count_people(down) == count_people(up) == 2 * MAX_GENERATIONS
    assert count_people(descendant_outline(tree, rel, "a0", generations=3)) == 6


def uneven(direction):
    """`x` is two steps from `r` by way of `young` and twelve by way of `old`; five more people lie beyond `x`."""
    long_way = ["old", *(f"c{i}" for i in range(2, 12)), "x"]  # twelve steps
    beyond = ["x", *(f"x{i}" for i in range(1, 6))]
    if direction == "down":  # r -> old -> c2 .. c11 -> x -> x1 .. x5, and r -> young -> x
        out = [{"id": "r", "given": "R"}, {"id": "young", "given": "Young", "parents": ["r"]}]
        out += [{"id": pid, "given": pid, "parents": [prev]} for pid, prev in zip(long_way[:-1], ["r", *long_way])]
        out += [{"id": "x", "given": "X", "parents": ["c11", "young"]}]
        return out + [{"id": pid, "given": pid, "parents": [prev]} for pid, prev in zip(beyond[1:], beyond)]
    out = [{"id": "r", "given": "R", "parents": ["old", "young"]}, {"id": "young", "given": "Young", "parents": ["x"]}]  # up: the same, reversed
    out += [{"id": pid, "given": pid, "parents": [nxt]} for pid, nxt in zip(long_way[:-1], long_way[1:])]
    return out + [{"id": pid, "given": pid, "parents": [nxt]} for pid, nxt in zip(beyond[:-1], beyond[1:])] + [{"id": "x5", "given": "x5"}]


def test_a_person_reached_by_a_long_and_a_short_path_is_listed_in_full_at_the_short_one(make_tree):
    tree = make_tree(uneven("down"))
    rel = build_relations(tree)
    outline = descendant_outline(tree, rel, "r")
    full = {n["id"] for n in all_nodes(outline) if not n.get("repeat")}
    assert full == {"old", "young", "x", *(f"c{i}" for i in range(2, 12)), *(f"x{i}" for i in range(1, 6))}
    assert count_people(outline) == len(full) == 18
    [x] = [n for n in all_nodes(outline) if n["id"] == "x" and not n.get("repeat")]
    assert [c["id"] for c in x["children"]] == ["x1"]  # the people beyond x are not lost to the cap
    assert {n["id"] for n in all_nodes(outline) if n.get("repeat")} == {"x"}  # the long path ends in a stub


def test_ancestors_reached_by_a_long_and_a_short_path_are_listed_in_full_at_the_short_one(make_tree):
    tree = make_tree(uneven("up"))
    rel = build_relations(tree)
    outline = ancestor_outline(tree, rel, "r")
    full = {n["id"] for n in all_nodes(outline) if not n.get("repeat")}
    assert full == {"old", "young", "x", *(f"c{i}" for i in range(2, 12)), *(f"x{i}" for i in range(1, 6))}
    assert count_people(outline) == 18
