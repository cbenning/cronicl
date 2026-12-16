"""Generation rows: the rules, and that a large tree with an uncle–niece couple stays fast (#32)."""
import time

from cronicl.core.generations import generation_conflict
from cronicl.core.model import Person, Tree
from cronicl.core.relations import build_relations
from cronicl.core.generations import assign_generations, couples_and_kids


def big_tree_with_an_uncle_niece_couple(size: int) -> Tree:
    """`size` people in a long chain of two-child families, plus one uncle marrying his niece near the top."""
    tree = Tree()

    def add(pid, **kw):
        tree.people[pid] = Person(id=pid, given=pid, **kw)

    add("p0")
    add("q0")
    index = 0
    while len(tree.people) < size:
        a, b = f"p{index}", f"q{index}"
        add(f"p{index + 1}", parents=[a, b])
        add(f"s{index + 1}", parents=[a, b])
        add(f"q{index + 1}", spouse=[f"p{index + 1}"])
        index += 1
    tree.people["s1"].spouse.append("p2")  # s1 is p1's brother, so p2 is his niece
    return tree


def test_a_large_tree_with_an_uncle_niece_couple_is_checked_quickly():
    tree = big_tree_with_an_uncle_niece_couple(3000)
    started = time.perf_counter()
    assert generation_conflict(tree) is None
    assert time.perf_counter() - started < 2


def test_generation_conflict_accepts_relations_already_built():
    tree = big_tree_with_an_uncle_niece_couple(30)
    assert generation_conflict(tree, build_relations(tree)) is None


def test_rows_follow_spouses_parents_and_siblings():
    tree = Tree()
    for pid, kw in {
        "gp": {},
        "uncle": {"parents": ["gp"]},
        "sib": {"parents": ["gp"]},
        "niece": {"parents": ["sib"], "spouse": ["uncle"]},
        "kid": {"parents": ["uncle", "niece"]},
        "x": {},
        "y": {"parents": ["x"]},
    }.items():
        tree.people[pid] = Person(id=pid, given=pid, **kw)
    _, unions, kids = couples_and_kids(tree)
    gen = assign_generations(sorted(tree.people), unions, kids)
    # the sibling rule is given up for the uncle–niece family, so the uncle sits with his niece
    assert gen == {"gp": 0, "sib": 1, "uncle": 2, "niece": 2, "kid": 3, "x": 0, "y": 1}
