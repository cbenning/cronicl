from __future__ import annotations

from dataclasses import dataclass, field

from ..core.generations import (  # noqa: F401
    LayoutError,
    assign_generations,
    couples_and_kids,
    generation_conflict,
)
from ..core.model import Tree

NODE_W = 160
NODE_H = 64
H_GAP = 24
BLOCK_GAP = 56
ROW_GAP = 84
MARGIN = 32
SWEEPS = 4
BUS_PAD = 8  # minimum horizontal clearance between two buses on one level
BUS_STEP = 10  # vertical distance between bus levels
BUS_EDGE = 18  # clearance between a row of boxes and its first/last bus level
DROP_CLEAR = 8  # a vertical connector keeps at least this far from the side of a box it passes
ISLAND_GAP = 2 * BLOCK_GAP  # horizontal space between unrelated families
LONER_COLUMNS = 8  # widest the grid of people with no relatives gets, in boxes
ENTRY_INSET = 14  # a connector may enter a child's box anywhere except this close to a corner
JOG_EDGE = 14  # a detoured connector runs this far above the top of the child's box


def _num(value: float):
    value = round(float(value), 2)
    return int(value) if value.is_integer() else value


def _clear_entry(blocked: list[tuple[float, float]], want: float) -> float | None:
    """The x nearest `want` (within the child's box, off its corners) where a vertical drop misses every blocked box."""
    reach = NODE_W / 2 - ENTRY_INSET
    offsets = [0.0]
    step = 8.0
    while step <= reach:
        offsets += [step, -step]
        step += 8.0
    for off in offsets:
        x = want + off
        if all(not (x0 - DROP_CLEAR < x < x1 + DROP_CLEAR) for x0, x1 in blocked):
            return x
    return None


def _nearest_free_column(blocked: list[tuple[float, float]], want: float) -> float:
    """The x nearest `want` that is clear of every blocked box, to detour a drop through the gaps between them."""
    spans = sorted((x0 - DROP_CLEAR, x1 + DROP_CLEAR) for x0, x1 in blocked)
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    candidates = [min(want, merged[0][0])]  # left of everything
    candidates.append(max(want, merged[-1][1]))  # right of everything
    for (_, left_end), (right_start, _) in zip(merged, merged[1:]):
        candidates.append(min(max(want, left_end), right_start))
    return min(candidates, key=lambda x: abs(x - want))


def _order_component(component: list[str], adj: dict[str, set[str]]) -> list[str]:
    start = min(component, key=lambda n: (len(adj[n]), n))
    order: list[str] = []
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        for other in sorted(adj[node], reverse=True):
            if other not in seen:
                stack.append(other)
    return order


def _blocks(people: list[str], unions: dict[str, list[str]]) -> list[list[str]]:
    adj: dict[str, set[str]] = {pid: set() for pid in people}
    for members in unions.values():
        for a in members:
            for b in members:
                if a != b:
                    adj[a].add(b)
    seen: set[str] = set()
    blocks: list[list[str]] = []
    for pid in people:
        if pid in seen:
            continue
        component: list[str] = []
        stack = [pid]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            component.append(node)
            stack.extend(m for m in adj[node] if m not in seen)
        blocks.append(_order_component(component, adj))
    return blocks


def _family_labels(people, unions, parent_union) -> dict[str, str]:
    parent = {p: p for p in people}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for members in unions.values():
        for other in members[1:]:
            join(members[0], other)
    for pid, uid in parent_union.items():
        join(pid, unions[uid][0])
    return {p: find(p) for p in people}


def _pack(order: list[int], wanted: dict[int, float], widths: dict[int, float]) -> dict[int, float]:
    """Left edges for one row of blocks, in this order and at least BLOCK_GAP apart, each as near as it can be to
    where it wants its centre (the least total squared distance).

    Placing left to right and only ever pushing a block right would start a group of siblings at their parents and
    run it off to one side; here neighbours that would overlap share the shortfall, so the group is centred.
    """
    tight: list[float] = []  # each block's left edge in a row packed from zero with the smallest gaps
    cursor = 0.0
    for block in order:
        tight.append(cursor)
        cursor += widths[block] + BLOCK_GAP
    # Measured from the tight row, keeping the order just means "never decreasing": neighbours that would cross are
    # pooled and every block of a pool gets the pool's average.
    pools: list[list[float]] = []  # [sum of the wishes, how many blocks]
    for block, base in zip(order, tight):
        pools.append([wanted[block] - widths[block] / 2 - base, 1])
        while len(pools) > 1 and pools[-2][0] / pools[-2][1] > pools[-1][0] / pools[-1][1]:
            total, count = pools.pop()
            pools[-1][0] += total
            pools[-1][1] += count
    out: dict[int, float] = {}
    index = 0
    for total, count in pools:
        for _ in range(int(count)):
            out[order[index]] = total / count + tight[index]
            index += 1
    return out


