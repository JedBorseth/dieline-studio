"""Reading a builder structure: JSON in, a checked tree of panels out
(docs/DESIGN-SYSTEM.md, "Panel builder": Conventions, Structure, Builder limits).

The grammar is a fixed vocabulary with bounded counts. Anything outside it is
refused with what is supported, so a structure can't trace an arbitrary
outline. Lengths may be expressions (expressions.py): `L`, `W`, `D` come from
`dims`, the board's `CAL IL OG CRRV` are converted to the structure's units,
and `params` adds the structure's own names.

Nothing here needs the allowance policy: spans are checked against their edges
once the panels have their score-to-score sizes (layout.py).
"""

from __future__ import annotations

import math
import re
from typing import Any

from ..expressions import Env, ExpressionError, env_for, evaluate, evaluate_all
from .kinds import get_kind
from .model import (
    EDGE_ENDS,
    FOLDS,
    MAX_CORNERS,
    MAX_NAME,
    MAX_PANELS,
    MAX_PROFILE_PARAMS,
    MODES,
    PANEL_EDGES,
    ROOT_EDGES,
    BuilderRefused,
    Corner,
    Node,
    Profile,
    Span,
    Structure,
)

TOP_KEYS = ("units", "flute", "dims", "params", "root", "attach", "chains", "corners", "sequence")
ROOT_KEYS = ("name", "w", "h", "dims")
CHAIN_KEYS = ("to", "edge", "panels", "fold", "angle", "dims", "name")
CHAIN_PANEL_KEYS = ("name", "depth", "fold", "angle", "dims", "profile")
CORNER_KEYS = ("between", "type", "width", "shape", "size")
CORNER_TYPES = ("slot", "relief", "mitre", "none")
DIM_NAMES = ("L", "W", "D")
# Selector names a builder part offers, so a panel can't be named like one.
SELECTOR_NAMES = ("all_panels", "attached_panels", "walls")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

SUPPORTED = (
    "A structure has: units (in | mm), flute (x | y, the flat blank's flute axis), dims {L, W, D}, params "
    "{name: length}, root {name, w, h, dims: inside | outside | score}, attach [...], chains [...], corners "
    "[...] and sequence [...]. An attachment has: to, edge (root: front | back | left | right; a panel: free "
    "| left | right), name, kind, span (full | {centred: length} | {from: end, offset, length}), depth, fold "
    "(crease | reverse_crease), angle (0-90), dims (inside | outside | score) and profile (square | "
    "{tapered: deg or [left, right]} | {rounded: radius}). A corner is {between: [a, b], type: slot | "
    "relief | mitre | none, width (slot), shape: radius | V and size (relief)}."
)


class ParseContext:
    """Expression evaluation for one structure: part units in, inches out, every value recorded."""

    def __init__(self, units: str, env: Env, resolved: dict[str, Any]) -> None:
        self.units = units
        self.env = env
        self.k = 1.0 if units == "in" else 1 / 25.4
        self.resolved = resolved
        self.nodes: dict[str, Node] = {}

    def length(self, value: Any, what: str, *, zero: bool = False) -> float:
        """A length in inches from a number, fraction or expression in the structure's units."""
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise BuilderRefused(f"{what} must be a length: a number, a fraction like '1 3/8' or an expression")
        try:
            v = evaluate(value, self.env, "length")
        except ExpressionError as exc:
            raise BuilderRefused(f"{what}: {exc}") from None
        floor = 1e-6 if self.units == "in" else 25.4e-6
        if v < -floor or (not zero and v <= floor):
            raise BuilderRefused(f"{what} {value!r} comes to {_fmt(v)} {self.units}; it must be above zero")
        self.resolved[what] = {"expr": value, "value": round(v, 6)}
        return max(v, 0.0) * self.k

    def number(self, value: Any, what: str, lo: float, hi: float, *, lo_open: bool = False) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise BuilderRefused(f"{what} must be a number")
        try:
            v = evaluate(value, self.env, "scalar")
        except ExpressionError as exc:
            raise BuilderRefused(f"{what}: {exc}") from None
        if not math.isfinite(v) or v > hi or v < lo or (lo_open and v <= lo):
            rng = f"above {lo:g}" if lo_open else f"at least {lo:g}"
            raise BuilderRefused(f"{what} is {v:g}; it must be {rng} and at most {hi:g}")
        return v


def _fmt(v: float) -> str:
    return f"{v:.6g}"


