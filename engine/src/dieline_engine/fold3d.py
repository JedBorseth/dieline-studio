"""The 3D fold preview: a part's faces and hinges as a scene the app (three.js)
and the agent's picture (render.py) fold up (docs/DESIGN-SYSTEM.md, "UI / 3D
fold preview" and "Fold model").

Everything comes from the face map the engine drew; nothing here is given by an
agent. Visualisation only: no collision or assembly checks (the panel
builder's fold model owns those), plus one measurement, the inside size of the
folded part, for the preview's readout.

**Frame.** Every outline is in the flat blank's frame (inches): x and y as
drawn, z out of the drawing. The board lies between z = -CAL and z = 0, so the
drawn surface is z = 0. On an inside-up drawing (every standard) that's the
inside surface; on an outside-up one it's the outside. A face's world position
is a 4x4 transform (row-major, 16 numbers) of that flat frame.

**Hinges.** A child face turns about a line parallel to its score:

- `crease` folds it toward the inside surface, `reverse_crease` toward the
  outside, by `target_angle` degrees when assembled.
- The line sits inside the board, IL from the surface the fold compresses
  (the inside for a crease). So at 90 degrees the inside surfaces meet IL in
  from the score on each panel, as the geometry contract says, and the
  outside corner is CAL - IL out from it. This is a rigid fold: it honours IL
  exactly and gives an outside gain of CAL - IL; where a board's OG differs,
  the scene's notes say so.
- Each hinge carries a unit `axis` and a `pivot` (both in the flat frame): the
  child's transform is its parent's times a rotation of `angle` degrees about
  that line (right-handed), with the axis chosen so a positive angle moves the
  child the way it folds. Transforms compose down the hinge tree from the root.

**Sequence.** `steps` lists hinge ids that fold together, in order. A fold
slider at t in [0, 1] gives step k the progress clamp(t * n - k, 0, 1). The
face map's `sequence` (the panel builder's) wins; otherwise the standards fold
the body first, then each end's inner flaps, then its outer flaps.

**Shown angle.** Flaps that close over other flaps are shown tilted by just
enough to clear the layers under them (`shown_angle`), so the closed box
doesn't draw two flaps in one plane. The measurement uses the target angles.

**Partitions.** A piece is one flat face with its exact outline (slots
included). The scene also carries the assembled set: every piece of the set
crossed at its slots, from the set's own plan (wall positions and drop-in
clearance), in the box frame (x along the long axis, y the short, z up).
"""

from __future__ import annotations

import logging
import math
from typing import Any

from .boards import Board, get_board
from .geometry import Arc, Dieline, LineType, Point, Segment

Vec3 = tuple[float, float, float]
Mat = tuple[float, ...]  # 4x4, row-major

SCENE_VERSION = 1
TOL = 1e-5
log = logging.getLogger(__name__)
LIFT_KINDS = ("hole", "artwork")  # interior cut loops shown as holes

IDENTITY: Mat = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


# ------------------------------------------------------------------ 3D maths


def mat_mul(a: Mat, b: Mat) -> Mat:
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4))


def rotation(pivot: Vec3, axis: Vec3, degrees: float) -> Mat:
    """Rotation by `degrees` (right-handed) about the line through `pivot` along the unit `axis`."""
    x, y, z = axis
    t = math.radians(degrees)
    c, s, C = math.cos(t), math.sin(t), 1 - math.cos(t)
    r = (
        (c + x * x * C, x * y * C - z * s, x * z * C + y * s),
        (y * x * C + z * s, c + y * y * C, y * z * C - x * s),
        (z * x * C - y * s, z * y * C + x * s, c + z * z * C),
    )
    px, py, pz = pivot
    # p' = R (p - pivot) + pivot
    tx = px - (r[0][0] * px + r[0][1] * py + r[0][2] * pz)
    ty = py - (r[1][0] * px + r[1][1] * py + r[1][2] * pz)
    tz = pz - (r[2][0] * px + r[2][1] * py + r[2][2] * pz)
    return (*r[0], tx, *r[1], ty, *r[2], tz, 0.0, 0.0, 0.0, 1.0)


def apply(m: Mat, p: Vec3) -> Vec3:
    x, y, z = p
    return (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
        m[8] * x + m[9] * y + m[10] * z + m[11],
    )


def apply_dir(m: Mat, v: Vec3) -> Vec3:
    x, y, z = v
    return (m[0] * x + m[1] * y + m[2] * z, m[4] * x + m[5] * y + m[6] * z, m[8] * x + m[9] * y + m[10] * z)


def dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: Vec3, b: Vec3) -> Vec3:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def step_progress(t: float, k: int, n: int) -> float:
    """How far step k of n has folded when the whole sequence is at t (0..1)."""
    if n <= 0:
        return 1.0
    return min(1.0, max(0.0, t * n - k))


def transforms(scene: dict[str, Any], t: float = 1.0, *, shown: bool = True) -> dict[str, Mat]:
    """Each face's transform with the sequence at t (0 flat, 1 assembled). shown=False uses the
    target angles (the measurement); True the shown angles (the picture)."""
    steps = scene["steps"]
    n = len(steps)
    progress = {hid: step_progress(t, k, n) for k, ids in enumerate(steps) for hid in ids}
    by_child = {h["child"]: h for h in scene["hinges"]}
    parent_of = {f["id"]: f.get("parent") for f in scene["faces"]}
    out: dict[str, Mat] = {}

    def world(fid: str, depth: int = 0) -> Mat:
        if fid in out:
            return out[fid]
        h = by_child.get(fid)
        if h is None and parent_of.get(fid) in parent_of and depth <= 1000:
            m = world(parent_of[fid], depth + 1)  # one piece of board with its parent (a lock tab): no fold
        elif h is None or depth > 1000:
            m = IDENTITY
        else:
            k = progress.get(h["id"], 1.0)
            angle = (h["shown_angle"] if shown else h["target_angle"]) * h["sign"] * k
            m = mat_mul(world(h["parent"], depth + 1), rotation(tuple(h["pivot"]), tuple(h["axis"]), angle))
            lift = h.get("shown_lift", 0.0) if shown else 0.0
            if lift:  # moved off the face it lands on, along its own z, as it folds
                m = mat_mul(m, (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, lift * k, 0.0, 0.0, 0.0, 1.0))
        out[fid] = m
        return m

    for f in scene["faces"]:
        world(f["id"])
    return out


# ------------------------------------------------------------------ outlines


def _arc_points(s: Arc, tol: float = 0.01) -> list[Point]:
    r = s.radius
    sweep = s.sweep
    step = 2 * math.acos(max(-1.0, min(1.0, 1 - tol / r))) if r > tol else math.pi / 4
    n = max(2, min(96, math.ceil(abs(sweep) / max(step, 1e-3))))
    a0 = math.atan2(s.start[1] - s.center[1], s.start[0] - s.center[0])
    pts = [
        (s.center[0] + r * math.cos(a0 + sweep * i / n), s.center[1] + r * math.sin(a0 + sweep * i / n))
        for i in range(n)
    ]
    return pts + [s.end]


def _points(s: Segment) -> list[Point]:
    return _arc_points(s) if isinstance(s, Arc) else [s.start, s.end]


def _cell(p: Point) -> tuple[int, int]:
    return (math.floor(p[0] / TOL), math.floor(p[1] / TOL))


def closed_loops(segs: list[Segment]) -> list[list[Point]]:
    """Chain segments end to end; keep the chains that close. Arcs are tessellated.

    Ends join when they're within TOL of each other, nearest first: endpoints are binned
    on a TOL grid and each lookup searches the eight neighbouring cells too, so two ends
    that straddle a cell edge still meet."""
    pieces = [_points(s) for s in segs]  # a full circle comes back closed
    loops: list[list[Point]] = []
    cells: dict[tuple[int, int], list[tuple[int, int]]] = {}  # cell -> (piece, end 0 | -1)
    used: set[int] = set()
    for i, pts in enumerate(pieces):
        if math.dist(pts[0], pts[-1]) <= TOL and len(pts) > 2:
            loops.append(pts[:-1])
            used.add(i)
            continue
        for end in (0, -1):
            cells.setdefault(_cell(pts[end]), []).append((i, end))

    def nearest(p: Point) -> tuple[int, int] | None:
        cx, cy = _cell(p)
        best, best_d = None, TOL
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j, end in cells.get((cx + dx, cy + dy), ()):
                    if j in used:
                        continue
                    dd = math.dist(p, pieces[j][end])
                    if dd <= best_d:
                        best, best_d = (j, end), dd
        return best

    for i in range(len(pieces)):
        if i in used:
            continue
        used.add(i)
        chain = list(pieces[i])
        closed = False
        while True:
            hit = nearest(chain[-1])
            if hit is None:
                closed = math.dist(chain[0], chain[-1]) <= TOL
                break
            j, end = hit
            used.add(j)
            pts = pieces[j] if end == 0 else list(reversed(pieces[j]))
            chain += pts[1:]
            if math.dist(chain[0], chain[-1]) <= TOL:
                closed = True
                break
        if closed and len(chain) > 3:
            loops.append(chain[:-1])
    return loops