@dataclass
class _Bus:
    """One couple's child connector: a line down from the couple to the bus, and from the bus down to each child."""

    junction: float  # where the line from the couple comes down
    drops: list[float]  # where the lines to the children leave the bus
    start: float = field(init=False)
    end: float = field(init=False)

    def __post_init__(self) -> None:
        self.start = min(self.junction, *self.drops)
        self.end = max(self.junction, *self.drops)

    def covers(self, x: float) -> bool:
        """Whether an upright line at `x` would cut through this bus (or come so close it looks joined to it)."""
        return self.start - BUS_PAD < x < self.end + BUS_PAD


def _bus_levels(buses: dict[str, _Bus]) -> dict[str, int]:
    """A level for each bus of one row of couples, 0 being nearest the couples; buses that overlap never share one.

    The line from a couple down to its bus cuts through every bus drawn above it, and the lines from a bus down to
    the children cut through every bus drawn below it. So a bus whose couple is over another bus goes above that
    bus, and a bus with a child under another bus goes below it. When the rules make a loop, one crossing cannot be
    avoided with the boxes where they are, and the bus with the fewest buses still to go above it is placed next.
    """
    flat = {uid: bus for uid, bus in buses.items() if bus.start != bus.end}  # a straight drop has no horizontal line
    below: dict[str, set[str]] = {uid: set() for uid in flat}  # uid -> the buses that must go lower than it
    above: dict[str, set[str]] = {uid: set() for uid in flat}
    by_start = sorted(flat, key=lambda u: (flat[u].start, u))
    for i, a in enumerate(by_start):
        for b in by_start[i + 1:]:
            if flat[b].start >= flat[a].end + BUS_PAD:
                break  # this bus and every one after it start too far right to meet bus a
            for upper, lower in ((a, b), (b, a)):
                if flat[lower].covers(flat[upper].junction) or any(flat[upper].covers(x) for x in flat[lower].drops):
                    below[upper].add(lower)
                    above[lower].add(upper)
    waiting = {uid: len(above[uid]) for uid in flat}  # how many buses not yet placed must go above this one
    level = {uid: 0 for uid in buses if uid not in flat}
    taken: dict[int, list[_Bus]] = {}
    while waiting:
        uid = min(waiting, key=lambda u: (waiting[u], flat[u].start, u))
        del waiting[uid]
        bus = flat[uid]
        lvl = max((level[other] + 1 for other in above[uid] if other in level), default=0)
        while any(bus.start <= other.end + BUS_PAD and other.start <= bus.end + BUS_PAD for other in taken.get(lvl, [])):
            lvl += 1
        level[uid] = lvl
        taken.setdefault(lvl, []).append(bus)
        for lower in below[uid]:
            if lower in waiting:
                waiting[lower] -= 1
    return level


def _lower_to_children(gen: dict[str, int], unions: dict[str, list[str]], kids: dict[str, list[str]]) -> None:
    """Move everyone down to the row just above their nearest child, the lowest rows first.

    Rows are counted from the top, so a short line of ancestors starts in the top rows however far down its
    children are (children move down when one of them marries into a longer line), with a connector running
    through every row between. People who share a row because they are partners, or brothers and sisters, move
    together.
    """
    root = {pid: pid for pid in gen}

    def find(pid: str) -> str:
        while root[pid] != pid:
            root[pid] = root[root[pid]]
            pid = root[pid]
        return pid

    def join(group: list[str]) -> None:
        for pid in group[1:]:
            if gen[pid] == gen[group[0]]:  # brothers and sisters may sit apart when a marriage in the family forces it
                root[find(pid)] = find(group[0])

    children: dict[str, list[str]] = {}
    for uid, members in unions.items():
        join(members)
        for pid in members:
            children.setdefault(pid, []).extend(kids[uid])
    for group in children.values():
        join(group)
    rows: dict[str, list[str]] = {}
    for pid in gen:
        rows.setdefault(find(pid), []).append(pid)
    for members in sorted(rows.values(), key=lambda m: (-gen[m[0]], m[0])):
        below = [gen[kid] for pid in members for kid in children.get(pid, [])]
        if below and min(below) - 1 > gen[members[0]]:
            for pid in members:
                gen[pid] = min(below) - 1