def _keys(raw: dict[str, Any], allowed: tuple[str, ...] | frozenset[str], what: str, extra: str = "") -> None:
    unknown = sorted(set(raw) - set(allowed))
    if unknown:
        raise BuilderRefused(
            f"{what} has no field(s) {', '.join(unknown)}; it supports {', '.join(sorted(allowed))}"
            + (f". {extra}" if extra else "")
        )


def _name(v: Any, what: str) -> str:
    if not isinstance(v, str) or not _NAME.match(v) or len(v) > MAX_NAME:
        raise BuilderRefused(
            f"{what} must be a name of letters, digits and underscores (up to {MAX_NAME}, not starting with a "
            f"digit), got {v!r}"
        )
    if v in SELECTOR_NAMES:
        raise BuilderRefused(f"{v!r} is a selector name; call the panel something else")
    return v


def _mode(v: Any, what: str) -> str:
    if v not in MODES:
        raise BuilderRefused(f"{what} must be inside, outside or score (what the numbers measure), got {v!r}")
    return v


def parse(raw: Any, board: Any, part_units: str = "in") -> Structure:
    """A structure from JSON. Refuses anything outside the vocabulary, naming what is supported."""
    if not isinstance(raw, dict):
        raise BuilderRefused("a structure is a JSON object. " + SUPPORTED)
    _keys(raw, TOP_KEYS, "the structure", SUPPORTED)
    units = raw.get("units", part_units)
    if units not in ("in", "mm"):
        raise BuilderRefused("units must be 'in' or 'mm'")
    if units != part_units:
        raise BuilderRefused(f"the structure is in {units} but the part is in {part_units}; give one unit")
    flute = raw.get("flute")
    if flute not in ("x", "y"):
        raise BuilderRefused(
            "flute is required: 'x' or 'y', the axis the flutes run along in the flat blank (x is the root's "
            "left-right, y its front-back)"
        )
    resolved: dict[str, Any] = {}
    base_env = env_for(units, board)
    dims_raw = raw.get("dims") or {}
    if not isinstance(dims_raw, dict):
        raise BuilderRefused('dims must be an object like {"L": 12, "W": 8, "D": 3}')
    _keys(dims_raw, DIM_NAMES, "dims")
    pc0 = ParseContext(units, base_env, resolved)
    dims = {}
    for n, v in dims_raw.items():
        pc0.length(v, f"dims.{n}")
        dims[n] = resolved[f"dims.{n}"]["value"]
    env = env_for(units, board, dims)
    params_raw = raw.get("params") or {}
    if not isinstance(params_raw, dict):
        raise BuilderRefused("params must be an object of named lengths")
    if len(params_raw) > 20:
        raise BuilderRefused("a structure can name at most 20 params")
    for n in params_raw:
        _name(n, "a param name")
    try:
        values = evaluate_all(params_raw, env)
        env = env_for(units, board, dims, values)
    except ExpressionError as exc:
        raise BuilderRefused(f"params: {exc}") from None
    for n, v in values.items():
        resolved[f"params.{n}"] = {"expr": params_raw[n], "value": round(v, 6)}
    pc = ParseContext(units, env, resolved)

    # --- the root panel
    root_raw = raw.get("root")
    if not isinstance(root_raw, dict):
        raise BuilderRefused("root is required: {name, w, h, dims}, the panel everything else hangs from")
    _keys(root_raw, ROOT_KEYS, "root")
    root_name = _name(root_raw.get("name", "base"), "root.name")
    if "dims" not in root_raw:
        raise BuilderRefused(
            "root.dims is required: inside, outside or score, saying what w and h (and every depth that "
            "doesn't say otherwise) measure"
        )
    mode = _mode(root_raw["dims"], "root.dims")
    for k in ("w", "h"):
        if k not in root_raw:
            raise BuilderRefused(f"root.{k} is required (w runs left-right on the box, h front-back)")
    root = Node(root_name, "root", role="base", face_kind="base", mode=mode, attachment=root_name)
    root.w_expr, root.h_expr = root_raw["w"], root_raw["h"]
    root.w_req = pc.length(root.w_expr, f"{root_name}.w")
    root.h_req = pc.length(root.h_expr, f"{root_name}.h")

    # --- attachments (chains are shorthand for a run of them)
    attach_raw = raw.get("attach") or []
    if not isinstance(attach_raw, list):
        raise BuilderRefused("attach must be a list of attachments")
    items: list[tuple[dict[str, Any], str | None]] = [(a, None) for a in attach_raw]
    chains_raw = raw.get("chains") or []
    if not isinstance(chains_raw, list):
        raise BuilderRefused("chains must be a list")
    for i, ch in enumerate(chains_raw):
        items += _chain(ch, i)
    if len(items) + 1 > MAX_PANELS:
        raise BuilderRefused(f"a builder part has at most {MAX_PANELS} panels; this one has {len(items) + 1}")

    nodes: dict[str, Node] = {root_name: root}
    pending: list[tuple[Node, dict[str, Any], Any]] = []
    declared: dict[str, str] = {}
    for i, (a, chain) in enumerate(items):
        if not isinstance(a, dict):
            raise BuilderRefused(f"attach[{i}] must be an object. " + SUPPORTED)
        name = _name(a.get("name"), f"attach[{i}].name")
        to = a.get("to")
        if not isinstance(to, str):
            raise BuilderRefused(f"{name}.to must name the panel it attaches to")
        if name == root_name or name in declared:
            first = "the root" if name == root_name else f"attached to {declared[name]}"
            raise BuilderRefused(
                f"panel {name} is declared twice ({first}, and attached to {to}); a panel has one parent"
            )
        declared[name] = to
        kind = get_kind(a.get("kind", "panel"))
        _keys(a, kind.fields, f"{name} (kind {kind.name})")
        node = Node(name, kind.name, parent=to, role=kind.role, face_kind=kind.face_kind, attachment=name)
        node.chain, node.order = chain, i + 1
        node.mode = _mode(a.get("dims", mode), f"{name}.dims")
        pending.append((node, a, kind))
        nodes[name] = node

    # --- the tree: every parent exists, no cycles
    for node, _a, _k in pending:
        if node.parent not in nodes:
            raise BuilderRefused(
                f"{node.name} attaches to {node.parent!r}, which isn't a panel here; panels: {', '.join(nodes)}"
            )
    for node, _a, _k in pending:
        seen = [node.name]
        cur = nodes[node.parent]  # type: ignore[index]
        while cur.parent is not None:
            if cur.name in seen:
                loop = seen[seen.index(cur.name) :] + [cur.name]
                raise BuilderRefused(f"these panels attach to each other in a loop: {' -> '.join(loop)}")
            seen.append(cur.name)
            cur = nodes[cur.parent]
        if cur.name != root_name:
            raise BuilderRefused(f"{node.name} doesn't hang from the root {root_name}")

    pc.nodes = nodes
    for node, a, kind in pending:
        parent = nodes[node.parent]  # type: ignore[index]
        _common(node, a, parent, kind, pc)
        kind.parse(a, node, pc)

    # --- kinds may make several faces from one attachment
    expanded: dict[str, Node] = {root_name: root}
    made: dict[str, list[str]] = {}
    for node, _a, kind in pending:
        faces = kind.expand(node, pc)
        made[node.name] = [f.name for f in faces]
        for f in faces:
            if f.name in expanded or (f.name in declared and f.name not in made[node.name]):
                raise BuilderRefused(f"{node.name} makes a face named {f.name}, which another panel already uses")
            expanded[f.name] = f
    if len(expanded) > MAX_PANELS:
        raise BuilderRefused(f"a builder part has at most {MAX_PANELS} panels; this one makes {len(expanded)}")
    for f in expanded.values():
        if f.parent is not None and f.parent not in expanded:
            raise BuilderRefused(
                f"{f.name} attaches to {f.parent}, which makes several faces ({', '.join(made[f.parent])}); "
                "attach it to one of them"
            )
    expanded = _parents_first(expanded)

    corners = _corners(raw.get("corners"), expanded, pc)
    sequence, given = _sequence(raw.get("sequence"), expanded, made)
    needs = sorted({n.kind for n in expanded.values() if not n.is_root and get_kind(n.kind).needs_sequence})
    if needs and not given:
        raise BuilderRefused(
            f"sequence is required for a part with {', '.join(needs)}: the folding order decides what is already "
            "folded when each lock goes in"
        )
    st = Structure(units, flute, pc.k, expanded, corners, sequence, given, resolved, dict(_names(env)), raw)
    st.attachments = made
    return st