def _inside(p: Point, poly: list[Point]) -> bool:
    x, y = p
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _area(poly: list[Point]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2


def _r(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_r(x) for x in v]
    return round(v, 6) + 0.0 if isinstance(v, float) else v


# ------------------------------------------------------------------ the scene


def fold_scene(params: Any, d: Dieline) -> dict[str, Any]:
    """The fold scene of one built part (designs.build). Raises ValueError for a part
    without a face map (a raw CF2 has none)."""
    fm = d.faces
    if fm is None:
        raise ValueError("this part has no face map, so there's nothing to fold")
    board = get_board(params.board)
    partition = getattr(params, "style", None) == "partition-slotted"
    side = getattr(fm, "drawing_side", "inside_up")
    inside_up = side != "outside_up"
    cal = board.cal

    outline_ops = {k for k, op in d.ops.items() if op.kind == "outline"}
    faces_out: list[dict[str, Any]] = []
    polys: dict[str, list[Point]] = {}
    notes: list[str] = []
    single = len(fm.faces) == 1
    for f in fm.faces.values():
        poly = list(f.polygon) if len(f.polygon) >= 3 else f.corners_flat()
        if single and outline_ops:  # one face: its exact outline (a partition's slots)
            loops = closed_loops([s for s in d.segments if s.op in outline_ops and s.type == LineType.CUT])
            if loops:
                poly = max(loops, key=lambda lp: abs(_area(lp)))
            else:
                notes.append(_fallback_note(f.id))
        if _area(poly) < 0:
            poly = list(reversed(poly))
        polys[f.id] = poly
        edges = [
            {"a": _r(f.to_flat(e.start)), "b": _r(f.to_flat(e.end)), "kind": e.kind}
            for e in f.edges
            if e.kind in ("cut", "crease")
        ]
        faces_out.append(
            {
                "id": f.id,
                "kind": f.kind,
                "role": f.role,
                "parent": f.parent,
                "hinge": f.hinge,
                "outline": _r(poly),
                "holes": [],
                "edges": edges,
            }
        )
    _attach_holes(d, faces_out, polys, outline_ops)

    hinges_out = []
    for h in fm.hinges.values():
        if h.parent not in polys or h.child not in polys:
            continue
        hg, sure = _hinge(h, polys[h.child], board, inside_up)
        if not sure:
            notes.append(
                f"{h.child}: its outline doesn't lie clearly on one side of its hinge, so the side it folds "
                "from was taken from its area; check the folded picture"
            )
        hinges_out.append(hg)
    steps = _steps(fm, hinges_out)
    _shown_angles(fm, hinges_out, steps, polys, cal)

    roots = [f["id"] for f in faces_out if not f["parent"] or f["parent"] not in polys]
    root = roots[0] if roots else faces_out[0]["id"]
    up, front = _orientation(fm.faces[root], inside_up, upright=bool(getattr(fm, "upright_root", False)))
    if abs(board.og - (cal - board.il)) > 1e-6 and hinges_out:
        notes.append(
            f"rigid folds: the outside corner shows CAL - IL = {cal - board.il:.4g} in out from each score, "
            f"not the board's OG ({board.og:.4g} in)"
        )
    if not partition:
        _glue_lifts(fm, hinges_out, steps, faces_out, inside_up, cal)
    scene: dict[str, Any] = {
        "version": SCENE_VERSION,
        "kind": "partition" if partition else "folding",
        "units": "in",
        "board": board.id,
        "caliper": cal,
        "il": board.il,
        "og": board.og,
        "drawing_side": side,
        "inside_z": 0.0 if inside_up else -cal,
        "board_z": [-cal, 0.0],
        "two_sided": side == "either",  # a partition has no inside or outside
        "root": root,
        "up": list(up),
        "front": list(front),
        "faces": faces_out,
        "hinges": hinges_out,
        "steps": steps,
        "notes": notes,
    }
    if partition:
        from .partitions import plan_set  # noqa: PLC0415

        plan = plan_set(params.set)
        scene["assembly"] = _assembly(params, plan, notes)
        scene["measured"] = _set_measure(plan)
    else:
        expected = expected_reading(params, board)
        scene["measured"] = measure(scene, d.meta.get("inside_in"), expected)
        notes += [e["text"] for e in scene["measured"].get("readings", [])]
    return scene


def _fallback_note(what: str) -> str:
    log.warning("fold scene: couldn't trace %s's outline; showing its rectangle", what)
    return f"couldn't trace {what}'s exact outline (its cut doesn't close), so it's shown as its rectangle"


def _attach_holes(d: Dieline, faces_out: list[dict], polys: dict[str, list[Point]], outline_ops: set[str]) -> None:
    """Closed interior cut loops (features' holes, artwork cut-outs) as holes of the face they lie in.
    Open cuts (a hand flap, a slit) and loops across a crease are left out: a preview, not the die."""
    segs = [
        s
        for s in d.segments
        if s.type == LineType.CUT
        and s.op not in outline_ops
        and (d.ops.get(s.op) is None or d.ops[s.op].kind in LIFT_KINDS)
    ]
    if not segs:
        return
    by_id = {f["id"]: f for f in faces_out}
    for loop in closed_loops(segs):
        if len(loop) < 3:
            continue
        for fid, poly in polys.items():
            inside = sum(1 for p in loop if _inside(p, poly))
            if inside == len(loop):
                hole = loop if _area(loop) < 0 else list(reversed(loop))  # clockwise: a hole
                by_id[fid]["holes"].append(_r(hole))
                break


def _hinge(h: Any, child_poly: list[Point], board: Board, inside_up: bool) -> tuple[dict[str, Any], bool]:
    (x0, y0), (x1, y1) = h.start, h.end
    L = math.hypot(x1 - x0, y1 - y0) or 1.0
    ux, uy = (x1 - x0) / L, (y1 - y0) / L
    nx, ny = -uy, ux
    side, sure = _child_side(child_poly, (x0, y0), (ux, uy), L)
    if side < 0:
        nx, ny = -nx, -ny
    reverse = getattr(h, "fold_sign", "crease") == "reverse_crease"
    toward_up = inside_up != reverse  # the fold moves the child toward flat +z
    fz = 1.0 if toward_up else -1.0
    # Pivot: IL into the board from the surface the fold compresses (z = 0 is the drawn surface).
    pivot_z = -h.il if toward_up else -(board.cal - h.il)
    axis = (ny * fz, -nx * fz, 0.0)  # n x f: a positive turn takes the child from n toward f
    angle = float(getattr(h, "target_angle", 90.0))
    return {
        "id": h.id,
        "parent": h.parent,
        "child": h.child,
        "start": _r(list(h.start)),
        "end": _r(list(h.end)),
        "fold_sign": "reverse_crease" if reverse else "crease",
        "target_angle": angle,
        "shown_angle": angle,
        "sign": 1,
        "axis": _r(list(axis)),
        "pivot": _r([x0, y0, pivot_z]),
        "il": h.il,
        "og": h.og,
        "layer": 0,
    }, sure


def _child_side(poly: list[Point], a: Point, u: tuple[float, float], length: float) -> tuple[int, bool]:
    """Which side of the hinge line the child face lies on (+1: to the left of u), and whether
    that's certain. Points just off the hinge, along its length, are tested for being inside the
    child's outline, so a concave face (or one reaching past the hinge's ends) folds the right way.
    If no probe lands inside either side (the hinge isn't on the outline), the outline's area
    centroid decides."""
    nx, ny = -u[1], u[0]
    eps = max(1e-4, 1e-3 * length)
    votes = 0
    for t in (0.5, 0.3, 0.7, 0.15, 0.85):
        px, py = a[0] + u[0] * length * t, a[1] + u[1] * length * t
        left = _inside((px + nx * eps, py + ny * eps), poly)
        right = _inside((px - nx * eps, py - ny * eps), poly)
        if left != right:
            votes += 1 if left else -1
    if votes:
        return (1 if votes > 0 else -1), True
    cx, cy = _centroid(poly)
    return (1 if (cx - a[0]) * nx + (cy - a[1]) * ny >= 0 else -1), False


def _centroid(poly: list[Point]) -> Point:
    """The outline's area centroid (the vertex average if it has no area)."""
    a = _area(poly)
    if abs(a) < 1e-12:
        return (sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly))
    cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        c = x0 * y1 - x1 * y0
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    return (cx / (6 * a), cy / (6 * a))