def _layout_connected(tree: Tree) -> dict:
    relations, unions, kids = couples_and_kids(tree)
    people = sorted(tree.people)
    parent_union = dict(relations.birth_couple)

    if not people:
        return {
            "version": 1,
            "bounds": {"w": 2 * MARGIN, "h": 2 * MARGIN},
            "nodes": [],
            "unions": [],
            "edges": [],
        }

    gen = assign_generations(people, unions, kids)
    blocks = _blocks(people, unions)
    _lower_to_children(gen, unions, kids)
    block_of = {pid: i for i, members in enumerate(blocks) for pid in members}
    labels = _family_labels(people, unions, parent_union)
    widths = {i: len(m) * NODE_W + (len(m) - 1) * H_GAP for i, m in enumerate(blocks)}
    block_gen = {i: gen[m[0]] for i, m in enumerate(blocks)}

    rows: dict[int, list[int]] = {}
    for index in range(len(blocks)):
        rows.setdefault(block_gen[index], []).append(index)
    for g in rows:
        rows[g].sort(key=lambda b: (labels[blocks[b][0]], min(blocks[b]), b))

    xl: dict[int, float] = {}
    for g in sorted(rows):
        cursor = float(MARGIN)
        for b in rows[g]:
            xl[b] = cursor
            cursor += widths[b] + BLOCK_GAP

    def center(pid: str) -> float:
        b = block_of[pid]
        return xl[b] + blocks[b].index(pid) * (NODE_W + H_GAP) + NODE_W / 2

    def junction_x(uid: str) -> float:
        members = unions[uid]
        return sum(center(p) for p in members) / len(members)

    def block_center(b: int) -> float:
        return xl[b] + widths[b] / 2

    def strain(b: int) -> float:
        """How far the block's people sit from their parents, and its couples from their children."""
        members = blocks[b]
        total = sum(abs(center(pid) - junction_x(parent_union[pid])) for pid in members if pid in parent_union)
        for uid in {uid for pid in members for uid in relations.couples_of.get(pid, [])}:
            if kids[uid]:
                total += abs(junction_x(uid) - sum(center(k) for k in kids[uid]) / len(kids[uid]))
        return total

    def orient(g: int) -> None:
        """Draw each couple (or chain of marriages) in row g whichever way round puts its people nearer their own
        parents and its couples nearer their children, so their connectors do not cross over the block."""
        for b in rows[g]:
            if len(blocks[b]) < 2:
                continue
            before = strain(b)
            blocks[b].reverse()
            if strain(b) >= before:
                blocks[b].reverse()

    def down_sweep() -> None:
        for g in sorted(rows):
            orient(g)
            desired: dict[int, float] = {}
            for b in rows[g]:
                xs = [junction_x(parent_union[p]) for p in blocks[b] if p in parent_union]
                desired[b] = sum(xs) / len(xs) if xs else block_center(b)  # no parents here: stay over the children
            order = sorted(rows[g], key=lambda b: (desired[b], min(blocks[b])))
            xl.update(_pack(order, desired, widths))
            rows[g] = order

    def up_sweep() -> None:
        for g in sorted(rows, reverse=True):
            orient(g)
            desired: dict[int, float] = {}
            for b in rows[g]:
                xs: list[float] = []
                for pid in blocks[b]:
                    for uid in relations.couples_of.get(pid, []):
                        xs.extend(center(k) for k in kids[uid])
                desired[b] = sum(xs) / len(xs) if xs else block_center(b)  # no children: stay under the parents
            order = sorted(rows[g], key=lambda b: (desired[b], min(blocks[b])))
            xl.update(_pack(order, desired, widths))
            rows[g] = order

    for _ in range(SWEEPS):
        down_sweep()
        up_sweep()
    down_sweep()

    shift = MARGIN - min(xl.values())
    for b in xl:
        xl[b] += shift

    # Each couple's child connector is a horizontal "bus". Buses of different couples that would overlap
    # are put on different levels so unrelated families never look joined; rows get taller as needed.
    # A child several rows below its parents is reached by a long vertical drop. It must not run behind the boxes
    # in the rows it crosses (it would look as if it came from them), so each drop either enters the child's box
    # off-centre where the way is clear, or detours through the nearest clear column and comes in from above.
    row_boxes: dict[int, list[tuple[float, float]]] = {}
    for pid in people:
        row_boxes.setdefault(gen[pid], []).append((center(pid) - NODE_W / 2, center(pid) + NODE_W / 2))
    routes: dict[tuple[str, str], tuple[float, float | None]] = {}  # (union, child) -> (entry x, detour column)
    for uid in unions:
        parent_row = gen[unions[uid][0]]
        for kid in kids[uid]:
            kx = center(kid)
            blocked = [box for g in range(parent_row + 1, gen[kid]) for box in row_boxes.get(g, [])]
            if not blocked:
                routes[(uid, kid)] = (kx, None)
                continue
            entry = _clear_entry(blocked, kx)
            routes[(uid, kid)] = (entry, None) if entry is not None else (kx, _nearest_free_column(blocked, kx))
    buses: dict[str, _Bus] = {}
    for uid in unions:
        if kids[uid]:
            drops = [detour if detour is not None else entry for entry, detour in (routes[(uid, k)] for k in kids[uid])]
            buses[uid] = _Bus(junction_x(uid), drops)
    level_of: dict[str, int] = {}
    levels_in_gen: dict[int, int] = {}
    by_gen: dict[int, dict[str, _Bus]] = {}
    for uid, bus in buses.items():
        by_gen.setdefault(gen[unions[uid][0]], {})[uid] = bus
    for g, row_buses in by_gen.items():
        level_of.update(_bus_levels(row_buses))
        levels_in_gen[g] = max(level_of[uid] for uid in row_buses) + 1
    row_top: dict[int, float] = {}
    cursor = float(MARGIN)
    for g in range(max(gen.values()) + 1):
        row_top[g] = cursor
        cursor += NODE_H + max(ROW_GAP, 2 * BUS_EDGE + levels_in_gen.get(g, 1) * BUS_STEP)

    def row_y(g: int) -> float:
        return row_top[g]

    nodes = [
        {"id": pid, "x": _num(center(pid) - NODE_W / 2), "y": _num(row_y(gen[pid])), "w": NODE_W, "h": NODE_H}
        for pid in people
    ]
    out_unions = []
    edges = []
    for uid, members in unions.items():
        jx = junction_x(uid)
        g = gen[members[0]]
        multi = len(members) >= 2
        jy = row_y(g) + (NODE_H / 2 if multi else NODE_H)
        union = {"id": uid, "x": _num(jx), "y": _num(jy), "members": list(members)}
        couple = relations.couples[uid]
        # Partnership details are not published here: no viewer reads them, so the owner could not see them in public.
        if couple.ended:
            union["ended"] = True
        out_unions.append(union)
        if multi:
            for pid in members:
                c = center(pid)
                edge_x = c + NODE_W / 2 if c < jx else c - NODE_W / 2
                edges.append(
                    {"from": pid, "to": uid, "kind": "spouse", "points": [[_num(edge_x), _num(jy)], [_num(jx), _num(jy)]]}
                )
        mid = row_y(g) + NODE_H + BUS_EDGE + level_of.get(uid, 0) * BUS_STEP
        for kid in kids[uid]:
            entry_x, detour = routes[(uid, kid)]
            ky = row_y(gen[kid])
            if detour is None:
                path = [(jx, jy), (jx, mid), (entry_x, mid), (entry_x, ky)]
            else:
                above = ky - JOG_EDGE
                path = [(jx, jy), (jx, mid), (detour, mid), (detour, above), (entry_x, above), (entry_x, ky)]
            edge = {"from": uid, "to": kid, "kind": "child", "points": [[_num(x), _num(y)] for x, y in path]}
            if relations.adoptive_parents.get(kid):
                edge["adopted"] = True  # drawn dashed: this couple adopted them
            edges.append(edge)
    edges.sort(key=lambda e: (e["from"], e["to"], e["kind"]))
    width = max(n["x"] + n["w"] for n in nodes) + MARGIN
    height = max(n["y"] + n["h"] for n in nodes) + MARGIN
    return {
        "version": 1,
        "bounds": {"w": _num(width), "h": _num(height)},
        "nodes": nodes,
        "unions": out_unions,
        "edges": edges,
    }