def _parents_first(nodes: dict[str, Node]) -> dict[str, Node]:
    """The nodes with every parent before its children (otherwise in the order given)."""
    out: dict[str, Node] = {}
    todo = list(nodes.values())
    while todo:
        ready = [n for n in todo if n.parent is None or n.parent in out]
        for n in ready:
            out[n.name] = n
        todo = [n for n in todo if n.name not in out]
    return out


def _names(env: Env) -> dict[str, float]:
    return {k: v.v for k, v in env.names.items()}


def _chain(ch: Any, i: int) -> list[tuple[dict[str, Any], str | None]]:
    """A wrap chain: a run of panels, each on the previous one's free edge, all full width."""
    if not isinstance(ch, dict):
        raise BuilderRefused(f"chains[{i}] must be {{to, edge, panels: [{{name, depth}}, ...]}}")
    _keys(ch, CHAIN_KEYS, f"chains[{i}]")
    panels = ch.get("panels")
    if not isinstance(panels, list) or not panels:
        raise BuilderRefused(f"chains[{i}].panels must list the chain's panels in order")
    cid = ch.get("name") if isinstance(ch.get("name"), str) else f"chain{i + 1}"
    out = []
    parent, edge = ch.get("to"), ch.get("edge")
    for j, p in enumerate(panels):
        if not isinstance(p, dict):
            raise BuilderRefused(f"chains[{i}].panels[{j}] must be {{name, depth}}")
        _keys(p, CHAIN_PANEL_KEYS, f"chains[{i}].panels[{j}]")
        a = {"to": parent, "edge": edge, "kind": "panel", "span": "full"}
        for k in ("fold", "angle", "dims"):
            if k in ch:
                a[k] = ch[k]
        a.update(p)
        out.append((a, cid))
        parent, edge = p.get("name"), "free"
    return out


