"""The builder pipeline: structure → allowances → flat blank → fold model → face map → summary.

    parse (structure.py)            the tree of panels, refused outside the vocabulary
    solve (allowance.py), pass 1    score sizes with the fold terms only
    fold (fold.py)                  the stacks at each fold end → wrapped layers
    solve, pass 2                   with the layers; a layer the fold model can't separate from its
                                    wall (it hinges along the same line) isn't counted: it needs flex
    draw (layout.py)                corners, outline, creases, slits
    measure + assemble (fold.py)    the independent check of every requested size, and the motion
    face map (facemap.py)           frames, references and hinges for features and artwork

Every number is recomputed on every build; nothing is carried over from an earlier one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..boards import Board, get_board
from ..checks import CheckResult, fmt_in
from ..geometry import Dieline, LineType
from . import allowance, facemap, layout, locks, structure
from .fold import Assembly, Constraint, FoldModel, Measure, assemble
from .kinds import get_kind, ordered
from .model import BuilderRefused, Structure

MEASURE_TOL = 1e-3  # inches: a measured size this close to its request agrees


@dataclass(slots=True)
class Target:
    panel: str
    dim: str
    value: float  # inches
    label: str
    measured: float = 0.0


@dataclass(slots=True)
class BuiltPart:
    st: Structure
    board: Board
    allowances: list[allowance.Allowance]
    flat: layout.Flat
    model: FoldModel
    measures: list[Measure]
    assembly: Assembly
    constraints: list[Constraint]
    unseparated: list[tuple[str, str, str]] = field(default_factory=list)  # (panel, end, layer)
    targets: list[Target] = field(default_factory=list)
    preset: dict[str, Any] | None = None
    dieline: Dieline | None = None
    locks: list[Any] = field(default_factory=list)  # locks.Lock: each tab or tuck, its opening and how it goes in
    seams: list[dict[str, Any]] = field(default_factory=list)
    wing_locks: list[dict[str, Any]] = field(default_factory=list)


def _layers(st: Structure, m: FoldModel) -> dict[tuple[str, str], dict[str, list[str]]]:
    out = {}
    for node in st.nodes.values():
        if node.mode == "score":
            continue
        for dim in allowance.dims_of(node):
            found = m.layers(node, dim, node.mode)
            if found:
                out[(node.name, dim)] = found
    return out


def solve(params: Any) -> BuiltPart:
    if params.preset:
        from .presets import PRESETS  # noqa: PLC0415

        p = PRESETS.get(params.preset.get("id"))
        if p is not None:
            p.check_ready()
    board = get_board(params.board)
    st = structure.parse(params.structure, board, params.units)
    allowance.solve(st, board)
    _prepare(st, board)
    m = FoldModel(st, layout.place(st), board)
    layers = _layers(st, m)
    unseparated: list[tuple[str, str, str]] = []
    if layers:
        allowance.solve(st, board, layers)
        _prepare(st, board)
        m = FoldModel(st, layout.place(st), board)
        kept: dict[tuple[str, str], dict[str, list[str]]] = {}
        for (panel, dim), ends in layers.items():
            node = st.nodes[panel]
            _p0, _d, walls = m.line(node, dim)
            wall_of = {e: w for e, w, _t in walls}
            for end, names in ends.items():
                wall = wall_of.get(end)
                for z in names:
                    if wall is not None and m.separation(z, wall) < 0.5 * board.cal:
                        unseparated.append((panel, end, z))
                    else:
                        kept.setdefault((panel, dim), {}).setdefault(end, []).append(z)
        if unseparated:
            layers = kept
    allows = allowance.solve(st, board, layers)
    _prepare(st, board)
    name = params.display_name(st)
    flat = layout.draw(st, name)
    model = FoldModel(st, flat.placed, board)
    measures = [
        model.measure(n, dim, "outside" if n.mode == "outside" else "inside")
        for n in st.nodes.values()
        for dim in allowance.dims_of(n)
    ]
    part = BuiltPart(st, board, allows, flat, model, measures, Assembly("none", ""), [], unseparated)
    part.constraints = model.constraints()
    part.preset = params.preset
    for panel, dim, expr, label in params.preset_targets():
        if panel in st.nodes:
            ctx = structure.ParseContext(st.units, structure.env_for(st.units, board, _dims(st)), {})
            v = ctx.length(expr, f"target {panel}.{dim}")
            got = next((x for x in measures if x.panel == panel and x.dim == dim), None)
            if got is None:  # a score-size preset measures every size inside
                got = model.measure(st.nodes[panel], dim, "inside")
            part.targets.append(Target(panel, dim, v, label, got.value))
    for kind in ordered(n.kind for n in st.nodes.values() if not n.is_root):
        kind.finish(part)
    locks.draw(part, part.locks)
    part.assembly = assemble(st, flat.placed, board, part.locks)
    return part


def _prepare(st: Structure, board: Board) -> None:
    """The kinds' say before each flat layout (hinge insets and extensions, computed outlines)."""
    for kind in ordered(n.kind for n in st.nodes.values() if not n.is_root):
        kind.prepare(st, board)


