"""Changes to a standard (docs/DESIGN-SYSTEM.md, "Changes to a standard").

An override names a face, never a line, and says what it reads and writes:

- `flap_depth(face, depth)`: moves that flap's tip; its slot walls follow.
- `flap_profile(face, rounded(radius) | tapered(angle_deg))`: changes the tip.
  The straight middle stays (and stays notchable).
- `remove_flap(face)`: the hinge becomes a cut, the slot walls are trimmed back
  to the body score, and the face is removed.
- `cut_down(face, cut_by | remaining_height, mode: straight | u_cut(shoulder))`:
  straight removes the panel's top flap and lowers its top, and the exposed
  spans of the neighbouring vertical scores become cuts; a U-cut is a display
  cut-out that keeps the shoulders and the scores.

The engine works on the part's face map and its outline, not on a style's own
formulas, so every slotted style whose face map names body panels, flaps and a
glue lug gets overrides without code of its own. Overrides run between the
standard and the features (the pipeline in "Model"): the outline is edited as
one closed loop, the face map is rebuilt from it, and every summary value is
worked out again from the result.

- Compatibility: `flap_depth` and `flap_profile` combine on one flap (depth
  first); `remove_flap` conflicts with any other override on that flap (a
  `cut_down` removes its panel's top flap, so it counts); two overrides of the
  same kind on one face conflict. The second is refused, naming the first.
- An override that can't be applied any more (a resize left no room for it, a
  style change took its face away) is **stale**: it isn't applied, and it
  blocks export until it's changed or removed. A tool call that adds or changes
  an override refuses instead.
- Every feature and artwork reference is checked again after the overrides,
  including references on faces the override didn't name (cutting down P2
  exposes part of P1's and P3's scores). A reference an override removed or
  changed the meaning of makes the feature stale until it's placed again.

Stored on the part (BoxParams.overrides) as plain JSON, each with a stable id
made by the engine (o1, o2, ...).
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace
from typing import Any

from .expressions import ExpressionError, evaluate
from .faces import Face, FaceMap, _centre, _edges, _keep, attach_edges
from .geometry import Arc, Dieline, Line, LineType, Point

KINDS = ("flap_depth", "flap_profile", "remove_flap", "cut_down")
PROFILES = ("rounded", "tapered")
MODES = ("straight", "u_cut")
MAX_OVERRIDES = 24
TOL = 1e-6

# Limits. The two from the spec (a flap under 1", a lug under 2") warn; the rest refuse geometry
# that would be too small to make and are provisional.
MIN_FLAP_IN = 1.0
MIN_LUG_IN = 2.0
MIN_STRAIGHT_IN = 0.25  # straight tip a profile must leave (notchable), and a U-cut's narrowest opening
MIN_REMAINING_IN = 0.5  # body height a cut-down must leave
MAX_TAPER_DEG = 45.0
U_CORNER = "1/4 in"  # a U-cut's inside corner radius
PROVISIONAL = {
    "min_straight": "1/4 in of straight tip left by a rounded or tapered profile",
    "min_remaining": "1/2 in of body left by a cut-down",
    "u_corner": "1/4 in inside corner radius on a U-cut",
}

FIELDS = {
    "flap_depth": {"depth"},
    "flap_profile": {"profile", "radius", "angle_deg"},
    "remove_flap": set(),
    "cut_down": {"cut_by", "remaining_height", "mode", "shoulder", "corner_radius"},
}
COMMON = {"id", "kind", "face", "label"}


class OverrideError(ValueError):
    """An override's input is wrong, or it conflicts with another: says what to change."""


# ------------------------------------------------------------------ input


def _len_field(item: dict, key: str, what: str, required: bool) -> Any:
    v = item.get(key)
    if v is None:
        if required:
            raise OverrideError(f"{what} needs {key}")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise OverrideError(f"{what}.{key} must be a length: a number, a fraction or an expression")
    if isinstance(v, float) and not math.isfinite(v):
        raise OverrideError(f"{what}.{key} must be finite")
    if isinstance(v, str) and (not v.strip() or len(v) > 200):
        raise OverrideError(f"{what}.{key} must be a length")
    return v


def normalize(item: Any, oid: str | None = None) -> dict[str, Any]:
    """Check one override's shape (its values are checked when it's applied) and fill defaults."""
    if not isinstance(item, dict):
        raise OverrideError("each override must be an object with a kind and a face")
    kind = item.get("kind")
    what = f"override {oid or item.get('id') or '(new)'}"
    if kind not in KINDS:
        raise OverrideError(f"{what}.kind must be one of {', '.join(KINDS)}")
    what = f"{kind} {oid or item.get('id') or '(new)'}"
    unknown = sorted(set(item) - FIELDS[kind] - COMMON)
    if unknown:
        raise OverrideError(
            f"{what} has no field(s) {', '.join(unknown)}; a {kind} takes face"
            + (f", {', '.join(sorted(FIELDS[kind]))}" if FIELDS[kind] else "")
        )
    face = item.get("face")
    if not isinstance(face, str) or not face.strip() or len(face) > 40:
        raise OverrideError(f"{what} needs face: one face id (P2, top_flap_P1, ...); overrides name faces, never lines")
    out: dict[str, Any] = {"kind": kind, "face": face.strip()}
    if oid or item.get("id"):
        out = {"id": oid or item["id"], **out}
    label = item.get("label")
    if label is not None:
        if not isinstance(label, str) or not label.strip() or len(label) > 60:
            raise OverrideError(f"{what}.label must be a short name")
        out["label"] = label.strip()
    if kind == "flap_depth":
        out["depth"] = _len_field(item, "depth", what, True)
    elif kind == "flap_profile":
        profile = item.get("profile")
        if profile not in PROFILES:
            raise OverrideError(f"{what}.profile must be rounded (with radius) or tapered (with angle_deg)")
        out["profile"] = profile
        if profile == "rounded":
            if "angle_deg" in item:
                raise OverrideError(f"{what}: angle_deg is for a tapered profile; a rounded one takes radius")
            out["radius"] = _len_field(item, "radius", what, True)
        else:
            if "radius" in item:
                raise OverrideError(f"{what}: radius is for a rounded profile; a tapered one takes angle_deg")
            a = item.get("angle_deg")
            if isinstance(a, bool) or not isinstance(a, (int, float)) or not math.isfinite(a):
                raise OverrideError(f"{what} needs angle_deg: how far each side leans in, in degrees")
            if not 0 < a <= MAX_TAPER_DEG:
                raise OverrideError(f"{what}.angle_deg must be above 0 and at most {MAX_TAPER_DEG:g}")
            out["angle_deg"] = float(a)
    elif kind == "cut_down":
        given = [k for k in ("cut_by", "remaining_height") if item.get(k) is not None]
        if len(given) != 1:
            raise OverrideError(f"{what} needs exactly one of cut_by and remaining_height")
        out[given[0]] = _len_field(item, given[0], what, True)
        mode = item.get("mode", "straight")
        if mode not in MODES:
            raise OverrideError(f"{what}.mode must be straight or u_cut")
        out["mode"] = mode
        if mode == "u_cut":
            out["shoulder"] = _len_field(item, "shoulder", what, True)
            out["corner_radius"] = _len_field(item, "corner_radius", what, False)
            if out["corner_radius"] is None:
                out["corner_radius"] = U_CORNER
        else:
            extra = [k for k in ("shoulder", "corner_radius") if item.get(k) is not None]
            if extra:
                raise OverrideError(f"{what}: {', '.join(extra)} only apply to mode u_cut")
    return out


def normalize_list(v: Any) -> list[dict[str, Any]]:
    """A part's stored overrides (BoxParams.overrides): ids given or numbered."""
    if v is None:
        return []
    if not isinstance(v, list):
        raise OverrideError("overrides must be a list")
    if len(v) > MAX_OVERRIDES:
        raise OverrideError(f"a part can have at most {MAX_OVERRIDES} overrides")
    given = {x["id"] for x in v if isinstance(x, dict) and isinstance(x.get("id"), str)}
    out, seen, n = [], set(), 0
    for item in v:
        oid = item.get("id") if isinstance(item, dict) else None
        if oid is None:
            n += 1
            while f"o{n}" in seen or f"o{n}" in given:
                n += 1
            oid = f"o{n}"
        if not _is_id(oid):
            raise OverrideError(f"override id {oid!r} isn't an override id (o1, o2, ...)")
        if oid in seen:
            raise OverrideError(f"override {oid} is listed twice")
        seen.add(oid)
        out.append(normalize({k: v for k, v in item.items() if k != "id"}, oid))
    return out