def _components(people: list[str], unions: dict[str, list[str]], kids: dict[str, list[str]]) -> list[list[str]]:
    """Groups of people connected through any couple or parent-child link, each sorted by id."""
    parent = {pid: pid for pid in people}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for uid, members in unions.items():
        for other in list(members[1:]) + list(kids[uid]):
            parent[find(other)] = find(members[0])
    groups: dict[str, list[str]] = {}
    for pid in people:
        groups.setdefault(find(pid), []).append(pid)
    return [sorted(g) for g in groups.values()]


def _shifted(layout: dict, dx: float) -> dict:
    """A copy of a laid-out island moved right by `dx`."""
    return {
        "nodes": [{**n, "x": _num(n["x"] + dx)} for n in layout["nodes"]],
        "unions": [{**u, "x": _num(u["x"] + dx)} for u in layout["unions"]],
        "edges": [{**e, "points": [[_num(x + dx), y] for x, y in e["points"]]} for e in layout["edges"]],
    }


def _island_label(tree: Tree, group: list[str], nodes: list[dict]) -> dict:
    """The label for one island: its three commonest surnames (ties: alphabetical) and size, at the centre of its boxes."""
    counts: dict[str, int] = {}
    for pid in group:
        surname = (tree.people[pid].surname or "").strip()
        if surname:
            counts[surname] = counts.get(surname, 0) + 1
    top = sorted(counts, key=lambda name: (-counts[name], name))[:3]  # the three commonest, ties alphabetical
    if not top:
        text = f"Family · {len(group)}"
    elif len(top) == 1:
        text = f"{top[0]} family · {len(group)}"
    else:
        text = f"{', '.join(top[:-1])} & {top[-1]} families · {len(group)}"
    left = min(n["x"] for n in nodes)
    right = max(n["x"] + n["w"] for n in nodes)
    top = min(n["y"] for n in nodes)
    bottom = max(n["y"] + n["h"] for n in nodes)
    return {"kind": "island", "text": text, "x": _num((left + right) / 2), "y": _num((top + bottom) / 2)}