def _common(node: Node, a: dict[str, Any], parent: Node, kind: Any, pc: ParseContext) -> None:
    name = node.name
    edge = a.get("edge")
    allowed = ROOT_EDGES if parent.is_root else PANEL_EDGES
    if edge not in allowed:
        where = "the root" if parent.is_root else f"panel {parent.name}"
        hint = "" if parent.is_root else " (its hinge edge is where it hangs from)"
        raise BuilderRefused(f"{name}.edge must be one of {', '.join(allowed)} on {where}{hint}, got {edge!r}")
    node.edge = edge
    node.span = _span(a.get("span", "full"), name, edge if parent.is_root or edge == "free" else f"panel_{edge}", pc)
    if kind.needs_depth:
        if "depth" not in a:
            raise BuilderRefused(f"{name}.depth is required (how far the panel reaches from {parent.name}'s edge)")
        node.depth_expr = a["depth"]
        node.depth_req = pc.length(a["depth"], f"{name}.depth")
    if kind.needs_fold:
        fold = a.get("fold", "crease")
        if fold not in FOLDS:
            raise BuilderRefused(
                f"{name}.fold must be crease (folds toward the inside) or reverse_crease (toward the outside)"
            )
        node.fold = fold
        angle = pc.number(a.get("angle", 90), f"{name}.angle", 0.0, 180.0, lo_open=True)
        if angle > 90 + 1e-9:
            raise BuilderRefused(
                f"{name}.angle is {angle:g} degrees; a hinge folds at most 90 (to fold a wall back over itself, "
                "attach a kind: rollover on its free edge)"
            )
        node.angle = angle
    node.profile = _profile(a.get("profile", "square"), name, pc)


def _span(v: Any, name: str, edge_kind: str, pc: ParseContext) -> Span:
    if v == "full":
        return Span("full")
    if isinstance(v, dict) and set(v) == {"centred"}:
        return Span("centred", length_expr=v["centred"], length=pc.length(v["centred"], f"{name}.span.centred"))
    if isinstance(v, dict) and "from" in v:
        _keys(v, ("from", "offset", "length"), f"{name}.span")
        ends = EDGE_ENDS[edge_kind]
        if v["from"] not in ends:
            raise BuilderRefused(f"{name}.span.from must be one of {', '.join(ends)} on that edge")
        for k in ("offset", "length"):
            if k not in v:
                raise BuilderRefused(f"{name}.span needs {k} with from")
        return Span(
            "from",
            v["from"],
            v["offset"],
            v["length"],
            pc.length(v["offset"], f"{name}.span.offset", zero=True),
            pc.length(v["length"], f"{name}.span.length"),
        )
    raise BuilderRefused(
        f'{name}.span must be \'full\', {{"centred": length}} or {{"from": end, "offset": length, '
        f'"length": length}}, got {v!r}'
    )