def _is_id(x: Any) -> bool:
    return isinstance(x, str) and len(x) > 1 and x[0] == "o" and x[1:].isdigit()


def upsert(
    existing: list[dict[str, Any]], items: list[Any] | None, remove: list[Any] | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Batch upsert by id, as for features: an item without an id is new, an item with an id
    changes that override (fields not given keep their values), `remove` deletes by id.
    Returns the new list and the ids added or changed."""
    ovs = [copy.deepcopy(o) for o in existing]
    items, remove = items or [], remove or []
    if not isinstance(items, list) or not isinstance(remove, list):
        raise OverrideError("items and remove must be lists")
    by_id = {o["id"]: o for o in ovs}
    for r in remove:
        if r not in by_id:
            raise OverrideError(f"no override {r!r} to remove; overrides: {', '.join(by_id) or 'none'}")
    ovs = [o for o in ovs if o["id"] not in remove]
    by_id = {o["id"]: o for o in ovs}
    n = max([int(o["id"][1:]) for o in existing if _is_id(o.get("id"))] + [0])
    touched: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            raise OverrideError("each override must be an object")
        oid = item.get("id")
        if oid is None:
            n += 1
            oid = f"o{n}"
            new = normalize(item, oid)
            ovs.append(new)
        else:
            if oid not in by_id:
                raise OverrideError(
                    f"no override {oid!r}; overrides: {', '.join(by_id) or 'none'} (leave id out to add a new one)"
                )
            old = by_id[oid]
            if "kind" in item and item["kind"] != old["kind"]:
                raise OverrideError(f"{oid} is a {old['kind']}; remove it and add a {item['kind']} instead")
            merged = {**old, **item}
            if old["kind"] == "cut_down":
                for a, b in (("cut_by", "remaining_height"), ("remaining_height", "cut_by")):
                    if a in item and b not in item:
                        merged.pop(b, None)
                if item.get("mode") == "straight":
                    for k in ("shoulder", "corner_radius"):
                        if k not in item:
                            merged.pop(k, None)
            if old["kind"] == "flap_profile" and "profile" in item:
                for k in ("radius", "angle_deg"):
                    if k not in item:
                        merged.pop(k, None)
            new = normalize(merged, oid)
            ovs[ovs.index(old)] = new
        by_id[oid] = new
        touched.append(oid)
    if len(ovs) > MAX_OVERRIDES:
        raise OverrideError(f"a part can have at most {MAX_OVERRIDES} overrides")
    return ovs, touched


def describe(o: dict[str, Any]) -> str:
    """An override in a designer's words, as the read-back and the design name give it."""
    k, f = o["kind"], o["face"]
    if k == "flap_depth":
        return f"{f} depth {o['depth']}"
    if k == "flap_profile":
        if o["profile"] == "rounded":
            return f"{f} rounded tip, radius {o['radius']}"
        return f"{f} tapered tip, sides in {o['angle_deg']:g} deg"
    if k == "remove_flap":
        return f"{f} removed"
    amount = f"by {o['cut_by']}" if o.get("cut_by") is not None else f"to {o['remaining_height']}"
    if o.get("mode") == "u_cut":
        return f"{f} U-cut {amount}, shoulders {o['shoulder']}"
    return f"{f} cut down {amount}"


# ------------------------------------------------------------------ faces and declarations


def body_panels(fm: FaceMap) -> list[str]:
    return [f for f in fm.selectors.get("body_panels", []) if f in fm.faces]


def slotted_row(fm: FaceMap) -> str | None:
    """Why this part isn't a slotted row overrides can change, or None when it is: body panels P1, P2,
    ... side by side on the flat blank, sharing one top and one bottom, with their flaps on them (each
    flap a rectangle hinged on its panel). A telescope tray or a builder part is walls round a base."""
    from .faces import Face  # noqa: PLC0415, F401

    bodies = body_panels(fm)
    why = "overrides work on slotted styles (body panels P1, P2, ... in a row with flaps); this part isn't one"
    if not bodies or not all(len(b) > 1 and b[0] == "P" and b[1:].isdigit() for b in bodies):
        return why
    faces = [fm.faces[b] for b in bodies]
    f0 = faces[0]
    if any(abs(f.x_axis[1]) > 1e-9 or abs(f.y_axis[0]) > 1e-9 or f.y_axis != f0.y_axis for f in faces):
        return why
    tops = {round(f.to_flat((0.0, f.height))[1], 6) for f in faces}
    bottoms = {round(f.to_flat((0.0, 0.0))[1], 6) for f in faces}
    if len(tops) != 1 or len(bottoms) != 1:
        return why
    spans = sorted((min(x for x, _ in f.corners_flat()), max(x for x, _ in f.corners_flat())) for f in faces)
    if any(abs(a[1] - b[0]) > 1e-6 for a, b in zip(spans, spans[1:])):
        return why
    for f in fm.faces.values():
        if f.kind == "flap" and (f.panel not in bodies or not f.id.rsplit("_", 1)[-1].startswith("P") or f.end is None):
            return why
    return None


def top_flap(fm: FaceMap, panel: str) -> str | None:
    """The flap on a body panel's top on the folded box (an HSC tray's top is its open edge: none)."""
    for f in fm.faces.values():
        if f.kind == "flap" and f.panel == panel and f.end == "top":
            return f.id
    return None


def _neighbours(fm: FaceMap, panel: str) -> list[str]:
    out = []
    for h in fm.hinges.values():
        if h.parent == panel and fm.faces.get(h.child) is not None and fm.faces[h.child].kind in ("body", "lug"):
            out.append(h.child)
        elif h.child == panel and fm.faces.get(h.parent) is not None and fm.faces[h.parent].kind == "body":
            out.append(h.parent)
    return out


def declaration(o: dict[str, Any], fm: FaceMap) -> dict[str, list[str]]:
    """What an override reads and writes: faces, edges, hinges and glue areas."""
    k, f = o["kind"], o["face"]
    face = fm.faces.get(f)
    hinge = face.hinge if face is not None else None
    reads = [f"face:{f}"]
    writes: list[str] = []
    if k == "flap_depth":
        reads.append(f"hinge:{hinge}")
        writes += [f"face:{f}", f"edge:{f}.free_edge", f"edge:{f}.left", f"edge:{f}.right"]
    elif k == "flap_profile":
        reads.append(f"face:{f}.depth")
        writes += [f"edge:{f}.free_edge", f"edge:{f}.left", f"edge:{f}.right"]
    elif k == "remove_flap":
        writes += [f"face:{f}", f"hinge:{hinge}"]
        if face is not None and face.panel:
            writes.append(f"edge:{face.panel}.top")
        if face is not None and face.panel == "P1" and "glue_lug_ext_top" in fm.faces and face.end == "top":
            reads.append("glue:glue_lug_ext_top")
    elif k == "cut_down":
        writes += [f"face:{f}", f"edge:{f}.top"]
        flap = top_flap(fm, f)
        if flap:
            writes += [f"face:{flap}", f"hinge:{fm.faces[flap].hinge}"]
        if o.get("mode", "straight") == "straight":
            for n in _neighbours(fm, f):
                h = next((h for h in fm.hinges.values() if {h.parent, h.child} == {f, n}), None)
                if h is not None:
                    writes.append(f"hinge:{h.id}")
                if fm.faces[n].kind == "lug":
                    writes.append("face:glue_lug")
                    if "glue_lug_ext_top" in fm.faces:
                        writes.append("face:glue_lug_ext_top")
                else:
                    writes.append(f"edge:{n}.{'left' if _side_toward(fm.faces[n], fm.faces[f]) == 'left' else 'right'}")
        if f == "P1" and "glue_lug" in fm.faces:
            reads.append("glue:P1.glue_landing")
    return {"reads": reads, "writes": writes}


def _written_faces(o: dict[str, Any], fm: FaceMap) -> set[str]:
    out = {o["face"]}
    if o["kind"] == "cut_down":
        flap = top_flap(fm, o["face"])
        if flap:
            out.add(flap)
    return out


def check_compatible(overrides: list[dict[str, Any]], fm: FaceMap) -> None:
    """Refuse the first override that conflicts with an earlier one, naming the earlier one."""
    for i, o in enumerate(overrides):
        mine = _written_faces(o, fm)
        for p in overrides[:i]:
            theirs = _written_faces(p, fm)
            both = mine & theirs
            if not both:
                continue
            if {o["kind"], p["kind"]} == {"flap_depth", "flap_profile"} and o["face"] == p["face"]:
                continue  # they combine: depth first, then the profile
            face = sorted(both)[0]
            if o["kind"] == p["kind"] and o["face"] == p["face"]:
                why = f"two {o['kind']} overrides on {face}; change {p['id']} instead"
            elif "remove_flap" in (o["kind"], p["kind"]):
                why = f"{face} is removed, so no other override can change it"
            elif "cut_down" in (o["kind"], p["kind"]):
                cd = o if o["kind"] == "cut_down" else p
                why = f"cutting down {cd['face']} removes {face}, so no other override can change it"
            else:
                why = f"both change {face}"
            raise OverrideError(f"{o['id']} ({describe(o)}) conflicts with {p['id']} ({describe(p)}): {why}")


def _side_toward(f: Face, other: Face) -> str:
    """Which side of body face f (left or right, in its frame) is next to body face `other`."""
    lo, hi = sorted((other.corners_flat()[0][0], other.corners_flat()[1][0]))
    for side in ("left", "right"):
        ln = f.lines[side]
        x = f.to_flat(ln.start)[0]
        if abs(x - lo) <= 1e-5 or abs(x - hi) <= 1e-5:
            return side
    return "left"


# ------------------------------------------------------------------ the outline loop


@dataclass(slots=True)
class _S:
    """One piece of the outline loop: a line, or an arc round `c` (cw in the flat drawing)."""

    a: Point
    b: Point
    c: Point | None = None
    cw: bool = False

    def rev(self) -> _S:
        return _S(self.b, self.a, self.c, not self.cw)


def _eq(p: Point, q: Point, tol: float = 1e-6) -> bool:
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def _on(p: Point, a: Point, b: Point, tol: float = 1e-6) -> bool:
    """p strictly inside the straight segment a-b."""
    L = math.dist(a, b)
    if L <= tol:
        return False
    ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    t = (p[0] - a[0]) * ux + (p[1] - a[1]) * uy
    lat = abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux)
    return lat <= tol and tol < t < L - tol