def _dims(st: Structure) -> dict[str, float]:
    return {k: v for k, v in st.names.items() if k in ("L", "W", "D")}


def pattern(st: Structure) -> str:
    kids = [n for n in st.nodes.values() if not n.is_root]
    if not kids:
        return "pad"
    if any(n.kind in ("rollover", "dust_flap", "lock_tab", "tuck_flap") for n in kids):
        return "tray"
    if any(n.chain or (not st.nodes[n.parent].is_root and n.edge == "free") for n in kids):  # type: ignore[index]
        return "wrap"
    return "tray" if all(n.parent == st.root.name for n in kids) else "folded"


def draw(params: Any) -> tuple[Dieline, BuiltPart]:
    part = solve(params)
    d = part.flat.dieline
    d.faces = facemap.build(part.flat, part.model, d)
    for kind in sorted({n.kind for n in part.st.nodes.values() if not n.is_root}):
        for face_id, ko in get_kind(kind).keep_outs(part):
            if face_id in d.faces.faces:
                d.faces.faces[face_id].keepouts.append(ko)
    d.meta = summary(part, d)
    part.dieline = d
    return d, part


def _r(v: float) -> float:
    return round(v, 6)


def cavity(part: BuiltPart) -> dict[str, float] | None:
    """The folded part's inside, when its base has walls on both sides of both axes."""
    root = part.st.root
    by = {(m.panel, m.dim): m for m in part.measures}
    mw, mh = by.get((root.name, "w")), by.get((root.name, "h"))
    if mw is None or mh is None or any(e.wall is None for e in (*mw.ends, *mh.ends)):
        return None
    if root.mode == "outside":
        mw = part.model.measure(root, "w", "inside")
        mh = part.model.measure(root, "h", "inside")
    height = part.model.height_inside()
    if height is None:
        walls = [n for n in part.st.nodes.values() if n.parent == root.name and n.fold]
        hs = [part.model.measure(n, "depth", "inside").value for n in walls]
        height = min(hs) if hs else None
    if height is None:
        return None
    return {"length": _r(mw.value), "width": _r(mh.value), "depth": _r(height)}