def _is_outer(faces: dict, f: Any) -> bool:
    """A flap that closes over the others: the closure's outer flaps, or (full overlap, CSSC,
    where outer isn't defined) the side panels' flaps."""
    if f.outer is not None:
        return bool(f.outer)
    panel = faces.get(f.panel or "")
    return panel is not None and panel.role == "side"


def _steps(fm: Any, hinges: list[dict[str, Any]]) -> list[list[str]]:
    by_child = {h["child"]: h["id"] for h in hinges}
    if not hinges:
        return []
    seq = getattr(fm, "sequence", None)
    if seq:
        steps: list[list[str]] = []
        named: set[str] = set()
        for item in seq:
            ids = [by_child[f] for f in ([item] if isinstance(item, str) else item) if f in by_child]
            ids = [i for i in ids if i not in named]
            named.update(ids)
            if ids:
                steps.append(ids)
        rest = [h["id"] for h in hinges if h["id"] not in named]
        return ([rest] if rest else []) + steps
    faces = fm.faces
    body: list[str] = []
    ends: dict[str, list[list[str]]] = {}
    exts: list[dict[str, Any]] = []
    for h in hinges:
        f = faces[h["child"]]
        if f.kind == "flap" and f.end:
            ends.setdefault(f.end, [[], []])[1 if _is_outer(faces, f) else 0].append(h["id"])
        elif f.kind == "lug_ext":
            exts.append(h)
        else:
            body.append(h["id"])
    steps = [body] if body else []
    flap_steps = []
    for end in ("bottom", "top"):
        for group in ends.get(end, []):
            if group:
                flap_steps.append(group)
    steps += flap_steps
    # A lug extension is glued to P1's flap: it folds with the flap on its line.
    hinge_by_id = {h["id"]: h for h in hinges}
    for h in exts:
        y = h["start"][1]
        placed = False
        for group in flap_steps:
            if any(
                abs(hinge_by_id[i]["start"][1] - y) < 1e-6 and abs(hinge_by_id[i]["end"][1] - y) < 1e-6 for i in group
            ):
                group.append(h["id"])
                placed = True
                break
        if not placed and steps:
            steps[0].append(h["id"])
        elif not placed:
            steps.append([h["id"]])
    return steps