def compute_layout(tree: Tree) -> dict:
    """Lay out every connected family as its own island, largest first, left to right.

    Unrelated families used to share the generation rows, which wove small families and lone people into the
    middle of the main tree and bent its connectors around them. People with no relatives at all are put in a
    labelled grid below everything else.
    """
    people = sorted(tree.people)
    if not people:
        return _layout_connected(tree)
    _, unions, kids = couples_and_kids(tree)
    groups = _components(people, unions, kids)
    related = {pid for uid, members in unions.items() for pid in [*members, *kids[uid]]}
    # a person who is their own parent is still "related" (to themselves), so the cycle is reported, not hidden
    loners = sorted(g[0] for g in groups if len(g) == 1 and g[0] not in related)
    islands = sorted((g for g in groups if g[0] in related or len(g) > 1), key=lambda g: (-len(g), g[0]))
    if len(islands) <= 1 and not loners:
        return _layout_connected(tree)

    nodes: list[dict] = []
    out_unions: list[dict] = []
    edges: list[dict] = []
    cursor = float(MARGIN)  # where the next island's left edge goes
    bottom = float(MARGIN)
    island_labels: list[dict] = []
    for group in islands:
        sub = _layout_connected(Tree(people={pid: tree.people[pid] for pid in group}, site=dict(tree.site)))
        moved = _shifted(sub, cursor - MARGIN)
        if len(group) > 1:
            island_labels.append(_island_label(tree, group, moved["nodes"]))
        nodes += moved["nodes"]
        out_unions += moved["unions"]
        edges += moved["edges"]
        cursor += sub["bounds"]["w"] - 2 * MARGIN + ISLAND_GAP
        bottom = max(bottom, sub["bounds"]["h"] - MARGIN)
    right = max((n["x"] + n["w"] for n in nodes), default=float(MARGIN))

    layout: dict = {"version": 1}
    labels: list[dict] = list(island_labels)
    if loners:
        columns = max(1, min(len(loners), LONER_COLUMNS, max(4, int((right - MARGIN) // (NODE_W + H_GAP)))))
        label_y = bottom + (BLOCK_GAP if nodes else 0) + 12
        top = label_y + 16
        for index, pid in enumerate(loners):
            col, row = index % columns, index // columns
            nodes.append(
                {
                    "id": pid,
                    "x": _num(MARGIN + col * (NODE_W + H_GAP)),
                    "y": _num(top + row * (NODE_H + H_GAP)),
                    "w": NODE_W,
                    "h": NODE_H,
                }
            )
        labels.append(
            {"id": "unconnected", "kind": "loners", "text": "Not connected to anyone", "x": MARGIN, "y": _num(label_y)}
        )
    if labels:
        layout["labels"] = labels
    nodes.sort(key=lambda n: n["id"])
    out_unions.sort(key=lambda u: u["id"])
    edges.sort(key=lambda e: (e["from"], e["to"], e["kind"]))
    layout.update(
        {
            "bounds": {
                "w": _num(max(n["x"] + n["w"] for n in nodes) + MARGIN),
                "h": _num(max(n["y"] + n["h"] for n in nodes) + MARGIN),
            },
            "nodes": nodes,
            "unions": out_unions,
            "edges": edges,
        }
    )
    return layout