def summary(part: BuiltPart, d: Dieline) -> dict[str, Any]:
    st, b = part.st, part.board
    w, h = d.size()
    env = part.model.envelope()
    folds = [
        {
            "panel": n,
            "on": f"{st.nodes[n].parent}.{st.nodes[n].edge}",
            "fold": st.nodes[n].fold,
            "angle": st.nodes[n].angle,
        }
        for n in st.sequence
        if st.nodes[n].fold
    ]
    panels = []
    for n in st.nodes.values():
        p = part.flat.placed[n.name]
        item: dict[str, Any] = {"name": n.name, "kind": n.kind, "role": n.role, "dims": n.mode}
        if n.is_root:
            item["score_in"] = {"w": _r(n.w), "h": _r(n.h)}
            item["requested_in"] = {"w": _r(n.w_req), "h": _r(n.h_req)}
        else:
            item.update(
                parent=n.parent,
                edge=n.edge,
                span=n.span.to_dict() if n.span else None,
                width_in=_r(p.width),
                score_in={"depth": _r(n.depth)},
                requested_in={"depth": _r(n.depth_req)} if n.depth_expr is not None else None,
                profile=n.profile.to_dict(),
            )
            if n.chain:
                item["chain"] = n.chain
        panels.append(item)
    meta: dict[str, Any] = {
        "style": "builder",
        "units": "in",
        "part_units": st.units,
        "board": b.id,
        "board_verified": b.verified,
        "board_source": b.source,
        "cal_in": b.cal,
        "il_in": b.il,
        "og_in": b.og,
        "corrugated": b.corrugated,
        "calibrated": bool(part.preset and _preset_calibrated(part.preset)),
        "provisional": True,
        "pattern": pattern(st),
        "flute_axis": st.flute,
        # Feature and artwork checks read the flute from options, as on the standards (vertical = flat y).
        "options": {"flute": "vertical" if st.flute == "y" else "horizontal"},
        "panels": panels,
        "folds": folds,
        "sequence": list(st.sequence),
        "corners": [c.to_dict() for c in part.flat.corners],
        "allowances": [a.to_dict() for a in part.allowances],
        "measured": [
            {
                "panel": m.panel,
                "dim": m.dim,
                "dims": st.nodes[m.panel].mode,
                "value_in": _r(m.value),
                "ends": [{"end": e.name, "wall": e.wall, "stack": e.stack} for e in m.ends],
            }
            for m in part.measures
        ],
        "inside_in": cavity(part),
        "outside_in": {"x": _r(env[0]), "y": _r(env[1]), "z": _r(env[2])},
        "assembly": {"status": part.assembly.status, "message": part.assembly.message},
        "locks": [lk.to_dict() for lk in part.locks],
        "constraints": [c.to_dict() for c in part.constraints],
        "resolved": st.resolved,
        "builder_scores_in": {
            n.name: ({"w": _r(n.w), "h": _r(n.h)} if n.is_root else {"depth": _r(n.depth)}) for n in st.nodes.values()
        },
        "pointage": 2.0,
        "blank_in": {"width": _r(w), "height": _r(h)},
        "blank_area_sqft": round(w * h / 144, 3),
        "rule_length_in": {
            "cut": round(sum(x.length for x in d.of_type(LineType.CUT)), 4),
            "crease": round(sum(x.length for x in d.of_type(LineType.CREASE)), 4),
        },
        # Anything but a plain rectangle needs a die (the slotter's work isn't modelled for builder parts).
        "die_cut_required": len(st.nodes) > 1,
    }
    if part.preset:
        meta["preset"] = {"id": part.preset.get("id"), "params": part.preset.get("params")}
    if part.targets:
        meta["targets"] = [
            {"panel": t.panel, "dim": t.dim, "label": t.label, "value_in": _r(t.value), "measured_in": _r(t.measured)}
            for t in part.targets
        ]
    if part.seams:
        meta["seams"] = list(part.seams)
    if part.wing_locks:
        meta["wing_locks"] = list(part.wing_locks)
    return meta


def _preset_calibrated(preset: dict[str, Any]) -> bool:
    from .presets import PRESETS  # noqa: PLC0415

    p = PRESETS.get(preset.get("id"))  # type: ignore[arg-type]
    return bool(p and p.calibrated)


# ------------------------------------------------------------------ checks