def _shown_angles(fm: Any, hinges: list[dict], steps: list[list[str]], polys: dict, cal: float) -> None:
    """Flaps closing over earlier flaps of the same end are tilted just enough to clear them."""
    faces = fm.faces
    by_id = {h["id"]: h for h in hinges}
    seen_layers: dict[str, int] = {}
    for group in steps:
        # Per face: within one step, an end's inner flaps take one layer and its outer flaps the next,
        # so a sequence that folds them together still doesn't draw two flaps in one plane.
        tiers: dict[str, list[list[dict]]] = {}
        for i in group:
            h = by_id[i]
            f = faces[h["child"]]
            if f.kind == "flap" and f.end:
                tiers.setdefault(f.end, [[], []])[1 if _is_outer(faces, f) else 0].append(h)
        for end, (inner, outer) in tiers.items():
            for tier in (inner, outer):
                if not tier:
                    continue
                layer = seen_layers.get(end, -1) + 1
                seen_layers[end] = layer
                for h in tier:
                    h["layer"] = layer
                    if layer:
                        reach = _reach(h, polys[h["child"]])
                        tilt = math.degrees(math.atan2(layer * cal, max(reach, cal)))
                        h["shown_angle"] = round(max(0.0, h["target_angle"] - tilt), 4)


def _glue_lifts(
    fm: Any, hinges: list[dict], steps: list[list[str]], faces: list[dict], inside_up: bool, cal: float
) -> None:
    """Glued faces fold into the plane of the face they're glued to (rigid folds can't make room
    for them): shown, each is lifted onto that face's inside or outside surface, per its glue
    landing. A glue lug lands on the body panel with the landing (P1); a lug extension on the
    flap with a landing on its own hinge line (P1's flap at that end), whose shown angle it takes
    so the two stay parallel."""
    landing: dict[str, str] = {}
    for f in fm.faces.values():
        for k in f.keepouts:
            if k.kind == "glue_landing":
                landing[f.id] = k.side
    if not landing:
        return
    by_child = {h["child"]: h for h in hinges}
    outlines = {f["id"]: f["outline"] for f in faces}
    probe = {"faces": faces, "hinges": hinges, "steps": steps}
    sgn = 1.0 if inside_up else -1.0

    def on_line(a: dict, b: dict) -> bool:
        return all(abs(p[1] - a["start"][1]) < 1e-6 for p in (b["start"], b["end"])) and all(
            abs(p[1] - b["start"][1]) < 1e-6 for p in (a["start"], a["end"])
        )

    def lift(h: dict, target: str) -> None:
        mats = transforms(probe, 1.0, shown=True)  # the shown pose, with every lift set so far
        mt, ml = mats[target], mats[h["child"]]
        n = apply_dir(mt, (0.0, 0.0, sgn))  # the landing face's inside normal
        own = apply_dir(ml, (0.0, 0.0, 1.0))
        if abs(abs(dot(own, n)) - 1) > 1e-6:
            return  # not parallel when folded: nothing to lift
        p0 = outlines[target][0]
        a = sorted(dot(apply(mt, (p0[0], p0[1], z)), n) for z in (0.0, -cal))
        b = sorted(dot(apply(ml, (q[0], q[1], z)), n) for q in outlines[h["child"]] for z in (0.0, -cal))
        shift = a[1] - b[0] if landing[target] == "inside" else a[0] - b[-1]
        h["shown_lift"] = round(shift * dot(own, n), 6)

    kinds = {fid: f.kind for fid, f in fm.faces.items()}
    for h in hinges:  # lugs first: an extension hangs from its lug, so it moves with the lug's lift
        if kinds.get(h["child"]) == "lug":
            body = [t for t in landing if kinds.get(t) == "body"]
            if len(body) == 1:
                lift(h, body[0])
            elif len(body) > 1:
                # Multiple glue flaps (e.g. 4-corner glued tray): pick the closest parallel landing face.
                mats = transforms(probe, 1.0, shown=True)
                ml = mats[h["child"]]
                own = apply_dir(ml, (0.0, 0.0, 1.0))
                cl = outlines[h["child"]]
                lc = apply(ml, (sum(p[0] for p in cl) / len(cl), sum(p[1] for p in cl) / len(cl), 0.0))
                best_t, best_d = None, math.inf
                for t in body:
                    mt = mats[t]
                    n = apply_dir(mt, (0.0, 0.0, sgn))
                    if abs(abs(dot(own, n)) - 1) > 1e-6:
                        continue
                    ct = outlines[t]
                    tc = apply(mt, (sum(p[0] for p in ct) / len(ct), sum(p[1] for p in ct) / len(ct), 0.0))
                    dist = math.dist(lc, tc)
                    if dist < best_d:
                        best_t, best_d = t, dist
                if best_t is not None:
                    lift(h, best_t)
    for h in hinges:
        if kinds.get(h["child"]) != "lug_ext":
            continue
        flap = next(
            (by_child[t] for t in landing if kinds.get(t) == "flap" and t in by_child and on_line(by_child[t], h)),
            None,
        )
        if flap is None:
            continue
        h["shown_angle"], h["layer"] = flap["shown_angle"], flap["layer"]
        lift(h, flap["child"])


