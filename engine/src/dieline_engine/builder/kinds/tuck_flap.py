"""`kind: tuck_flap`: a tuck closure on a panel's free edge (a lid's tuck, a cover's end tuck).

It folds on a crease (default 90 degrees) and catches:

- `friction` (default): it slides in against a face and is held by friction. The fold model finds the face
  it lands against (parallel, within a few calipers, overlapping); the sliding motion isn't simulated, so the
  assembly reports it as final pose only.
- `lock`: friction plus the shop's centre lock: the tuck's crease is cut for `lock_width` (default 2 in) in
  its middle and the cut bows CAL + IL into the tuck, so a tab stays on the parent and catches (TUCK_123).
- `slit`: its tip goes through a slit the engine cuts in `mates: {face, near}` along the landing band
  (builder/locks.py), the tuck's width plus a clearance each end.

The profile is the shop's tuck (TUCK_123): `shoulder` (default CAL + IL) cut along the parent's edge at each
end before the tuck's crease starts, square sides, and the tip corners rounded `radius` (default 1/2 in).
COW's end tucks are plain: `shoulder: 0, radius: 0`.
"""

from __future__ import annotations

from typing import Any

from .. import geom as g
from ..model import BuilderRefused, Node
from . import COMMON, Kind, register
from .lock_tab import lock_checks, slot_spec

MIN_EDGE = 1 / 32


class TuckFlap(Kind):
    name = "tuck_flap"
    description = (
        "A tuck on a panel's free edge, folded on a crease, that catches by friction (default), with the shop's "
        "centre lock (catch: lock), or through an engine-made slit in a mate face (catch: slit, mates). The "
        "shop's tuck profile: shoulder (CAL + IL) each side, tip corners rounded (1/2 in)"
    )
    fields = COMMON | {"shoulder", "radius", "catch", "lock_width", "mates", "slot"}
    role = "tuck"
    face_kind = "flap"
    order = 35

    def parse(self, raw: dict[str, Any], node: Node, pc: Any) -> None:
        name = node.name
        if node.edge != "free":
            raise BuilderRefused(f"{name}.edge must be free: a tuck goes on a panel's free edge")
        if "profile" in raw:
            raise BuilderRefused(f"{name}: a tuck's profile is the shop's; set shoulder and radius instead")
        catch = raw.get("catch", "friction")
        if catch not in ("friction", "lock", "slit"):
            raise BuilderRefused(f"{name}.catch must be friction, lock or slit")
        e = node.extra
        e["catch"] = catch
        e["shoulder"] = pc.length(raw.get("shoulder", "CAL + IL"), f"{name}.shoulder", zero=True)
        e["radius"] = pc.length(raw.get("radius", "1/2in"), f"{name}.radius", zero=True)
        e["lock_width"] = pc.length(raw.get("lock_width", "2in"), f"{name}.lock_width") if catch == "lock" else 0.0
        if catch == "slit":
            m = raw.get("mates")
            if not isinstance(m, dict) or set(m) != {"face", "near"}:
                raise BuilderRefused(f"{name}.mates is required with catch: slit: {{face, near}}")
            e["mates"] = dict(m)
            e["slot"] = slot_spec(raw.get("slot"), name, pc)
        elif "mates" in raw or "slot" in raw:
            raise BuilderRefused(f"{name}: mates and slot go with catch: slit")
        e["hinge_ext"] = (-e["shoulder"], -e["shoulder"])
        e["outline"] = _outline

    def prepare(self, st: Any, board: Any) -> None:
        for n in st.nodes.values():
            if n.kind == self.name:
                n.extra["lock_h"] = board.cal + board.il if n.extra["catch"] == "lock" else 0.0

    def paths(self, st: Any, placed: Any, paths: Any) -> None:
        """The centre lock's tab stays on the parent: add it to the parent's outline."""
        for n in st.nodes.values():
            if n.kind != self.name or n.extra["catch"] != "lock":
                continue
            p = placed[n.name]
            lw, h = n.extra["lock_width"], n.extra["lock_h"]
            x0 = p.width / 2 - lw / 2
            a, b = p.to_flat((x0, 0.0)), p.to_flat((x0 + lw, 0.0))
            c, d = p.to_flat((x0 + lw, h)), p.to_flat((x0, h))
            paths[n.parent] = _bump(paths[n.parent], a, b, c, d, n.name)

    def finish(self, part: Any) -> None:
        from ..fold import Constraint  # noqa: PLC0415
        from ..locks import Lock, make  # noqa: PLC0415

        m = part.model
        for n in [n for n in part.st.nodes.values() if n.kind == self.name]:
            if n.extra["catch"] == "slit":
                lk = make(part, n.name, {**n.extra["mates"], **n.extra["slot"]}, opening="slit")
                lk.kind = "tuck"
                part.locks.append(lk)
                part.constraints.append(Constraint("lock", n.name, lk.mate, f"{n.name} tucks into a slit in {lk.mate}"))
                continue
            against = _against(m, n.name)
            if against is None:
                lk = Lock(
                    n.name,
                    "",
                    "",
                    "tuck",
                    "none",
                    status="final",
                    note="it lands against nothing, so friction can't hold it",
                )
            else:
                lk = Lock(
                    n.name, against, "inside", "tuck", "none", status="final", note=f"slides in against {against}"
                )
                part.constraints.append(Constraint("rest", n.name, against, f"{n.name} tucks in against {against}"))
            part.locks.append(lk)

    def checks(self, part: Any) -> list[Any]:
        from ...checks import CheckResult  # noqa: PLC0415

        out = lock_checks(part, self.name)
        loose = [lk.tab for lk in part.locks if lk.kind == "tuck" and lk.opening == "none" and not lk.mate]
        if loose:
            out.append(
                CheckResult(
                    "builder_tuck",
                    "warn",
                    f"{', '.join(loose)} land against no face when folded, so nothing holds them closed",
                )
            )
        return out