def checks(part: BuiltPart) -> list[CheckResult]:
    st = part.st
    out: list[CheckResult] = []
    req = {(a.panel, a.dim): a for a in part.allowances}
    bad, good = [], 0
    for m in part.measures:
        a = req[(m.panel, m.dim)]
        if a.mode == "score":
            continue
        if abs(m.value - a.requested) <= MEASURE_TOL:
            good += 1
        else:
            bad.append(
                f"{m.panel} {m.dim}: asked {fmt_in(a.requested)} in {a.mode}, the folded part measures "
                f"{fmt_in(round(m.value, 4))} in"
            )
    if bad:
        out.append(
            CheckResult(
                "builder_measure",
                "warn",
                "the fold model doesn't agree with the request: "
                + "; ".join(bad)
                + " (non-90 degree folds and stacked layers use provisional rules)",
            )
        )
    elif good:
        out.append(
            CheckResult(
                "builder_measure",
                "pass",
                f"the fold model measures all {good} requested size{'s' if good > 1 else ''} as asked",
            )
        )
    else:
        out.append(
            CheckResult("builder_measure", "not_applicable", "every size is given score to score; nothing to convert")
        )
    if part.targets:
        rows = []
        for t in part.targets:
            diff = t.measured - t.value
            rows.append(
                f"{t.label} {fmt_in(t.value)}: measures {fmt_in(round(t.measured, 4))}"
                + ("" if abs(diff) <= MEASURE_TOL else f" ({'+' if diff > 0 else '-'}{fmt_in(round(abs(diff), 4))})")
            )
        pid = (part.preset or {}).get("id")
        from .presets import PRESETS  # noqa: PLC0415

        standard = getattr(PRESETS.get(pid), "standard", None)  # type: ignore[arg-type]
        missed = any(abs(t.measured - t.value) > MEASURE_TOL for t in part.targets)
        msg = f"preset {pid}'s formulas, folded by the generic fold model: " + "; ".join(rows)
        if standard and missed:
            # A shop standard's formulas missing their own targets is how a misread formula would show.
            msg += (
                f". The {standard} formulas and the fold model disagree: confirm against an ArtiosCAD rebuild "
                "before relying on the measured inside (fit links use it)"
            )
        out.append(CheckResult("builder_preset_measure", "warn" if standard and missed else "info", msg))
    a = part.assembly
    if a.status == "none":
        out.append(CheckResult("builder_assembly", "not_applicable", "nothing folds: a flat part"))
    elif a.status == "fits":
        out.append(
            CheckResult(
                "builder_assembly",
                "pass",
                a.message + " (board as its inside surface with a one-caliper band; flex isn't modelled)",
            )
        )
    else:
        out.append(CheckResult("builder_assembly", "warn", a.message))
    if part.unseparated:
        listed = "; ".join(f"{z} at {p}'s {e} end" for p, e, z in part.unseparated[:6])
        out.append(
            CheckResult(
                "builder_layers",
                "warn",
                f"layers the fold model can't stack apart (they fold along the same line as their wall) get no "
                f"wrapped-layer allowance: {listed}. Check the fit by hand",
            )
        )
    for kind in sorted({n.kind for n in st.nodes.values() if not n.is_root}):
        out += get_kind(kind).checks(part)
    out += _corner_sizes(part)
    reverse = [n.name for n in st.nodes.values() if n.fold == "reverse_crease"]
    if reverse:
        out.append(
            CheckResult(
                "builder_reverse",
                "info",
                f"{', '.join(reverse)} fold on reverse creases: blocked for CF2 and the sample table until the reverse "
                "crease rule is verified",
            )
        )
    b = part.board
    if b.source == "artioscad":
        out.append(
            CheckResult("board", "pass", f"{b.id} values from ArtiosCAD (CAL {fmt_in(b.cal)}, IL {fmt_in(b.il)})")
        )
    else:
        word = "inferred from real R&L designs" if b.source == "derived" else "nominal"
        out.append(
            CheckResult(
                "board",
                "warn",
                f"{b.id} CAL {fmt_in(b.cal)}, IL {fmt_in(b.il)} are {word}; the builder's allowances come from them. "
                "Confirm in ArtiosCAD's board library",
            )
        )
    preset = part.preset or {}
    if preset.get("id"):
        from .presets import PRESETS  # noqa: PLC0415

        p = PRESETS.get(preset["id"])
        if p is not None:
            dims = {k: v * st.k for k, v in _dims(st).items()}
            why = p.rule(dims) if all(k in dims for k in ("L", "W", "D")) else None
            out.append(
                CheckResult("length_width", "fail", why)
                if why
                else CheckResult("length_width", "pass", f"preset {p.id}'s own checks pass")
            )
        if p and p.standard:
            out.append(
                CheckResult(
                    "calibration",
                    "warn",
                    f"formulas copied from the {p.standard} standard as a builder preset; not yet verified by an "
                    "ArtiosCAD rebuild",
                )
            )
            return out
    if len(st.nodes) > 1:
        out.append(
            CheckResult(
                "calibration",
                "warn",
                "builder allowances are the generic provisional rules (IL per 90 degree fold, one CAL per wrapped "
                "layer), not calibrated against a shop reference for this pattern",
            )
        )
    return out


# Provisional tooling floors for corners (docs: "Tooling limits"): a slot narrower than the board plus
# 1/32 clearance each side (and never under 1/8) won't open cleanly; a relief tighter than the 1/8 in
# minimum bend radius (or a V with sides under the 1/8 in shortest straight) can't be bent from 2-pt rule.
SLOT_CLEARANCE = 1 / 32
SLOT_FLOOR = 1 / 8
RELIEF_FLOOR = 1 / 8