def _reach(h: dict, poly: list[Point]) -> float:
    (x0, y0), (x1, y1) = h["start"], h["end"]
    L = math.hypot(x1 - x0, y1 - y0) or 1.0
    return max(abs((p[0] - x0) * (y1 - y0) - (p[1] - y0) * (x1 - x0)) / L for p in poly)


def _orientation(root: Any, inside_up: bool, *, upright: bool = False) -> tuple[Vec3, Vec3]:
    """The box's up and front (toward the viewer), in the flat frame. An upright root
    (a body panel, a partition piece, or a builder wall-ring root) has its face frame's +y up
    and is seen from outside; a lying root (a builder base) has the inside up and its front
    edge toward the viewer."""
    inside_n = (0.0, 0.0, 1.0 if inside_up else -1.0)
    if upright or root.kind in ("body", "piece", "wall"):
        up = (root.y_axis[0], root.y_axis[1], 0.0)
        front = (-inside_n[0], -inside_n[1], -inside_n[2])
        return up, front
    return inside_n, (-root.y_axis[0], -root.y_axis[1], 0.0)


# ------------------------------------------------------------------ the measurement


def expected_reading(params: Any, board: Board) -> dict[str, Any] | None:
    """What the fold model should read for a standard, from the standard's own formulas (its
    blank, rebuilt by the style) under the IL rule: each ring panel's inside span is its score-to-
    score width less IL at both scores; the depth is the body's score-to-score height less IL at
    each flap score (an open end has none). None for a part that isn't a standard."""
    from .styles import STYLES  # noqa: PLC0415

    style = STYLES.get(getattr(params, "style", None) or "")
    if style is None or not hasattr(params, "dims_in"):
        return None
    opts = style.resolve_options(params.options)
    dims = params.dims_in()
    blank, _ = style.build(
        dims.length, dims.width, dims.depth, board, **{k: v for k, v in opts.items() if k not in ("use", "flute")}
    )
    if not hasattr(blank, "panels"):
        # Telescope tray/lid blank: center panel + 4 walls (open top/bottom).
        c_l = blank.center_length - 2 * board.il
        c_w = blank.center_width - 2 * board.il
        spans = sorted((c_l, c_w), reverse=True)
        depth = blank.wall_depth - board.il
        l_why = (
            f"centre length is {_signed(blank.center_length - dims.length)} over L score to score, "
            "less IL at each wall score"
        )
        w_why = (
            f"centre width is {_signed(blank.center_width - dims.width)} over W score to score, "
            "less IL at each wall score"
        )
        d_why = (
            f"wall depth is {_signed(blank.wall_depth - dims.depth)} over D score to edge, less IL at the base score"
        )
        return {
            "inside_in": {
                "length": round(spans[0], 6),
                "width": round(spans[1], 6),
                "depth": round(depth, 6),
            },
            "why": {"length": l_why if c_l >= c_w else w_why, "width": w_why if c_l >= c_w else l_why, "depth": d_why},
            "source": f"{style.standard} formulas, {board.id} (CAL {board.cal:g}, IL {board.il:g})",
        }
    if len(blank.panels) < 4:
        # Half-blank (e.g. Reg_Gli_Ext_2pc): two panels don't form a closed ring on their own.
        return None
    spans = sorted((blank.panels[1] - 2 * board.il, blank.panels[2] - 2 * board.il), reverse=True)
    folds = int(bool(blank.top)) + int(bool(blank.bottom))
    ring = (
        "each panel is raw + CAL score to score, and a rigid fold takes IL at both its scores: CAL - 2 x IL = "
        f"{_signed(board.cal - 2 * board.il)}"
    )
    depth_why = f"its body is {_signed(blank.body - dims.depth)} over D score to score" + (
        f", less IL at each of its {folds} flap scores" if folds > 1 else ", less IL at its flap score" if folds else ""
    )
    return {
        "inside_in": {
            "length": round(spans[0], 6),
            "width": round(spans[1], 6),
            "depth": round(blank.body - folds * board.il, 6),
        },
        "why": {"length": ring, "width": ring, "depth": depth_why},
        "source": f"{style.standard} formulas, {board.id} (CAL {board.cal:g}, IL {board.il:g})",
    }