def _against(m: Any, name: str) -> str | None:
    from ..fold import _overlap, v_dot, v_sub  # noqa: PLC0415

    F = m.frames[name]
    best = None
    for other, G in m.frames.items():
        if other == name or other in m.subtree(name) or m.st.nodes[name].parent == other:
            continue
        if abs(abs(v_dot(F.n, G.n)) - 1) > 1e-6:
            continue
        off = abs(v_dot(v_sub(G.o, F.o), F.n))
        if off <= 2 * m.cal + m.skin + 1e-6 and _overlap(m, name, other):
            if best is None or off < best[0]:
                best = (off, other)
    return best[1] if best else None


def _outline(n: Node, w: float, d: float, insets: list[float], mitres: list[bool]) -> tuple[list[g.Seg], dict]:
    if any(mitres):
        raise BuilderRefused(f"{n.name}'s corners are the tuck's own; it can't be mitred")
    e = n.extra
    x0, x1 = insets[0], w - insets[1]
    r = e["radius"]
    if x1 - x0 < MIN_EDGE:
        raise BuilderRefused(f"{n.name}'s shoulders leave nothing of its hinge; make the shoulders smaller")
    if 2 * r > x1 - x0 + 1e-9 or r > d + 1e-9:
        raise BuilderRefused(f"{n.name}'s tip radius {r:.4g} in doesn't fit a {x1 - x0:.4g} x {d:.4g} in tuck")
    lw = e.get("lock_width", 0.0)
    path: list[g.Seg] = []
    if lw > 0:
        h = e.get("lock_h", 0.0) or 1 / 8
        cx = w / 2
        a, b = cx - lw / 2, cx + lw / 2
        if a < x0 + MIN_EDGE or b > x1 - MIN_EDGE or h >= d - r - 1e-9:
            raise BuilderRefused(f"{n.name}'s {lw:.4g} in centre lock doesn't fit its hinge")
        pts = [(x0, 0.0), (a, 0.0), (a, h), (b, h), (b, 0.0), (x1, 0.0)]
        path += [g.Seg(p, q) for p, q in zip(pts, pts[1:])]
    else:
        path.append(g.Seg((x0, 0.0), (x1, 0.0)))
    if r > 1e-9:
        if d - r > 1e-9:
            path.append(g.Seg((x1, 0.0), (x1, d - r)))
        path.append(g.Seg((x1, d - r), (x1 - r, d), (x1 - r, d - r), False))
        if (x1 - r) - (x0 + r) > 1e-9:
            path.append(g.Seg((x1 - r, d), (x0 + r, d)))
        path.append(g.Seg((x0 + r, d), (x0, d - r), (x0 + r, d - r), False))
        if d - r > 1e-9:
            path.append(g.Seg((x0, d - r), (x0, 0.0)))
    else:
        path += [g.Seg((x1, 0.0), (x1, d)), g.Seg((x1, d), (x0, d)), g.Seg((x0, d), (x0, 0.0))]
    free = ((x0 + r, d), (x1 - r, d)) if r > 1e-9 else ((x0, d), (x1, d))
    return path, {"free": free, "left": ((x0, 0.0), (x0, d)), "right": ((x1, 0.0), (x1, d))}


def _bump(path: list[g.Seg], a: g.Pt, b: g.Pt, c: g.Pt, d: g.Pt, who: str) -> list[g.Seg]:
    for i, s in enumerate(path):
        if s.is_arc:
            continue
        ta, tb = g.on_segment(a, s.a, s.b, 1e-6), g.on_segment(b, s.a, s.b, 1e-6)
        if ta is None or tb is None:
            continue
        p, q, r_, t = (a, d, c, b) if ta < tb else (b, c, d, a)
        return path[:i] + [g.Seg(s.a, p), g.Seg(p, q), g.Seg(q, r_), g.Seg(r_, t), g.Seg(t, s.b)] + path[i + 1 :]
    raise BuilderRefused(f"{who}'s centre lock has no straight edge on its panel to sit on")


TUCK_FLAP = register(TuckFlap())