def _corner_sizes(part: BuiltPart) -> list[CheckResult]:
    cal = part.board.cal
    slot_min = max(cal + 2 * SLOT_CLEARANCE, SLOT_FLOOR)
    small = []
    for c in part.flat.corners:
        if c.type == "slot" and c.width < slot_min - 1e-9:
            small.append(f"{c.a}/{c.b} slot {fmt_in(round(c.width, 4))} in (under {fmt_in(slot_min)} in)")
        if c.type == "relief" and c.size < RELIEF_FLOOR - 1e-9:
            what = "radius" if c.shape == "radius" else "V"
            small.append(f"{c.a}/{c.b} relief {what} {fmt_in(round(c.size, 4))} in (under {fmt_in(RELIEF_FLOOR)} in)")
    if not any(c.type in ("slot", "relief") for c in part.flat.corners):
        return []
    if small:
        return [
            CheckResult(
                "builder_corners",
                "warn",
                "corners too small to cut cleanly: " + "; ".join(small) + ". Limits are provisional: a slot at "
                "least CAL + 2 x 1/32 clearance and 1/8 in, a relief at least the 1/8 in minimum bend radius",
            )
        ]
    return [CheckResult("builder_corners", "pass", f"corner slots at least {fmt_in(slot_min)} in, reliefs 1/8 in")]


def read_back(part: BuiltPart) -> str:
    """The part in plain words, for the agent to restate (system prompt read-back)."""
    st = part.st
    root = st.root
    by = {(m.panel, m.dim): m for m in part.measures}
    req = {(a.panel, a.dim): a for a in part.allowances}

    def size(panel: str, dim: str) -> str:
        a = req[(panel, dim)]
        m = by[(panel, dim)]
        s = f"{fmt_in(round(a.score, 4))} score"
        if a.mode != "score":
            s = f"{fmt_in(round(a.requested, 4))} {a.mode} ({s}; measures {fmt_in(round(m.value, 4))})"
        return s

    bits = [f"base {root.name}: {size(root.name, 'w')} left-right x {size(root.name, 'h')} front-back"]
    for name in st.sequence:
        n = st.nodes[name]
        fold = f"{n.fold.replace('_', ' ')} {n.angle:g} deg" if n.fold else "flat"
        depth = size(name, "depth") if (name, "depth") in req else "-"
        bits.append(f"{name} on {n.parent}'s {n.edge} edge, {fold}, depth {depth}")
    cav = cavity(part)
    inside = (
        f"measured inside {fmt_in(cav['length'])} x {fmt_in(cav['width'])} x {fmt_in(cav['depth'])} in"
        if cav
        else "no closed inside to measure"
    )
    corners = [c for c in part.flat.corners if c.type != "none" or c.given]
    cs = (
        "; corners: "
        + ", ".join(f"{c.a}/{c.b} {c.type}" + (f" {fmt_in(c.width)}" if c.type == "slot" else "") for c in corners)
        if corners
        else ""
    )
    seams_txt = "; seams: " + ", ".join(s["summary"] for s in part.seams) if part.seams else ""
    extra_notes = [
        note
        for kind in sorted({n.kind for n in st.nodes.values() if not n.is_root})
        for note in get_kind(kind).read_back_notes(part)
    ]
    extra_txt = ("; " + "; ".join(extra_notes)) if extra_notes else ""
    locks_parts: list[str] = []
    if part.locks:
        locks_parts.append(_locks_read(part))
    if part.wing_locks:
        locks_parts.extend(lk["summary"] for lk in part.wing_locks)
    locks_str = "; ".join(locks_parts) if locks_parts else "none"
    return (
        f"{pattern(st)}, folds in order: "
        + "; ".join(bits)
        + f"; {inside}; assembly: {part.assembly.message}{cs}{seams_txt}; locks: {locks_str}{extra_txt}; "
        "allowances provisional (not calibrated)"
    )


def _locks_read(part: BuiltPart) -> str:
    if not part.locks:
        return "none"
    out = []
    for lk in part.locks:
        if lk.opening == "slot":
            where = (
                f"a {fmt_in(round(lk.width, 4))} x {fmt_in(round(lk.length, 4))} slot in {lk.mate} "
                f"{fmt_in(round(lk.from_edge, 4))} in from its {lk.near} edge"
                + (", splitting the crease" if lk.splits else "")
            )
        elif lk.opening == "slit":
            where = f"a {fmt_in(round(lk.length, 4))} slit in {lk.mate} {fmt_in(round(lk.from_edge, 4))} in from its {lk.near} edge"
        else:
            where = None
        status = {
            "fits": "seats through the motion",
            "flex": "needs board flex",
            "final": "final pose only",
            "interferes": "interferes: " + lk.note,
        }.get(lk.status, lk.status)
        if where is None:
            out.append(f"{lk.tab} tucks in against {lk.mate or 'nothing'} ({status})")
        else:
            out.append(f"{lk.tab} into {where} ({status})")
    return "; ".join(out)


__all__ = ["BuilderRefused", "BuiltPart", "checks", "draw", "read_back", "solve"]