class Loop:
    def __init__(self, segs: list[_S]) -> None:
        self.s = segs

    @staticmethod
    def of(d: Dieline, op: str) -> Loop:
        segs: list[_S] = []
        for s in d.segments:
            if s.op != op:
                continue
            if isinstance(s, Arc):
                if s.full_circle:
                    raise OverrideError("the outline has a full circle; overrides can't edit it")
                segs.append(_S(s.start, s.end, s.center, s.clockwise))
            else:
                segs.append(_S(s.start, s.end))
        if not segs:
            raise OverrideError("this part has no outline to change")
        for x, y in zip(segs, segs[1:] + segs[:1]):
            if not _eq(x.b, y.a):
                raise OverrideError("this part's outline isn't one closed loop, so overrides can't edit it")
        return Loop(segs)

    def at(self, p: Point) -> int:
        """The index of the piece starting at p; a line with p inside it is split there."""
        for i, s in enumerate(self.s):
            if _eq(s.a, p):
                return i
        for i, s in enumerate(self.s):
            if s.c is None and _on(p, s.a, s.b):
                self.s[i : i + 1] = [_S(s.a, p), _S(p, s.b)]
                return i + 1
        raise OverrideError(f"the outline doesn't pass through ({p[0]:.4f}, {p[1]:.4f}) as the face map says")

    def replace(self, p: Point, q: Point, new: list[_S], removable) -> None:
        """Replace the run of the loop from p to q whose every vertex in between is `removable`
        with `new` (which runs from p to q). Exactly one of the two runs must qualify."""
        self.at(p)
        self.at(q)
        i, j = self.at(p), self.at(q)
        n = len(self.s)
        fwd = [(i + k) % n for k in range((j - i) % n)]
        bwd = [(j + k) % n for k in range((i - j) % n)]

        def ok(idx: list[int]) -> bool:
            return all(removable(self.s[t].b) for t in idx[:-1])

        f_ok, b_ok = ok(fwd), ok(bwd)
        if f_ok == b_ok:
            raise OverrideError("couldn't tell which part of the outline to change (an internal error)")
        if f_ok:
            start, count, segs = i, len(fwd), new
        else:
            start, count, segs = j, len(bwd), [s.rev() for s in reversed(new)]
        rot = self.s[start:] + self.s[:start]
        self.s = segs + rot[count:]

    def merged(self) -> list[_S]:
        """Consecutive collinear lines joined, as the standards draw them."""
        segs = [s for s in self.s if not _eq(s.a, s.b)]
        changed = True
        while changed and len(segs) > 3:
            changed = False
            for i in range(len(segs)):
                a, b = segs[i], segs[(i + 1) % len(segs)]
                if a.c is None and b.c is None and _collinear(a.a, a.b, b.b):
                    segs[i] = _S(a.a, b.b)
                    del segs[(i + 1) % len(segs)]
                    changed = True
                    break
        return segs


def _collinear(a: Point, b: Point, c: Point) -> bool:
    ux, uy = b[0] - a[0], b[1] - a[1]
    vx, vy = c[0] - b[0], c[1] - b[1]
    lu, lv = math.hypot(ux, uy), math.hypot(vx, vy)
    if lu <= 1e-9 or lv <= 1e-9:
        return True
    return abs(ux * vy - uy * vx) / (lu * lv) <= 1e-9 and ux * vx + uy * vy > 0


def _arc(f: Face, a: Point, b: Point, c: Point) -> _S:
    """A quarter arc given in a face frame, in the flat drawing."""
    fa, fb, fc = f.to_flat(a), f.to_flat(b), f.to_flat(c)
    cross = (fa[0] - fc[0]) * (fb[1] - fc[1]) - (fa[1] - fc[1]) * (fb[0] - fc[0])
    return _S(fa, fb, fc, cross < 0)


def _path(f: Face, start: Point, elems: list[tuple]) -> list[_S]:
    """Pieces from a face-frame path: ("L", p) or ("A", p, centre)."""
    out: list[_S] = []
    cur = start
    for e in elems:
        if e[0] == "L":
            if not _eq(cur, e[1], 1e-9):
                out.append(_S(f.to_flat(cur), f.to_flat(e[1])))
        else:
            out.append(_arc(f, cur, e[1], e[2]))
        cur = e[1]
    return out


def _sample(segs: list[_S], n: int = 6) -> list[Point]:
    """The vertices of a run, with arcs sampled (chords lie inside a convex arc, so the polygon errs
    toward the board)."""
    pts: list[Point] = []
    for s in segs:
        pts.append(s.a)
        if s.c is not None:
            a0 = math.atan2(s.a[1] - s.c[1], s.a[0] - s.c[0])
            a1 = math.atan2(s.b[1] - s.c[1], s.b[0] - s.c[0])
            sweep = a1 - a0
            if s.cw:
                while sweep >= 0:
                    sweep -= math.tau
            else:
                while sweep <= 0:
                    sweep += math.tau
            r = math.dist(s.a, s.c)
            for k in range(1, n):
                t = a0 + sweep * k / n
                pts.append((s.c[0] + r * math.cos(t), s.c[1] + r * math.sin(t)))
    return pts


# ------------------------------------------------------------------ records


@dataclass(slots=True)
class Rec:
    id: str
    kind: str
    face: str
    spec: dict[str, Any]
    status: str = "ok"  # ok | stale
    reason: str | None = None
    words: str = ""
    reads: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    values: dict[str, float] = field(default_factory=dict)  # resolved, inches
    removes: list[str] = field(default_factory=list)  # faces it removed

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "label": self.spec.get("label") or self.kind.replace("_", " "),
            "face": self.face,
            "status": self.status,
            "summary": self.words,
            "reads": self.reads,
            "writes": self.writes,
        }
        if self.values:
            out["values_in"] = {k: round(v, 6) for k, v in self.values.items()}
        if self.removes:
            out["removes"] = self.removes
        if self.reason:
            out["reason"] = self.reason
        return out


def _fmt(x: float) -> str:
    from .checks import fmt_in  # noqa: PLC0415

    return fmt_in(x)


# ------------------------------------------------------------------ applying


