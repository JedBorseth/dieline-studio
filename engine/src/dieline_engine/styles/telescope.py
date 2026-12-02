"""Side-slotted telescoping tray (body and lid), replicating R&L's ServerLib standards.

- Tel_Body_Side_Sl  Telescope body (open-top tray): base (L + CAL) x (W + 2*CAL),
                    four walls and four corner flaps of depth D + IL, 3/8" slots
                    centred on the two end-wall scores, plus two optional
                    3 1/2" x 1 1/4" full-radius (5/8" R) obround end-wall hand
                    slots 2 1/2" from the open rim (lines 111-137 of the standard
                    script; enabled by default via `hand_slots="standard"`).
- Tel_Lid_Side_SL   Telescope lid (open-bottom cover): top (L + 3*CAL) x (W + 5*CAL),
                    four walls and four corner flaps of depth D + 2*IL, 3/8" slots
                    centred on the two end-wall scores.

Every formula comes directly from the standard's construction script (all values
in inches). Neither standard enables 1/16 rounding on its variables. Both are
flagged uncalibrated until confirmed by an ArtiosCAD rebuild (docs/PLAN.md
milestone 4).

Assembled envelope accounting (both body and lid corner flaps fold inside the
width-bounding side walls, wall_front and wall_back):
- Length axis (between end walls, no corner flaps on those walls):
  - Body outside length = (L + CAL) + CAL = L + 2*CAL.
  - Lid clear inside length = (L_lid + 3*CAL) - CAL = L_lid + 2*CAL.
- Width axis (between side walls, with two corner flaps folded inside):
  - Body outside width = (W + 2*CAL) + CAL = W + 3*CAL.
  - Lid geometric inside between side walls = (W_lid + 5*CAL) - CAL = W_lid + 4*CAL;
    minus the lid's own two inside corner flaps (2*CAL) gives flap-consistent
    clear inside width = W_lid + 2*CAL.
- Depth axis (one 90-deg fold at base/top):
  - Body outside height = (D + IL) + OG ~= D + CAL.
  - Lid clear inside depth = (D_lid + 2*IL) - IL = D_lid + IL.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..boards import Board
from ..faces import Face, FaceMap, Hinge, RefLine, _centre, _edges, _keep, _rect_face
from ..geometry import Dieline, LineType, Operation, Point
from .slotted import SLOT

HALF_SLOT = SLOT / 2
# Tel_Body_Side_Sl.txt lines 111-137: two rounded 3 1/2" x 1 1/4" slots (5/8" corner blends),
# centred on the two end walls, offset 2 1/2" inward from the open rim.
HAND_SLOT_LENGTH = 3.5
HAND_SLOT_HEIGHT = 1.25
HAND_SLOT_RADIUS = 0.625
HAND_SLOT_OFFSET = 2.5
HAND_SLOTS = {
    "standard": "Standard (3 1/2 × 1 1/4 in end-wall slots)",
    "none": "None (solid end walls)",
}


@dataclass(frozen=True, slots=True)
class TelescopeBlank:
    center_length: float  # score-to-score length along x (base on body, top on lid)
    center_width: float  # score-to-score width along y
    wall_depth: float  # wall and corner-flap depth
    is_lid: bool = False
    slot: float = SLOT
    hand_slots: bool = False


def _validate(blank: TelescopeBlank) -> None:
    if blank.center_length <= 0 or blank.center_width <= 0 or blank.wall_depth <= 0:
        raise ValueError("panel sizes must be positive; check the dimensions")
    if blank.center_length <= blank.slot:
        raise ValueError(f'length panel is narrower than the {blank.slot:g}" slot; the box is too small for this style')
    if blank.wall_depth <= blank.slot / 2:
        raise ValueError(
            f'wall depth is narrower than half the {blank.slot:g}" slot; the box is too small for this style'
        )
    if blank.hand_slots:
        min_depth = HAND_SLOT_OFFSET + HAND_SLOT_HEIGHT
        if blank.wall_depth <= min_depth + 1e-6 or blank.center_width <= HAND_SLOT_LENGTH + 1e-6:
            raise ValueError(
                'end walls are too small for Tel_Body_Side_Sl\'s standard 3 1/2" x 1 1/4" hand slots '
                f"(needs wall depth > {min_depth:g}\" and width > {HAND_SLOT_LENGTH:g}\"); set hand_slots to 'none'"
            )


def _add_obround_slot(d: Dieline, op_id: str, cx: float, cy: float) -> None:
    """One vertical-axis obround cut-out (1 1/4" along x, 3 1/2" along y, 5/8" full-radius ends)."""
    op = d.add_op(Operation(op_id, "hole", closed=True))
    r = HAND_SLOT_RADIUS
    half_s = (HAND_SLOT_LENGTH - HAND_SLOT_HEIGHT) / 2  # 1.125"
    d.add_line((cx + r, cy - half_s), (cx + r, cy + half_s), LineType.CUT, op)
    d.add_arc((cx + r, cy + half_s), (cx - r, cy + half_s), (cx, cy + half_s), False, LineType.CUT, op=op)
    d.add_line((cx - r, cy + half_s), (cx - r, cy - half_s), LineType.CUT, op)
    d.add_arc((cx - r, cy - half_s), (cx + r, cy - half_s), (cx, cy - half_s), False, LineType.CUT, op=op)


def draw(name: str, blank: TelescopeBlank) -> Dieline:
    """Outline, eight crease hinges, and optional end-wall hand slots for a side-slotted tray or lid."""
    _validate(blank)
    wd = blank.wall_depth
    bl = blank.center_length
    bw = blank.center_width
    h = blank.slot / 2
    x0, x1, x2, x3 = 0.0, wd, wd + bl, bl + 2 * wd
    y0, y1, y2, y3 = 0.0, wd, wd + bw, bw + 2 * wd

    pts: list[Point] = [
        (x0, y0),
        (x1 - h, y0),
        (x1 - h, y1),
        (x1 + h, y1),
        (x1 + h, y0),
        (x2 - h, y0),
        (x2 - h, y1),
        (x2 + h, y1),
        (x2 + h, y0),
        (x3, y0),
        (x3, y3),
        (x2 + h, y3),
        (x2 + h, y2),
        (x2 - h, y2),
        (x2 - h, y3),
        (x1 + h, y3),
        (x1 + h, y2),
        (x1 - h, y2),
        (x1 - h, y3),
        (x0, y3),
    ]

    d = Dieline(name=name, units="in")
    outline = d.add_op(Operation("outline", "outline", closed=True))
    d.add_polyline(pts, LineType.CUT, closed=True, op=outline)

    def hinge(op_id: str, a: Point, b: Point) -> None:
        op = d.add_op(Operation(op_id, "hinge", open_ends="on", ends_on=("outline",)))
        d.add_line(a, b, LineType.CREASE, op)

    # Directed so each child lies to the left of travel on the inside-up flat blank.
    hinge("hinge_wall_left", (x1, y1), (x1, y2))
    hinge("hinge_wall_right", (x2, y2), (x2, y1))
    hinge("hinge_wall_back", (x1 + h, y2), (x2 - h, y2))
    hinge("hinge_wall_front", (x2 - h, y1), (x1 + h, y1))
    hinge("hinge_corner_left_back", (x0, y2), (x1 - h, y2))
    hinge("hinge_corner_left_front", (x1 - h, y1), (x0, y1))
    hinge("hinge_corner_right_back", (x2 + h, y2), (x3, y2))
    hinge("hinge_corner_right_front", (x3, y1), (x2 + h, y1))

    if blank.hand_slots:
        cy = (y1 + y2) / 2
        offset_c = HAND_SLOT_OFFSET + HAND_SLOT_RADIUS
        _add_obround_slot(d, "hand_slot_wall_left", x0 + offset_c, cy)
        _add_obround_slot(d, "hand_slot_wall_right", x3 - offset_c, cy)
    return d


def blank_meta(blank: TelescopeBlank, d: Dieline) -> dict[str, object]:
    w, h = d.size()
    meta: dict[str, object] = {
        "center_panel_in": {"length": round(blank.center_length, 6), "width": round(blank.center_width, 6)},
        "wall_depth_in": round(blank.wall_depth, 6),
        "slot_in": blank.slot,
        "blank_in": {"width": round(w, 6), "height": round(h, 6)},
    }
    if blank.hand_slots:
        meta["hand_slots"] = True
        meta["standard_die_cut_features"] = 2
        meta["die_cut_features"] = 2
    return meta


def _box_side_edges(f: Face, names: dict[str, tuple[str, str]]) -> None:
    """Reference lines for a fixed horizontal face (base or top): box-side names only,
    no generic left/right/top/bottom (docs/DESIGN-SYSTEM.md, Geometry contract)."""
    w, h = f.width, f.height
    sides = {
        "bottom": ((0.0, 0.0), (w, 0.0), (0.0, 1.0)),
        "top": ((0.0, h), (w, h), (0.0, -1.0)),
        "left": ((0.0, 0.0), (0.0, h), (1.0, 0.0)),
        "right": ((w, 0.0), (w, h), (-1.0, 0.0)),
    }
    for side, (a, b, n) in sides.items():
        phys, kind = names[side]
        f.lines[phys] = RefLine(f"{f.id}.{phys}", phys, kind, a, b, n)
    f.lines["centre_y"] = RefLine(f"{f.id}.centre_y", "centre_y", "centre", (0.0, h / 2), (w, h / 2), None)


def telescope_faces(blank: TelescopeBlank, board: Board) -> FaceMap:
    """Face map for Tel_Body_Side_Sl (body) or Tel_Lid_Side_SL (lid), seen from outside."""
    wd = blank.wall_depth
    bl = blank.center_length
    bw = blank.center_width
    h = blank.slot / 2
    x0, x1, x2, x3 = 0.0, wd, wd + bl, bl + 2 * wd
    y0, y1, y2, y3 = 0.0, wd, wd + bw, bw + 2 * wd
    lid = blank.is_lid

    faces: dict[str, Face] = {}
    hinges: dict[str, Hinge] = {}

    def add_hinge(hid: str, parent: str, child: str, a: Point, b: Point) -> None:
        hinges[hid] = Hinge(hid, parent, child, a, b, board.il, board.og)

    # --- centre panel (base on body, top on lid): outside view of inside-up blank (mirrored in x)
    cid = "top" if lid else "base"
    center = Face(cid, "base", cid, bl, bw, (x2, y1), (-1.0, 0.0), (0.0, 1.0))
    _box_side_edges(
        center,
        {
            "bottom": ("front_edge", "score"),
            "top": ("back_edge", "score"),
            "left": ("right_edge", "score"),
            "right": ("left_edge", "score"),
        },
    )
    _centre(center, bl / 2)
    center.material_centre_x = bl / 2
    center.polygon = center.corners_flat()
    center.up = (
        f"{'top panel of the lid' if lid else 'base panel of the tray'} seen from outside; "
        "use box-side edge names front_edge, back_edge, left_edge, right_edge (x runs from right_edge toward left_edge, "
        "y runs from front_edge toward back_edge)"
    )
    faces[cid] = center

    # --- four walls: +y is UP on the assembled box, +x is RIGHT seen from outside (all mirrored)
    score_side = "top" if lid else "bottom"
    open_side = "bottom" if lid else "top"
    score_name = "top_score" if lid else "bottom_score"
    wall_tb = {
        score_side: (score_name, "score"),
        open_side: ("open_edge", "open_edge"),
    }

    # Side walls (front and back, span bl - 2h along length, height wd)
    side_specs = (
        (
            "wall_front",
            (x2 - h, y0) if lid else (x1 + h, y1),
            (-1.0, 0.0) if lid else (1.0, 0.0),
            (0.0, 1.0 if lid else -1.0),
        ),
        (
            "wall_back",
            (x1 + h, y3) if lid else (x2 - h, y2),
            (1.0, 0.0) if lid else (-1.0, 0.0),
            (0.0, -1.0 if lid else 1.0),
        ),
    )
    for wid, origin, xa, ya in side_specs:
        f = Face(wid, "body", "side", bl - 2 * h, wd, origin, xa, ya)
        _edges(f, {**wall_tb, "left": ("left_edge", "free_edge"), "right": ("right_edge", "free_edge")})
        _centre(f, f.width / 2)
        f.material_centre_x = f.width / 2
        f.parent, f.hinge = cid, f"hinge_{wid}"
        f.polygon = f.corners_flat()
        f.up = (
            f"side wall ({wid}) seen from outside; +y is up on the {'lid (toward the top score)' if lid else 'tray (toward the open rim)'}; "
            "left and right are its slot edges (corner flaps fold inside behind both ends)"
        )
        # Corner flaps (width wd - h) tuck inside behind each end of the side walls.
        flap_w = wd - h
        _keep(
            f,
            "glue_landing",
            (0.0, 0.0, flap_w, f.height),
            "inside",
            f"left corner flap lands inside here, {flap_w:g} in wide",
        )
        _keep(
            f,
            "glue_landing",
            (f.width - flap_w, 0.0, f.width, f.height),
            "inside",
            f"right corner flap lands inside here, {flap_w:g} in wide",
        )
        faces[wid] = f

    add_hinge("hinge_wall_front", cid, "wall_front", (x2 - h, y1), (x1 + h, y1))
    add_hinge("hinge_wall_back", cid, "wall_back", (x1 + h, y2), (x2 - h, y2))

    # End walls (left and right, span bw along width, height wd)
    end_specs = (
        ("wall_left", (x0, y1) if lid else (x1, y2), (0.0, 1.0 if lid else -1.0), (1.0 if lid else -1.0, 0.0)),
        ("wall_right", (x3, y2) if lid else (x2, y1), (0.0, -1.0 if lid else 1.0), (-1.0 if lid else 1.0, 0.0)),
    )
    for wid, origin, xa, ya in end_specs:
        f = Face(wid, "body", "end", bw, wd, origin, xa, ya)
        _edges(f, {**wall_tb, "left": ("left_score", "score"), "right": ("right_score", "score")})
        _centre(f, f.width / 2)
        f.material_centre_x = f.width / 2
        f.parent, f.hinge = cid, f"hinge_{wid}"
        f.polygon = f.corners_flat()
        f.up = (
            f"end wall ({wid}) seen from outside; +y is up on the {'lid (toward the top score)' if lid else 'tray (toward the open rim)'}; "
            "left and right are its corner-flap scores"
        )
        faces[wid] = f

    add_hinge("hinge_wall_left", cid, "wall_left", (x1, y1), (x1, y2))
    add_hinge("hinge_wall_right", cid, "wall_right", (x2, y2), (x2, y1))

    # --- four corner flaps hinged off wall_left and wall_right
    corner_specs = (
        ("corner_left_front", "wall_left", x0, x1 - h, y0, y1, -1, (x1 - h, y1), (x0, y1)),
        ("corner_left_back", "wall_left", x0, x1 - h, y2, y3, 1, (x0, y2), (x1 - h, y2)),
        ("corner_right_front", "wall_right", x2 + h, x3, y0, y1, -1, (x3, y1), (x2 + h, y1)),
        ("corner_right_back", "wall_right", x2 + h, x3, y2, y3, 1, (x2 + h, y2), (x3, y2)),
    )
    for fid, parent, xa, xb, ya, yb, up, ha, hb in corner_specs:
        f = _rect_face(fid, "flap", "flap", xa, xb, ya, yb, up=up, mirror=True)
        _edges(
            f,
            {
                "top": ("free_edge", "cut"),
                "bottom": ("hinge", "score"),
                "left": ("left", "cut"),
                "right": ("right", "cut"),
            },
        )
        _centre(f, f.width / 2)
        f.material_centre_x = f.width / 2
        f.parent, f.hinge, f.panel = parent, f"hinge_{fid}", parent
        f.polygon = f.corners_flat()
        f.up = f"corner flap {fid} hinged to {parent}, seen from outside with its free edge up (folds inside the side wall)"
        faces[fid] = f
        add_hinge(f.hinge, parent, fid, ha, hb)

    fm = FaceMap(faces, hinges)
    walls = ["wall_front", "wall_right", "wall_back", "wall_left"]
    corners = ["corner_left_front", "corner_left_back", "corner_right_front", "corner_right_back"]
    fm.selectors = {
        "body_panels": walls,
        "walls": walls,
        "end_panels": ["wall_left", "wall_right"],
        "side_panels": ["wall_front", "wall_back"],
        "corner_flaps": corners,
    }
    why = "a side-slotted telescope tray/lid has four walls and four corner flaps, not RSC top/bottom flaps"
    for end in ("top", "bottom"):
        for name in (f"{end}_flaps", f"{end}_outer_flaps", f"{end}_inner_flaps"):
            fm.unavailable[name] = why
    return fm


# ----------------------------------------------------------------- the styles


def tel_body_side_sl(
    length: float,
    width: float,
    depth: float,
    b: Board,
    hand_slots: str = "standard",
) -> tuple[TelescopeBlank, dict[str, object]]:
    """Tel_Body_Side_Sl: side-slotted telescope body (tray).

    Base panel: (L + CAL) x (W + 2*CAL). Walls and corner flaps: D + IL.
    `hand_slots="standard"` replicates the two 3 1/2" x 1 1/4" full-radius (5/8" R)
    obround end-wall slots 2 1/2" from the open rim in the standard script.
    """
    blank = TelescopeBlank(
        length + b.cal,
        width + 2 * b.cal,
        depth + b.il,
        is_lid=False,
        hand_slots=(hand_slots == "standard"),
    )
    return blank, {
        "assembled_outside_in": {
            "length": round(length + 2 * b.cal, 6),
            "width": round(width + 3 * b.cal, 6),
            "depth": round(depth + b.cal, 6),
        },
    }


def tel_lid_side_sl(
    length: float,
    width: float,
    depth: float,
    b: Board,
) -> tuple[TelescopeBlank, dict[str, object]]:
    """Tel_Lid_Side_SL: side-slotted telescope lid.

    Top panel: (L + 3*CAL) x (W + 5*CAL). Walls and corner flaps: D + 2*IL.
    Flap-consistent clear inside (accounting for the lid's own two corner flaps
    folded inside the side walls): (L + 2*CAL) x (W + 2*CAL) x (D + IL).
    """
    blank = TelescopeBlank(length + 3 * b.cal, width + 5 * b.cal, depth + 2 * b.il, is_lid=True)
    return blank, {
        "lid_inside_in": {
            "length": round(length + 2 * b.cal, 6),
            "width": round(width + 2 * b.cal, 6),
            "depth": round(depth + b.il, 6),
        },
    }