def _signed(x: float) -> str:
    from .checks import fmt_in  # noqa: PLC0415

    return ("+" if x > 1e-9 else "") + fmt_in(round(x, 6))


WORDS = {"length": "long", "width": "wide", "depth": "deep"}


def measure(scene: dict[str, Any], requested: Any = None, expected: dict[str, Any] | None = None) -> dict[str, Any]:
    """The folded part's inside size, measured from the fold model at the target angles:
    between the inside surfaces of opposite faces along the box's three axes. A side with
    no face across it (an open top) is measured to the furthest inside point there."""
    up = tuple(scene["up"])
    front = tuple(scene["front"])
    right = cross(up, front)
    axes = {"across": right, "front_back": front, "up": up}
    mats = transforms(scene, 1.0, shown=False)
    z_in = scene["inside_z"]
    sgn = 1.0 if scene["drawing_side"] != "outside_up" else -1.0
    planes: list[tuple[Vec3, Vec3, list[Vec3]]] = []  # (inside normal, a point, its points)
    for f in scene["faces"]:
        if f["kind"] in ("lug", "lug_ext"):
            continue  # glued to another face: not a wall of its own
        m = mats[f["id"]]
        n = apply_dir(m, (0.0, 0.0, sgn))
        pts = [apply(m, (p[0], p[1], z_in)) for p in f["outline"]]
        planes.append((n, pts[0], pts))
    spans: dict[str, float | None] = {}
    open_sides: list[str] = []
    cal = float(scene.get("caliper", 0.0))
    for name, a in axes.items():
        every = [dot(q, a) for _, _, pts in planes for q in pts]
        if not every:
            spans[name] = None
            continue
        lo_e, hi_e = min(every), max(every)
        mid = (lo_e + hi_e) / 2
        band_e = max(6.0 * cal, 0.25)
        check_interior = (hi_e - lo_e) > 2.0 * band_e
        lows: list[float] = []
        highs: list[float] = []
        for n, p, _ in planes:
            dn = dot(n, a)
            if abs(dn) <= 0.999:
                continue
            pos = dot(p, a)
            if check_interior and (lo_e + band_e < pos < hi_e - band_e):
                continue  # interior divider (e.g. QUADLOCK P6), not an enclosing wall
            if dn > 0.999:
                if pos <= mid + 1e-6:
                    lows.append(pos)
                else:
                    # 180-degree folded inner wall on the high side: its outside surface faces the interior.
                    highs.append(pos - cal)
            else:
                if pos >= mid - 1e-6:
                    highs.append(pos)
                else:
                    lows.append(pos + cal)
        lo = max(lows) if lows else min(every)
        hi = min(highs) if highs else max(every)
        if not lows or not highs:
            open_sides.append(name)
        spans[name] = round(hi - lo, 6)
    across, fb, depth = spans["across"], spans["front_back"], spans["up"]
    horiz = [v for v in (across, fb) if v is not None]
    out: dict[str, Any] = {
        "inside_in": {
            "length": max(horiz) if horiz else None,
            "width": min(horiz) if len(horiz) == 2 else None,
            "depth": depth,
        },
        "spans_in": spans,
        "open": open_sides,
        "how": "between opposite inside surfaces of the folded faces, at the target angles (rigid folds, "
        "IL from each score)",
    }
    if isinstance(requested, dict):
        req = {k: requested.get(k) for k in ("length", "width", "depth")}
        out["requested_in"] = req
        out["difference_in"] = {
            k: round(out["inside_in"][k] - v, 6)
            for k, v in req.items()
            if isinstance(v, (int, float)) and out["inside_in"].get(k) is not None
        }
        if expected:
            out["expected_in"] = expected["inside_in"]
            out["expected_from"] = expected["source"]
            out["readings"] = _readings(out["difference_in"], req, expected)
    return out


