import json
from datetime import date

from cronicl.site.focus import focus_people, focus_tree, hidden_counts
from cronicl.site.layout import compute_layout
from cronicl.core.model import Event
from cronicl.core.relations import build_relations
from cronicl.site.render import build_site

TODAY = date(2026, 10, 10)


def person(pid, **kw):
    return {"id": pid, "given": pid, **kw}


def family(make_tree):
    return make_tree(
        [
            person("gp1"), person("gp2"),
            person("p1", parents=["gp1", "gp2"]),
            person("uncle", parents=["gp1", "gp2"]),
            person("p2"),
            person("stepmom", spouse=["p1"]),
            person("f", parents=["p1", "p2"]),
            person("sib", parents=["p1", "p2"]),
            person("sp"),
            person("spp1"), person("spp2"),
            person("spouse-of-f", parents=["spp1", "spp2"]),
            person("c1", parents=["f", "spouse-of-f"]),
            person("c2", parents=["f", "spouse-of-f"]),
            person("csp"),
            person("gc", parents=["c1", "csp"]),
        ]
    )


def test_focus_people_are_the_line_above_and_below_plus_spouses(make_tree):
    tree = family(make_tree)
    got = focus_people(tree, build_relations(tree), "f")
    assert got == {
        "gp1", "gp2", "p1", "p2",            # ancestors
        "f",                                  # the focus
        "spouse-of-f", "c1", "c2", "csp", "gc",  # spouse, descendants, descendants' spouses
    }


def test_siblings_extended_family_and_step_relations_are_left_out(make_tree):
    tree = family(make_tree)
    got = focus_people(tree, build_relations(tree), "f")
    for excluded in ("sib", "uncle", "stepmom", "spp1", "spp2"):
        assert excluded not in got


def test_a_descendants_view_starts_below_and_keeps_only_their_own_line(make_tree):
    tree = family(make_tree)
    got = focus_people(tree, build_relations(tree), "c1")
    assert got == {"gp1", "gp2", "p1", "p2", "f", "spouse-of-f", "spp1", "spp2", "c1", "csp", "gc"}
    assert "c2" not in got and "sib" not in got


def test_focus_tree_lays_out_only_those_people(make_tree):
    tree = family(make_tree)
    relations = build_relations(tree)
    sub = focus_tree(tree, relations, "f")
    layout = compute_layout(sub)
    assert {n["id"] for n in layout["nodes"]} == focus_people(tree, relations, "f")
    ys = {n["id"]: n["y"] for n in layout["nodes"]}
    assert ys["p1"] < ys["f"] < ys["c1"] < ys["gc"]
    assert ys["f"] == ys["spouse-of-f"]


def test_a_person_with_no_relatives_is_alone(make_tree):
    tree = make_tree([person("solo"), person("other")])
    assert focus_people(tree, build_relations(tree), "solo") == {"solo"}


def test_build_writes_a_focus_layout_per_person(tmp_path, make_tree):
    tree = family(make_tree)
    tree.site = {}
    build_site(tree, tmp_path, today=TODAY)
    data = json.loads((tmp_path / "focus" / "f.json").read_text(encoding="utf-8"))
    assert data["focus"] == "f"
    assert {n["id"] for n in data["nodes"]} == focus_people(tree, build_relations(tree), "f")
    assert (tmp_path / "focus" / "sib.json").exists()


def test_focus_files_use_redacted_ids_and_leak_nothing(tmp_path, make_tree):
    tree = make_tree(
        [
            {"id": "old-x", "given": "X", "surname": "Old", "birth": Event(date="1900"), "death": Event(date="1970")},
            {"id": "secret-y", "given": "Y", "surname": "Secret", "birth": Event(date="2000"), "parents": ["old-x"]},
        ]
    )
    tree.site = {"privacy": {"living": "placeholder", "id_salt": "s"}}
    build_site(tree, tmp_path, today=TODAY)
    names = sorted(p.name for p in (tmp_path / "focus").iterdir())
    assert "secret-y.json" not in names and any(n.startswith("living-") for n in names)
    for f in (tmp_path / "focus").iterdir():
        text = f.read_text(encoding="utf-8")
        assert "secret" not in text.lower()