def apply(d: Dieline, overrides: list[dict[str, Any]], params: Any, board: Any) -> None:
    """Apply a part's overrides to its standard dieline, in place: the outline, the creases, the
    face map and the summary values. Fills d.extras["overrides"] (Rec records)."""
    if not overrides:
        return
    fm = d.faces
    if not isinstance(fm, FaceMap):
        raise OverrideError("this part has no face map, so it can't take overrides")
    from .features import _env  # noqa: PLC0415

    env = _env(params, board)
    k = 1.0 if params.units == "in" else 1 / 25.4
    check_compatible(overrides, fm)
    # The standard's face map as it was, so a feature whose reference an override took away can
    # still be drawn as a ghost where it was (features.py).
    d.extras["faces_before"] = copy.deepcopy(fm)
    before = {(f.id, n): ln.kind for f in fm.faces.values() for n, ln in f.lines.items()}
    recs: list[Rec] = []
    for o in overrides:
        dec = declaration(o, fm)
        recs.append(Rec(o["id"], o["kind"], o["face"], o, words=describe(o), reads=dec["reads"], writes=dec["writes"]))

    def length(v: Any, what: str) -> float:
        try:
            return evaluate(v, env, "length") * k
        except ExpressionError as exc:
            raise OverrideError(f"{what}: {exc}") from None

    # 1. Resolve each override against the unmodified standard. One that can't apply is stale.
    flap_kinds = {"flap_depth", "flap_profile", "remove_flap"}
    not_slotted = slotted_row(fm)
    for r in recs:
        try:
            if not_slotted:
                raise OverrideError(f"{r.id}: {not_slotted}")
            f = fm.faces.get(r.face)
            if r.kind in flap_kinds:
                if f is None or f.kind != "flap":
                    flaps = [x.id for x in fm.faces.values() if x.kind == "flap"]
                    raise OverrideError(
                        f"{r.face} isn't a flap on this part; flaps: {', '.join(flaps) or 'none (this style has none)'}"
                    )
            elif f is None or f.kind != "body":
                raise OverrideError(f"{r.face} isn't a body panel; cut_down takes one of {', '.join(body_panels(fm))}")
            if r.kind == "flap_depth":
                depth = length(r.spec["depth"], f"{r.id} depth")
                if depth <= 1 / 16:
                    raise OverrideError(f"{r.id}: depth {r.spec['depth']} comes to {depth:.4g} in; a flap needs depth")
                r.values["depth"] = depth
            elif r.kind == "flap_profile" and r.spec["profile"] == "rounded":
                rad = length(r.spec["radius"], f"{r.id} radius")
                if rad <= 1 / 32:
                    raise OverrideError(f"{r.id}: radius {r.spec['radius']} comes to {rad:.4g} in; too small to cut")
                r.values["radius"] = rad
            elif r.kind == "cut_down":
                h = f.height
                if r.spec.get("cut_by") is not None:
                    c = length(r.spec["cut_by"], f"{r.id} cut_by")
                else:
                    c = h - length(r.spec["remaining_height"], f"{r.id} remaining_height")
                if c <= 1 / 32:
                    raise OverrideError(f"{r.id}: that cuts {c:.4g} in off {r.face}; a cut-down must remove something")
                if h - c < MIN_REMAINING_IN - TOL:
                    raise OverrideError(
                        f"{r.id}: {r.face} is {_fmt(h)} in tall, so cutting {_fmt(c)} in leaves "
                        f"{_fmt(max(h - c, 0))} in; at least {_fmt(MIN_REMAINING_IN)} in must stay (a provisional limit)"
                    )
                r.values["cut_by"], r.values["remaining_height"] = c, h - c
                if r.spec["mode"] == "u_cut":
                    s = length(r.spec["shoulder"], f"{r.id} shoulder")
                    rad = length(r.spec["corner_radius"], f"{r.id} corner_radius")
                    opening = f.width - 2 * s
                    if s <= 1 / 32:
                        raise OverrideError(f"{r.id}: a U-cut needs shoulders; shoulder comes to {s:.4g} in")
                    if opening < MIN_STRAIGHT_IN - TOL:
                        raise OverrideError(
                            f"{r.id}: {r.face} is {_fmt(f.width)} in wide, so {_fmt(s)} in shoulders leave a "
                            f"{_fmt(max(opening, 0))} in opening; at least {_fmt(MIN_STRAIGHT_IN)} in is needed (a provisional limit)"
                        )
                    if rad < 0 or rad > c + TOL or 2 * rad > opening + TOL:
                        raise OverrideError(
                            f"{r.id}: corner_radius {_fmt(rad)} in must fit the U ({_fmt(c)} in deep, "
                            f"{_fmt(opening)} in wide)"
                        )
                    r.values["shoulder"], r.values["corner_radius"] = s, rad
                else:
                    lug = next((n for n in _neighbours(fm, r.face) if fm.faces[n].kind == "lug"), None)
                    from .styles.slotted import GLUE_TAPER  # noqa: PLC0415

                    if lug is not None and h - c < 2 * GLUE_TAPER + 1 / 16 - TOL:
                        raise OverrideError(
                            f"{r.id}: the glue lug would be {_fmt(h - c)} in long, too short for its "
                            f"{_fmt(GLUE_TAPER)} in tapers"
                        )
        except OverrideError as exc:
            r.status, r.reason = "stale", str(exc)

    # Profiles need the flap's final depth.
    live = [r for r in recs if r.status == "ok"]
    depth_of = {r.face: r.values["depth"] for r in live if r.kind == "flap_depth"}
    for r in live:
        if r.kind != "flap_profile":
            continue
        f = fm.faces[r.face]
        dep = depth_of.get(r.face, f.height)
        if r.spec["profile"] == "rounded":
            rad = r.values["radius"]
            if rad > dep + TOL or f.width - 2 * rad < MIN_STRAIGHT_IN - TOL:
                r.status, r.reason = (
                    "stale",
                    f"{r.id}: a {_fmt(rad)} in radius doesn't fit {r.face} ({_fmt(f.width)} in wide, {_fmt(dep)} in "
                    f"deep) and leave {_fmt(MIN_STRAIGHT_IN)} in of straight tip (a provisional limit)",
                )
        else:
            t = dep * math.tan(math.radians(r.spec["angle_deg"]))
            r.values["taper_in"] = t
            if f.width - 2 * t < MIN_STRAIGHT_IN - TOL:
                r.status, r.reason = (
                    "stale",
                    f"{r.id}: sides leaning in {r.spec['angle_deg']:g} deg over {_fmt(dep)} in leave a "
                    f"{_fmt(max(f.width - 2 * t, 0))} in tip on {r.face}; at least {_fmt(MIN_STRAIGHT_IN)} in is needed "
                    "(a provisional limit)",
                )
    live = [r for r in recs if r.status == "ok"]
    if live:
        _build(d, fm, live, board)
    d.extras["overrides"] = recs

    # 2. What changed: references removed, or whose kind changed, on faces that are still there.
    after = {(f.id, n): ln.kind for f in fm.faces.values() for n, ln in f.lines.items()}
    by_face: dict[str, list[str]] = {}
    for r in live:
        for w in r.writes:
            if w.startswith(("face:", "edge:")):
                fid = w.split(":", 1)[1].split(".")[0]
                by_face.setdefault(fid, [])
                if r.id not in by_face[fid]:
                    by_face[fid].append(r.id)
    _meta(d, fm, recs)
    changed = getattr(fm, "changed", None)
    if changed is None:
        return
    for (fid, name), kind in before.items():
        if fid not in fm.faces:
            continue
        if after.get((fid, name)) != kind:
            ids = by_face.get(fid) or [r.id for r in live]
            key = f"{fid}.{name}"
            changed[key] = sorted(set(changed.get(key, [])) | set(ids), key=_order)


def _order(oid: str) -> int:
    return int(oid[1:]) if _is_id(oid) else 0


def _mark(fm: FaceMap, face: str, side: str, oid: str) -> None:
    """Mark a reference line (and the lines on the same edge) as changed by an override."""
    changed = getattr(fm, "changed", None)
    f = fm.faces.get(face)
    if changed is None or f is None:
        return
    ln = f.lines[side]
    vertical = side in ("left", "right")
    names = [
        n
        for n, x in f.lines.items()
        if x.kind == ln.kind
        and n not in ("centre_x", "centre_y")
        and (
            (vertical and abs(x.start[0] - ln.start[0]) <= 1e-6 and abs(x.end[0] - ln.end[0]) <= 1e-6)
            or (not vertical and abs(x.start[1] - ln.start[1]) <= 1e-6 and abs(x.end[1] - ln.end[1]) <= 1e-6)
        )
    ]
    for n in names:
        key = f"{face}.{n}"
        changed[key] = sorted(set(changed.get(key, [])) | {oid}, key=_order)