def _profile(v: Any, name: str, pc: ParseContext) -> Profile:
    if v == "square":
        return Profile()
    if v == "tuck" or (isinstance(v, dict) and set(v) == {"tuck"}):
        raise BuilderRefused(
            f"{name}: a tuck isn't a profile; attach a kind: tuck_flap on the panel's free edge (it draws the shop's "
            "tuck profile)"
        )
    if isinstance(v, dict) and len(v) == 1 and "tapered" in v:
        t = v["tapered"]
        if isinstance(t, list):
            if len(t) != 2:
                raise BuilderRefused(f"{name}.profile.tapered takes one angle or [left, right]")
            left, right = t
        elif isinstance(t, dict):
            _keys(t, ("left", "right"), f"{name}.profile.tapered")
            left, right = t.get("left", 0), t.get("right", 0)
        else:
            left = right = t
        lo = pc.number(left, f"{name}.profile.tapered left", 0.0, 80.0)
        ro = pc.number(right, f"{name}.profile.tapered right", 0.0, 80.0)
        return Profile("tapered", lo, ro)
    if isinstance(v, dict) and len(v) == 1 and "rounded" in v:
        return Profile("rounded", radius=pc.length(v["rounded"], f"{name}.profile.rounded"))
    if isinstance(v, dict) and len(v) > MAX_PROFILE_PARAMS:
        raise BuilderRefused(f"{name}.profile has more than {MAX_PROFILE_PARAMS} parameters")
    raise BuilderRefused(
        f'{name}.profile must be \'square\', {{"tapered": degrees}} (or [left, right]) or {{"rounded": radius}}'
    )


def _corners(v: Any, nodes: dict[str, Node], pc: ParseContext) -> list[Corner]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise BuilderRefused("corners must be a list of {between: [a, b], type, ...}")
    if len(v) > MAX_CORNERS:
        raise BuilderRefused(f"a structure can set at most {MAX_CORNERS} corners")
    out: list[Corner] = []
    seen: set[frozenset[str]] = set()
    for i, c in enumerate(v):
        if not isinstance(c, dict):
            raise BuilderRefused(f"corners[{i}] must be an object")
        _keys(c, CORNER_KEYS, f"corners[{i}]")
        pair = c.get("between")
        if not (isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair)):
            raise BuilderRefused(f"corners[{i}].between must name two attached panels")
        a, b = pair
        for x in (a, b):
            if x not in nodes or nodes[x].is_root:
                raise BuilderRefused(f"corners[{i}] names {x!r}, which isn't an attached panel")
        if a == b:
            raise BuilderRefused(f"corners[{i}] names {a} twice")
        key = frozenset((a, b))
        if key in seen:
            raise BuilderRefused(f"the corner between {a} and {b} is given twice")
        seen.add(key)
        t = c.get("type")
        if t not in CORNER_TYPES:
            raise BuilderRefused(f"corners[{i}].type must be one of {', '.join(CORNER_TYPES)}")
        corner = Corner(a, b, t)
        if t == "slot":
            corner.width = pc.length(c.get("width", "3/8in"), f"corner {a}/{b} width")
        elif "width" in c:
            raise BuilderRefused(f"corners[{i}]: width goes with a slot only")
        if t == "relief":
            shape = c.get("shape", "radius")
            if shape not in ("radius", "V"):
                raise BuilderRefused(f"corners[{i}].shape must be radius or V")
            if "size" not in c:
                raise BuilderRefused(f"corners[{i}] needs size: the relief's radius (or the V's half width)")
            corner.shape, corner.size = shape, pc.length(c["size"], f"corner {a}/{b} size")
        elif "shape" in c or "size" in c:
            raise BuilderRefused(f"corners[{i}]: shape and size go with a relief only")
        out.append(corner)
    return out


def default_sequence(nodes: dict[str, Node]) -> list[str]:
    """Panels nearer the root fold first; among equals, the order they were given."""
    depth: dict[str, int] = {}
    for n in nodes.values():
        d, cur = 0, n
        while cur.parent is not None:
            d, cur = d + 1, nodes[cur.parent]
        depth[n.name] = d
    return [
        n.name for n in sorted((n for n in nodes.values() if not n.is_root), key=lambda n: (depth[n.name], n.order))
    ]


def _sequence(v: Any, nodes: dict[str, Node], made: dict[str, list[str]] | None = None) -> tuple[list[str], bool]:
    """The folding order. Naming an attachment that made several faces (a rollover, a pair of tabs) names
    all of them, in the order it made them."""
    made = made or {}
    default = default_sequence(nodes)
    if v is None:
        return default, False
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise BuilderRefused("sequence must list panel names in folding order")
    for x in v:
        if x not in nodes and x not in made:
            raise BuilderRefused(f"sequence names {x!r}, which isn't a panel here")
        if x in nodes and nodes[x].is_root:
            raise BuilderRefused(f"sequence names the root {x}; it doesn't fold")
    dup = sorted({x for x in v if v.count(x) > 1})
    if dup:
        raise BuilderRefused(f"sequence lists {', '.join(dup)} more than once")
    out: list[str] = []
    for x in v:
        for f in made.get(x, [x]):
            if f not in out:
                out.append(f)
    return out + [n for n in default if n not in out], True