def test_rebuild_removes_stale_focus_files(tmp_path, make_tree):
    tree = make_tree([person("a"), person("b")])
    tree.site = {}
    build_site(tree, tmp_path, today=TODAY)
    assert (tmp_path / "focus" / "b.json").exists()
    build_site(make_tree([person("a")]), tmp_path, today=TODAY)
    assert not (tmp_path / "focus" / "b.json").exists()


def test_focus_layout_keeps_the_ended_flag_of_the_parents(make_tree):
    from cronicl.core.model import Partnership

    tree = make_tree(
        [
            person("mum", partnerships=[Partnership("dad", type="marriage", start="1960", end="1975")]),
            person("dad"),
            person("kid", parents=["mum", "dad"]),
        ]
    )
    rel = build_relations(tree)
    layout = compute_layout(focus_tree(tree, rel, "kid"))
    unions = {u["id"]: u for u in layout["unions"]}
    assert unions["dad+mum"]["ended"] is True


def test_hidden_counts_say_how_many_relatives_a_focused_tree_leaves_out(make_tree):
    tree = make_tree([
        {"id": "g", "given": "G"},
        {"id": "p", "given": "P", "parents": ["g"]},
        {"id": "u", "given": "U", "parents": ["g"]},
        {"id": "me", "given": "Me", "parents": ["p"]},
    ])
    rel = build_relations(tree)
    keep = focus_people(tree, rel, "me")
    assert keep == {"g", "p", "me"}
    assert hidden_counts(rel, keep) == {"g": 1, "p": 1}  # g's child u; p's sibling u


def ladder(generations):
    """Two people per generation, both children of the previous two: everyone is everyone's ancestor or descendant."""
    out = [person("a0"), person("b0")]
    for g in range(1, generations):
        out += [person(f"a{g}", parents=[f"a{g - 1}", f"b{g - 1}"]), person(f"b{g}", parents=[f"a{g - 1}", f"b{g - 1}"])]
    return out


def test_focus_reaches_only_a_few_generations_up_and_down(make_tree):
    from cronicl.site.focus import FOCUS_GENERATIONS

    tree = make_tree(ladder(40))
    rel = build_relations(tree)
    keep = focus_people(tree, rel, "a20")
    generations = sorted({int(pid[1:]) for pid in keep})
    assert generations == list(range(20 - FOCUS_GENERATIONS, 20 + FOCUS_GENERATIONS + 1))
    hidden = hidden_counts(rel, keep)
    assert hidden[f"a{20 - FOCUS_GENERATIONS}"] and hidden[f"a{20 + FOCUS_GENERATIONS}"]  # the cut edges show +N


def test_focus_stops_before_a_generation_that_would_pass_the_size_limit(make_tree):
    from cronicl.site.focus import MAX_FOCUS_PEOPLE

    wide = [person("root")] + [person(f"k{i}", parents=["root"]) for i in range(30)]
    wide += [person(f"g{i}-{j}", parents=[f"k{i}"]) for i in range(30) for j in range(10)]  # 300 grandchildren
    tree = make_tree(wide)
    keep = focus_people(tree, build_relations(tree), "root")
    assert len(keep) <= MAX_FOCUS_PEOPLE and keep == {"root"} | {f"k{i}" for i in range(30)}
    many_kids = make_tree([person("big")] + [person(f"c{i}", parents=["big"]) for i in range(MAX_FOCUS_PEOPLE + 5)])
    assert len(focus_people(many_kids, build_relations(many_kids), "big")) == MAX_FOCUS_PEOPLE + 6  # parents and children always show


def test_site_output_grows_linearly_under_pedigree_collapse(tmp_path, make_tree):
    def build(n):
        out = tmp_path / str(n)
        build_site(make_tree(ladder(n // 2)), out, today=TODAY)
        return sum(f.stat().st_size for f in out.rglob("*") if f.is_file())

    small, large = build(200), build(400)
    assert large < 2.5 * small  # quadratic growth would be about 4x