def _aliases(f: Face) -> dict[str, tuple[str, str]]:
    """Each side's physical name and kind (top_score, free_edge, ...)."""
    out = {}
    for side in ("top", "bottom", "left", "right"):
        ln = f.lines[side]
        vertical = side in ("left", "right")
        phys = side
        for n, x in f.lines.items():
            if n in ("top", "bottom", "left", "right", "centre_x", "centre_y") or x.kind != ln.kind:
                continue
            same = (
                abs(x.start[0] - ln.start[0]) <= 1e-6 and abs(x.end[0] - ln.end[0]) <= 1e-6
                if vertical
                else abs(x.start[1] - ln.start[1]) <= 1e-6 and abs(x.end[1] - ln.end[1]) <= 1e-6
            )
            if same:
                phys = n
                break
        out[side] = (phys, ln.kind)
    return out


def _relines(f: Face, height: float, sides: dict[str, tuple[str, str]], extra: list[Any] = ()) -> None:
    """Rebuild a rectangular-frame face's reference lines for a new height."""
    cx = f.centre_x
    f.height = height
    f.lines = {}
    _edges(f, sides)
    _centre(f, cx)
    for ln in extra:
        f.lines[ln.name] = ln


def _build(d: Dieline, fm: FaceMap, live: list[Rec], board: Any) -> None:
    from .faces import RefLine  # noqa: PLC0415
    from .styles.slotted import GLUE_TAPER, HALF_SLOT  # noqa: PLC0415

    outline = next((op.id for op in d.ops.values() if op.kind == "outline"), None)
    if outline is None:
        raise OverrideError("this part has no outline operation to change")
    loop = Loop.of(d, outline)
    removed_hinges: set[str] = set()
    removed_faces: list[str] = []

    # --- flaps: depth then profile, one new tip per flap
    flap_specs: dict[str, dict[str, Any]] = {}
    for r in live:
        if r.kind in ("flap_depth", "flap_profile"):
            flap_specs.setdefault(r.face, {})[r.kind] = r
    for fid, spec in flap_specs.items():
        f = fm.faces[fid]
        w = f.width
        dep = spec["flap_depth"].values["depth"] if "flap_depth" in spec else f.height
        prof = spec.get("flap_profile")
        if prof is None:
            elems: list[tuple] = [("L", (0.0, dep)), ("L", (w, dep)), ("L", (w, 0.0))]
        elif prof.spec["profile"] == "rounded":
            rad = prof.values["radius"]
            elems = [
                ("L", (0.0, dep - rad)),
                ("A", (rad, dep), (rad, dep - rad)),
                ("L", (w - rad, dep)),
                ("A", (w, dep - rad), (w - rad, dep - rad)),
                ("L", (w, 0.0)),
            ]
        else:
            t = prof.values["taper_in"]
            elems = [("L", (t, dep)), ("L", (w - t, dep)), ("L", (w, 0.0))]
        new = _path(f, (0.0, 0.0), elems)
        old_h = f.height
        loop.replace(
            f.to_flat((0.0, 0.0)),
            f.to_flat((w, 0.0)),
            new,
            lambda v, f=f, w=w: f.from_flat(v)[1] > TOL and -TOL <= f.from_flat(v)[0] <= w + TOL,
        )
        sides = _aliases(f)
        if prof is not None and prof.spec["profile"] == "tapered":
            sides["left"], sides["right"] = ("left", "datum"), ("right", "datum")
        _relines(f, dep, sides)
        f.polygon = _sample(new) + [new[-1].b]
        note = f"; depth {_fmt(dep)} in (was {_fmt(old_h)})" if abs(dep - old_h) > TOL else ""
        if prof is not None:
            note += f"; {describe(prof.spec).split(' ', 1)[1]}"
        f.up += note

    # --- flaps removed (by remove_flap, or a cut-down taking its panel's top flap)
    to_remove = [r.face for r in live if r.kind == "remove_flap"]
    for r in live:
        if r.kind == "cut_down":
            flap = top_flap(fm, r.face)
            if flap:
                to_remove.append(flap)
                r.removes.append(flap)
    for r in live:
        if r.kind == "remove_flap":
            r.removes.append(r.face)
    for fid in to_remove:
        f = fm.faces[fid]
        w = f.width
        a, b = f.to_flat((0.0, 0.0)), f.to_flat((w, 0.0))
        loop.replace(
            a, b, [_S(a, b)], lambda v, f=f, w=w: f.from_flat(v)[1] > TOL and -TOL <= f.from_flat(v)[0] <= w + TOL
        )
        removed_hinges.add(f.hinge or "")
        removed_faces.append(fid)

    # --- cut-downs: the body's top skyline, worked out across neighbouring panels at once
    cuts = {r.face: r for r in live if r.kind == "cut_down"}
    bodies = body_panels(fm)
    lug = fm.faces.get("glue_lug")
    lug_trim: float | None = None
    level_at: dict[str, tuple[float, float]] = {}  # panel -> (level at its low-x side, at its high-x side)
    if cuts:
        p_any = fm.faces[bodies[0]]
        uy = p_any.y_axis[1]  # +1: up on the box is flat +y; -1: an HSC tray (up is flat -y)

        def top_of(p: Point) -> float:
            return p[1] * uy

        def pt(x: float, level: float) -> Point:
            return (x, level * uy)

        span = {}
        for pid in bodies:
            c = fm.faces[pid].corners_flat()
            xs = sorted(x for x, _ in c)
            span[pid] = (xs[0], xs[-1])
        f0 = fm.faces[bodies[0]]
        T = top_of(f0.to_flat((0.0, f0.height)))
        B = top_of(f0.to_flat((0.0, 0.0)))
        order = sorted(bodies, key=lambda p: span[p][0])
        # The blank's free edges: P1's, and on a taped (butt-joint) style P4's too.
        free_xs = [
            fm.faces[pid].to_flat(fm.faces[pid].lines[side].start)[0]
            for pid in bodies
            for side in ("left", "right")
            if fm.faces[pid].lines[side].kind == "free_edge"
        ]

        def free_at(x: float) -> bool:
            return any(abs(x - fx) <= 1e-6 for fx in free_xs)

        lug_x = None  # (glue score x, free end x)
        if lug is not None:
            gx = lug.to_flat(lug.lines["glue_score"].start)[0]
            ex = lug.to_flat(lug.lines["free_edge"].start)[0]
            lug_x = (gx, ex)
        groups: list[list[str]] = []
        for pid in order:
            if pid in cuts:
                if groups and groups[-1][-1] in cuts and abs(span[groups[-1][-1]][1] - span[pid][0]) <= 1e-6:
                    groups[-1].append(pid)
                else:
                    groups.append([pid])
        for g in groups:
            elems: list[tuple] = []
            lows: list[float] = []
            for pid in g:
                r = cuts[pid]
                xa, xb = span[pid]
                lvl = T - r.values["cut_by"]
                lows.append(lvl)
                if r.spec["mode"] == "straight":
                    elems += [("L", pt(xa, lvl)), ("L", pt(xb, lvl))]
                    level_at[pid] = (lvl, lvl)
                else:
                    s, rad = r.values["shoulder"], r.values["corner_radius"]
                    a_, b_ = xa + s, xb - s
                    elems += [("L", pt(xa, T)), ("L", pt(a_, T))]
                    if rad > TOL:
                        elems += [
                            ("L", pt(a_, lvl + rad)),
                            ("A", pt(a_ + rad, lvl), pt(a_ + rad, lvl + rad)),
                            ("L", pt(b_ - rad, lvl)),
                            ("A", pt(b_, lvl + rad), pt(b_ - rad, lvl + rad)),
                        ]
                    else:
                        elems += [("L", pt(a_, lvl)), ("L", pt(b_, lvl))]
                    elems += [("L", pt(b_, T)), ("L", pt(xb, T))]
                    level_at[pid] = (T, T)
            xl, xr = span[g[0]][0], span[g[-1]][1]
            lo_x, hi_x = xl, xr
            # The ends: a score to an uncut neighbour, P1's free edge, or the glue lug when P4 is cut straight.
            first, last = cuts[g[0]], cuts[g[-1]]

            def lug_end(r: Rec) -> bool:
                # The panel the glue lug hangs on (P4; P2 on a two-piece half-blank).
                return lug_x is not None and r.spec["mode"] == "straight" and lug is not None and r.face == lug.parent

            if free_at(xl) and first.spec["mode"] == "straight":
                start = elems[0][1]
            elif lug_x is not None and abs(xl - lug_x[0]) <= 1e-6 and lug_end(first):
                lvl = T - first.values["cut_by"]
                o = 1.0 if lug_x[1] > lug_x[0] else -1.0
                start = pt(lug_x[1], lvl - GLUE_TAPER)
                elems = [("L", pt(lug_x[0] + o * HALF_SLOT, lvl)), ("L", pt(lug_x[0], lvl))] + elems
                lo_x = min(lo_x, lug_x[1])
                lug_trim = lvl
            else:
                start = pt(xl, T)
            if free_at(xr) and last.spec["mode"] == "straight":
                end = elems[-1][1]
            elif lug_x is not None and abs(xr - lug_x[0]) <= 1e-6 and lug_end(last):
                lvl = T - last.values["cut_by"]
                o = 1.0 if lug_x[1] > lug_x[0] else -1.0
                end = pt(lug_x[1], lvl - GLUE_TAPER)
                elems += [("L", pt(lug_x[0] + o * HALF_SLOT, lvl)), ("L", end)]
                hi_x = max(hi_x, lug_x[1])
                lug_trim = lvl
            else:
                end = pt(xr, T)
                elems.append(("L", end))
            ident = Face("_flat", "body", "body", 1.0, 1.0, (0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
            new = _path(ident, start, elems)
            floor = min(lows) - GLUE_TAPER

            def removable(v: Point, lo_x=lo_x, hi_x=hi_x, floor=floor) -> bool:
                return top_of(v) >= floor - TOL and lo_x - TOL <= v[0] <= hi_x + TOL

            loop.replace(start, end, new, removable)
            for pid in g:
                _cut_face(fm, cuts[pid], T, B, RefLine)
        if lug_trim is not None and lug is not None:
            if "glue_lug_ext_top" in fm.faces:
                removed_faces.append("glue_lug_ext_top")
                removed_hinges.add(fm.faces["glue_lug_ext_top"].hinge or "")
                cuts[lug.parent or "P4"].removes.append("glue_lug_ext_top")
            _trim_lug(fm, lug, lug_trim - B, GLUE_TAPER, HALF_SLOT)

        # Vertical scores: each runs up to the lower of its two panels' levels at that score.
        for h in list(fm.hinges.values()):
            pa, pc = fm.faces.get(h.parent), fm.faces.get(h.child)
            if pa is None or pc is None or {pa.kind, pc.kind} - {"body", "lug"}:
                continue
            x = h.start[0]
            levels = []
            for fid in (h.parent, h.child):
                if fid == "glue_lug":
                    levels.append(lug_trim if lug_trim is not None else T)
                elif fid in level_at:
                    lo, hi = span[fid]
                    levels.append(level_at[fid][0] if abs(x - lo) <= 1e-6 else level_at[fid][1])
                else:
                    levels.append(T)
            top = min(levels)
            if top >= T - TOL:
                continue
            new_seg = []
            for s in d.segments:
                if s.op == h.id and isinstance(s, Line):
                    a_, b_ = (s.start, s.end) if top_of(s.start) <= top_of(s.end) else (s.end, s.start)
                    nb = pt(a_[0], top)
                    new_seg.append((s, Line(a_, (round(nb[0], 6) + 0.0, round(nb[1], 6) + 0.0), s.type, s.op)))
            for old, nw in new_seg:
                d.segments[d.segments.index(old)] = nw
            hs, he = h.start, h.end
            hs = pt(hs[0], min(top_of(hs), top))
            he = pt(he[0], min(top_of(he), top))
            fm.hinges[h.id] = replace(h, start=hs, end=he)
            # The neighbour that stands taller now has a cut along part of its side: mark that side.
            for fid, other in ((h.parent, h.child), (h.child, h.parent)):
                f = fm.faces[fid]
                if f.kind != "body" or other not in cuts:
                    continue
                if levels[(h.parent, h.child).index(fid)] > top + TOL:
                    _mark(fm, fid, _side_toward(f, fm.faces[other]), cuts[other].id)

    # --- remove faces, their hinges and their creases
    for hid in removed_hinges:
        d.segments = [s for s in d.segments if s.op != hid]
        d.ops.pop(hid, None)
        fm.hinges.pop(hid, None)
    for fid in removed_faces:
        fm.faces.pop(fid, None)
    for name, ids in list(fm.selectors.items()):
        kept = [i for i in ids if i in fm.faces]
        if kept:
            fm.selectors[name] = kept
        else:
            del fm.selectors[name]
            fm.unavailable[name] = "every face it named was removed by this part's overrides"

    # --- the outline, written back where it was
    first = next(i for i, s in enumerate(d.segments) if s.op == outline)
    keep = [s for s in d.segments if s.op != outline]
    new_segs = []
    for s in loop.merged():
        a = (round(s.a[0], 6) + 0.0, round(s.a[1], 6) + 0.0)
        b = (round(s.b[0], 6) + 0.0, round(s.b[1], 6) + 0.0)
        if s.c is None:
            new_segs.append(Line(a, b, LineType.CUT, outline))
        else:
            c = (round(s.c[0], 6) + 0.0, round(s.c[1], 6) + 0.0)
            new_segs.append(Arc(a, b, c, s.cw, LineType.CUT, False, outline))
    d.segments = keep[:first] + new_segs + keep[first:]

    _keepouts(d, fm, board)
    attach_edges(fm, d)


def _cut_face(fm: FaceMap, r: Rec, T: float, B: float, RefLine: Any) -> None:
    """A cut-down panel's face: lower (straight) or with a U in its top (u_cut)."""
    f = fm.faces[r.face]
    sides = _aliases(f)
    if sides["top"][1] == "score":
        sides["top"] = ("cut_edge", "cut")
    c = r.values["cut_by"]
    w = f.width
    if r.spec["mode"] == "straight":
        _relines(f, f.height - c, sides)
        f.polygon = f.corners_flat()
        f.up += f"; cut down {_fmt(c)} in (override {r.id})"
    else:
        s, rad, h = r.values["shoulder"], r.values["corner_radius"], f.height
        lvl = h - c
        extra = [
            RefLine(f"{f.id}.u_bottom", "u_bottom", "cut", (s, lvl), (w - s, lvl), (0.0, -1.0)),
            RefLine(f"{f.id}.u_left", "u_left", "cut", (s, lvl), (s, h), (-1.0, 0.0)),
            RefLine(f"{f.id}.u_right", "u_right", "cut", (w - s, lvl), (w - s, h), (1.0, 0.0)),
        ]
        _relines(f, h, sides, extra)
        frame = [(0.0, 0.0), (w, 0.0), (w, h), (w - s, h)]
        if rad > TOL:
            n = 6
            for kk in range(n + 1):  # (w - s, lvl + rad) round to (w - s - rad, lvl)
                t = kk * (math.pi / 2) / n
                frame.append((w - s - rad + rad * math.cos(t), lvl + rad - rad * math.sin(t)))
            for kk in range(n + 1):
                t = kk * (math.pi / 2) / n
                frame.append((s + rad - rad * math.sin(t), lvl + rad - rad * math.cos(t)))
        else:
            frame += [(w - s, lvl), (s, lvl)]
        frame += [(s, h), (0.0, h)]
        f.polygon = [f.to_flat(p) for p in frame]
        f.up += f"; U-cut {_fmt(c)} in deep with {_fmt(s)} in shoulders (override {r.id}), top edge is cut"
        _mark(fm, f.id, "top", r.id)


def _trim_lug(fm: FaceMap, lug: Face, height: float, taper: float, half_slot: float) -> None:
    """The glue lug trimmed to P4's new height, its tapers re-applied at the new top."""
    sides = _aliases(lug)
    if sides["top"][1] == "score":
        sides["top"] = ("top", "datum")
    old_h = lug.height
    score = "left" if lug.lines["left"].kind == "glue_score" else "right"
    xs = 0.0 if score == "left" else lug.width
    xf = lug.width - xs
    o = 1.0 if xf > xs else -1.0
    bottom = sorted(
        (p for p in (lug.from_flat(q) for q in lug.polygon) if p[1] < old_h / 2), key=lambda p: abs(p[0] - xs)
    )
    _relines(lug, height, sides)
    frame = bottom + [(xf, height - taper), (xs + o * half_slot, height), (xs, height)]
    lug.polygon = [lug.to_flat(p) for p in frame]
    lug.up += f"; trimmed to {_fmt(height)} in with P4 (cut down)"


def _keepouts(d: Dieline, fm: FaceMap, board: Any) -> None:
    """Keep-out zones worked out again for the changed faces: the glue landing on P1, and the
    overlap and covered bands of every flap row (from each flap's own depth)."""
    from .styles.slotted import HALF_SLOT, raw_panels  # noqa: PLC0415

    meta = d.meta
    opts = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    inside = meta.get("inside_in") or {}
    for f in fm.faces.values():  # re-clip what's kept to the face's new size
        kept = [k for k in f.keepouts if k.kind not in ("overlap_band", "covered", "glue_landing")]
        glue = [k for k in f.keepouts if k.kind == "glue_landing"]
        f.keepouts = kept
        for k in glue:
            if f.kind == "flap" and "glue_lug_ext_top" not in fm.faces and f.end == "top" and f.panel == "P1":
                continue  # the extension that landed here was removed
            _keep(f, k.kind, k.rect, k.side, k.note.replace(" (the nominal region is bigger than this face)", ""))
    p1, lug = fm.faces.get("P1"), fm.faces.get("glue_lug")
    if p1 is not None and lug is not None:
        p1.keepouts = [k for k in p1.keepouts if k.kind != "glue_landing"]
        side = "outside" if opts.get("closure") == "outside" else "inside"
        gw = float(meta.get("glue_lug_in") or lug.width)
        free_left = p1.lines["left"].kind == "free_edge"
        x0, x1 = (0.0, gw) if free_left else (p1.width - gw, p1.width)
        _keep(
            p1,
            "glue_landing",
            (x0, 0.0, x1, min(p1.height, lug.height)),
            side,
            f"the glue lug lands here ({side} face), {gw:g} in wide along the free edge",
        )
    if not inside:
        return
    try:
        raw = raw_panels(float(inside["length"]), float(inside["width"]), opts.get("order", "eses"))
    except (KeyError, TypeError, ValueError):
        return
    il = board.il
    delta_j = il if opts.get("closure") == "outside" else 0.0
    h = HALF_SLOT

    def setback(j: int, toward_next: bool) -> float:
        if toward_next and j == 3:
            return h - delta_j
        if not toward_next and j == 0:
            return 0.125 + delta_j
        return h

    for end in ("top", "bottom"):
        row = [fm.faces.get(f"{end}_flap_P{i + 1}") for i in range(4)]
        present = [x for x in row if x is not None]
        if not present:
            continue
        flat_end = "top" if (present[0].hinge or "").startswith("hinge_top") else "bottom"
        style = opts.get(f"{flat_end}_flaps", "regular")
        reach = [(x.height - il) if x is not None else 0.0 for x in row]
        for i, A in enumerate(row):
            if A is None:
                continue
            o = (i + 2) % 4
            Bf = row[o]
            if Bf is not None:
                lap_ = reach[i] + reach[o] - raw[(i + 1) % 4]
                if lap_ > 1e-9:
                    bx0, bx1 = A.centre_x + Bf.centre_x - Bf.width, A.centre_x + Bf.centre_x
                    over = lap_ > A.height
                    note = (
                        f"overlaps the opposite flap by about {lap_:.4g} in when closed; which one is on top "
                        "depends on the order they close"
                        + ("; the opposite flap reaches past this flap's hinge" if over else "")
                    )
                    _keep(A, "overlap_band", (bx0, A.height - lap_, bx1, A.height), "conditional", note)
            if style not in ("regular", "gap_lap") or A.outer:
                continue
            next_right = A.x_axis[0] < 0
            half = raw[i] / 2
            for j, toward in (((i + 1) % 4, "next"), ((i - 1) % 4, "previous")):
                if row[j] is None:
                    continue
                on_right = (toward == "next") == next_right
                wall = A.centre_x + half if on_right else A.centre_x - half
                x0, x1 = (wall - reach[j], wall) if on_right else (wall, wall + reach[j])
                y0 = setback(j, toward_next=(toward == "previous"))
                _keep(
                    A,
                    "covered",
                    (x0, y0, x1, A.height),
                    "outside",
                    f"covered by P{j + 1}'s flap when the box is closed",
                )


def _meta(d: Dieline, fm: FaceMap, recs: list[Rec]) -> None:
    live = [r for r in recs if r.status == "ok"]
    w, h = d.size()
    d.meta["blank_in"] = {"width": round(w, 6), "height": round(h, 6)}
    d.meta["blank_area_sqft"] = round(w * h / 144, 3)
    d.meta["rule_length_in"] = {
        "cut": round(sum(x.length for x in d.of_type(LineType.CUT)), 4),
        "crease": round(sum(x.length for x in d.of_type(LineType.CREASE)), 4),
    }
    d.meta["overrides"] = [r.to_dict() for r in recs]
    standard = d.meta.get("standard") or d.meta.get("style")
    if live:
        d.meta["modified_from"] = standard
        d.meta["flap_depths_in"] = {f.id: round(f.height, 6) for f in fm.faces.values() if f.kind == "flap"}
        d.meta["body_heights_in"] = {f.id: round(f.height, 6) for f in fm.faces.values() if f.kind == "body"}
        if "glue_lug" in fm.faces:
            d.meta["glue_lug_height_in"] = round(fm.faces["glue_lug"].height, 6)
        d.meta["removed_faces"] = [x for r in live for x in r.removes]
        # A row an override changed is listed per panel (P1..P4; null where the flap was removed).
        tray = (d.meta.get("options") or {}).get("use") == "tray"  # type: ignore[union-attr]
        touched = {x for r in live for x in ([r.face] + r.removes) if "_flap_" in x}
        for box_end in ("top", "bottom"):
            if not any(x.startswith(f"{box_end}_flap_") for x in touched):
                continue
            flat_end = {"top": "bottom", "bottom": "top"}[box_end] if tray else box_end
            row = [fm.faces.get(f"{box_end}_flap_P{i}") for i in range(1, 5)]
            d.meta[f"{flat_end}_flaps_in"] = [round(f.height, 6) if f is not None else None for f in row]
        d.name = f"{d.name} modified ({'; '.join(r.words for r in live)})"


# ------------------------------------------------------------------ checks


def check_overrides(d: Dieline) -> list[Any]:
    """The checks on a modified standard: each override's state, the flap checks, the glue lug and
    which checks no longer apply (docs/DESIGN-SYSTEM.md, "Changes to a standard")."""
    from .checks import CheckResult  # noqa: PLC0415

    recs: list[Rec] = d.extras.get("overrides") or []  # type: ignore[assignment]
    if not recs:
        return []
    fm = d.faces if isinstance(d.faces, FaceMap) else None
    out: list[CheckResult] = []
    live = [r for r in recs if r.status == "ok"]
    for r in recs:
        if r.status == "stale":
            out.append(
                CheckResult(
                    f"override_{r.id}",
                    "stale",
                    f"override {r.id} ({r.words}) can't be applied: {r.reason}. It isn't drawn and blocks export "
                    "until it's changed or removed",
                    "geometry",
                )
            )
    if live:
        out.append(
            CheckResult(
                "overrides",
                "info",
                f"modified from {d.meta.get('standard') or d.meta.get('style')}: "
                + "; ".join(f"{r.id} {r.words}" for r in live),
                "geometry",
            )
        )
    if fm is None:
        return out
    meta = d.meta
    inside = meta.get("inside_in") or {}
    opts = meta.get("options") if isinstance(meta.get("options"), dict) else {}
    cal = float(meta.get("cal_in", 0.0) or 0.0)  # type: ignore[arg-type]
    il = float(meta.get("il_in", 0.0) or 0.0)  # type: ignore[arg-type]
    raw: list[float] | None = None
    try:
        from .styles.slotted import raw_panels  # noqa: PLC0415

        raw = raw_panels(float(inside["length"]), float(inside["width"]), opts.get("order", "eses"))
    except (KeyError, TypeError, ValueError):
        raw = None

    # --- flaps an override changed
    changed_flaps = sorted({r.face for r in live if r.kind in ("flap_depth", "flap_profile")})
    for fid in changed_flaps:
        f = fm.faces.get(fid)
        if f is None:
            continue
        i = int(fid.rsplit("P", 1)[1]) - 1
        if raw is None:
            out.append(CheckResult(f"flap_fold_{fid}", "unavailable", f"{fid}: the inside size isn't known", "fold"))
        else:
            span = raw[(i + 1) % 4]
            limit = span - cal
            if f.height > limit + TOL:
                out.append(
                    CheckResult(
                        f"flap_fold_{fid}",
                        "warn",
                        f"{fid} is {_fmt(f.height)} in deep, longer than the {_fmt(span)} in inside span it "
                        f"folds across less CAL ({_fmt(limit)} in): it won't fold flat",
                        "fold",
                    )
                )
            else:
                out.append(
                    CheckResult(f"flap_fold_{fid}", "pass", f"{fid} folds flat across the {_fmt(span)} in span", "fold")
                )
        if f.height < MIN_FLAP_IN - TOL:
            out.append(
                CheckResult(f"flap_min_{fid}", "warn", f"{fid} is only {_fmt(f.height)} in deep (under 1 in)", "fold")
            )
    # --- overlap on a regular style, for each row whose depths changed
    for end in ("top", "bottom"):
        row = [fm.faces.get(f"{end}_flap_P{i + 1}") for i in range(4)]
        removed = [r for r in live for x in r.removes if x.startswith(f"{end}_flap_")]
        if removed:
            gone = sorted({x for r in removed for x in r.removes if x.startswith(f"{end}_flap_")})
            out.append(
                CheckResult(
                    f"flap_closure_{end}",
                    "not_applicable",
                    f"the {end} flaps don't close as a set: {', '.join(gone)} removed by "
                    f"{', '.join(sorted({r.id for r in removed}, key=_order))}",
                    "fold",
                )
            )
        if not any(fid.startswith(f"{end}_flap_") for fid in changed_flaps):
            continue
        present = [x for x in row if x is not None]
        if not present:
            continue
        flat_end = "top" if (present[0].hinge or "").startswith("hinge_top") else "bottom"
        style = opts.get(f"{flat_end}_flaps", "regular")
        if style != "regular":
            continue
        if raw is None:
            out.append(CheckResult(f"flap_overlap_{end}", "unavailable", "the inside size isn't known", "fold"))
            continue
        laps = []
        for i in range(2):
            a, b = row[i], row[i + 2]
            if a is None or b is None:
                continue
            lap = (a.height - il) + (b.height - il) - raw[(i + 1) % 4]
            if lap > 1 / 64:
                laps.append(
                    f"{a.id} and {b.id} by about {_fmt(round(lap * 32) / 32) if lap >= 1 / 32 else f'{lap:.3f}'} in"
                )
        if laps:
            out.append(
                CheckResult(
                    f"flap_overlap_{end}",
                    "warn",
                    f"on this regular box the {end} flaps now overlap: {'; '.join(laps)}",
                    "fold",
                )
            )
        else:
            out.append(CheckResult(f"flap_overlap_{end}", "pass", f"the {end} flaps don't overlap", "fold"))

    # --- the glue lug
    cut = {r.face: r for r in live if r.kind == "cut_down"}
    lug = fm.faces.get("glue_lug")
    lp = lug.parent if lug is not None and lug.parent else "P4"  # the panel the lug hangs on
    lug_touched = lp in cut or "P1" in cut or any(r.kind == "remove_flap" and r.face == "top_flap_P1" for r in live)
    if lug_touched and lug is None:
        out.append(CheckResult("glue_lug", "not_applicable", "this part has no glue lug", "fold"))
    elif lug_touched and lug is not None:
        if lp in cut and cut[lp].spec["mode"] == "straight":
            if lug.height < MIN_LUG_IN - TOL:
                out.append(
                    CheckResult(
                        "glue_lug_length",
                        "warn",
                        f"the glue lug is only {_fmt(lug.height)} in long after cutting down {lp} ({cut[lp].id}); "
                        "under 2 in it may not hold",
                        "fold",
                    )
                )
            else:
                out.append(
                    CheckResult("glue_lug_length", "pass", f"the glue lug is {_fmt(lug.height)} in long", "fold")
                )
        p1 = fm.faces.get("P1")
        problems = []
        if p1 is not None and "P1" in cut:
            r = cut["P1"]
            if r.spec["mode"] == "straight" and lug.height > p1.height + TOL:
                problems.append(
                    f"P1 is cut down ({r.id}) to {_fmt(p1.height)} in but the lug runs {_fmt(lug.height)} in: its top "
                    f"{_fmt(lug.height - p1.height)} in has nothing to land on"
                )
            gw = float(meta.get("glue_lug_in") or lug.width)
            if r.spec["mode"] == "u_cut" and r.values.get("shoulder", 0.0) < gw - TOL:
                problems.append(
                    f"P1's U-cut ({r.id}) leaves a {_fmt(r.values['shoulder'])} in shoulder at the free edge, "
                    f"narrower than the {_fmt(gw)} in lug: part of the lug's top has nothing to land on"
                )
        if "glue_lug_ext_top" in fm.faces and "top_flap_P1" not in fm.faces:
            who = [r.id for r in live if "top_flap_P1" in r.removes]
            problems.append(
                f"P1's top flap was removed ({', '.join(who)}) but the extended lug still runs past the top score: "
                "the extension has nothing to land on"
            )
        if problems:
            out.append(CheckResult("glue_lug_landing", "warn", "; ".join(problems), "fold"))
        elif p1 is not None:
            out.append(CheckResult("glue_lug_landing", "pass", "the glue lug lands on P1 along its length", "fold"))
    return out


# ------------------------------------------------------------------ dependent features and artwork


def refs_of(spec: dict[str, Any]) -> list[tuple[bool, str]]:
    """The reference lines a feature or artwork item measures from: (first face only?, name)."""
    out: list[tuple[bool, str]] = []
    pl = spec.get("placement") if isinstance(spec.get("placement"), dict) else {}
    for ax in ("x", "y"):
        v = pl.get(ax)
        if isinstance(v, dict) and isinstance(v.get("from"), str):
            out.append((False, v["from"]))
    rt = spec.get("route") if isinstance(spec.get("route"), dict) else {}
    at = rt.get("at")
    if isinstance(at, dict) and isinstance(at.get("from"), str):
        out.append((True, at["from"]))
    if isinstance(spec.get("edge"), str):
        out.append((False, spec["edge"]))
    al = spec.get("along")
    if isinstance(al, dict) and isinstance(al.get("from"), str):
        out.append((False, al["from"]))
    return out


def _keys(spec: dict[str, Any], faces: list[str]) -> list[str]:
    keys: list[str] = []
    for first_only, name in refs_of(spec):
        if "." in name:
            k = name
            if k not in keys:
                keys.append(k)
            continue
        for fid in faces[:1] if first_only else faces:
            k = f"{fid}.{name}"
            if k not in keys:
                keys.append(k)
    return keys


def bound_refs(spec: dict[str, Any], faces: list[str], fm: FaceMap | None) -> dict[str, str]:
    """The overrides behind each reference a feature uses, as it's placed now (stored on the
    feature, so a later override that changes one of them makes it stale)."""
    changed = getattr(fm, "changed", None) or {}
    return {k: ",".join(changed[k]) for k in _keys(spec, faces) if changed.get(k)}


def stale_reason(spec: dict[str, Any], faces: list[str], fm: FaceMap, name: str) -> str | None:
    """Why a feature or artwork item is stale because an override removed or changed the meaning of a
    reference it measures from (or no longer does), or None."""
    changed = getattr(fm, "changed", None) or {}
    bound = spec.get("bound_refs") or {}
    for k in _keys(spec, faces):
        now = ",".join(changed.get(k, []))
        then = str(bound.get(k, ""))
        if now == then:
            continue
        if now:
            return (
                f"{k} was changed by override {now} (it's no longer the same edge), so {name} is no longer "
                "where it was placed from; place it again (from this edge or another), or remove it"
            )
        return (
            f"{k} was placed while override {then} changed it, and that override no longer does; "
            f"place {name} again, or remove it"
        )
    return None


def for_agent(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The overrides as the model sees them: compact, no reads/writes detail beyond names."""
    keys = ("id", "kind", "face", "status", "summary", "removes", "reason", "values_in")
    return [{k: r[k] for k in keys if k in r} for r in recs]