def _readings(diff: dict[str, float], req: dict[str, Any], expected: dict[str, Any]) -> list[dict[str, Any]]:
    """Each difference from the request, said plainly: the standard's own allowance under rigid
    folds (what the formulas predict), or, when the fold model reads something else, a difference
    to check."""
    out = []
    for k, d in diff.items():
        want = expected["inside_in"].get(k)
        if want is None or not isinstance(req.get(k), (int, float)):
            continue
        predicted = want - req[k]
        if abs(d) <= 1e-4 and abs(predicted) <= 1e-4:
            continue
        if abs(d - predicted) <= 1e-4:
            summary = (
                f"reads {_signed(d)} {WORDS[k]}: the standard's {k} allowance under rigid folds, not a build error"
            )
            text, explained = f"{summary} ({expected['why'][k]})", True
        else:
            summary = (
                f"reads {_signed(d)} {WORDS[k]}, but the standard's formulas under rigid folds predict "
                f"{_signed(predicted)}: check the design"
            )
            text, explained = summary, False
        out.append(
            {"dimension": k, "difference_in": round(d, 6), "explained": explained, "summary": summary, "text": text}
        )
    return out


# ------------------------------------------------------------------ partitions


def _assembly(params: Any, plan: Any, notes: list[str]) -> dict[str, Any]:
    """Every piece of the set at its place in the box, crossed at the slots (box frame: x long, y short, z up)."""
    from .styles import partitions as drawing  # noqa: PLC0415

    spec = plan.spec
    pieces = []
    for p in plan.pieces:
        d = drawing.draw(p.role, p)
        loops = closed_loops([s for s in d.segments if s.type == LineType.CUT])
        if loops:
            outline = max(loops, key=lambda lp: abs(_area(lp)))
        else:
            outline = [(0, 0), (p.length, 0), (p.length, p.height), (0, p.height)]
            notes.append(_fallback_note(f"the {p.role} piece"))
        if _area(outline) < 0:
            outline = list(reversed(outline))
        mats = []
        for w in p.walls:
            if p.axis == "long":
                # piece x along the box's long axis, its face across the short axis
                ox, oy = spec.clearance_long / 2, plan.positions_short[w]
                m = (1.0, 0.0, 0.0, ox, 0.0, 0.0, 1.0, oy, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
            else:
                ox, oy = plan.positions_long[w], spec.clearance_short / 2
                m = (0.0, 0.0, 1.0, ox, 1.0, 0.0, 0.0, oy, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
            mats.append(_r(list(m)))
        pieces.append(
            {
                "role": p.role,
                "axis": p.axis,
                "outline": _r(outline),
                "board_z": [-p.cal / 2, p.cal / 2],
                # Where the crossing pieces pass through it (its slot centres, along x): a renderer
                # without a depth buffer splits the piece here so no two polygons interpenetrate.
                "crossings": [round(sl.centre, 6) for sl in p.slots],
                "transforms": mats,
                "this_part": p.role == params.role,
            }
        )
    return {
        "frame": "box",
        "up": [0.0, 0.0, 1.0],
        "front": [0.0, -1.0, 0.0],
        "box_inside_in": {"long": round(plan.box_long, 6), "short": round(plan.box_short, 6)},
        "pieces": pieces,
    }


def _set_measure(plan: Any) -> dict[str, Any]:
    lo, so, ho = plan.outside
    return {
        "set_outside_in": {"length": round(lo, 6), "width": round(so, 6), "height": round(ho, 6)},
        "box_inside_in": {"length": round(plan.box_long, 6), "width": round(plan.box_short, 6)},
        "how": "the assembled set's envelope from its plan (piece lengths and the taller piece)",
    }
