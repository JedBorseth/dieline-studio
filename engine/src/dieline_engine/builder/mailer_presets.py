"""Shop-standard presets built with `panel`, `glue_flap`, `wing_lock` and the tray kinds
(docs/DESIGN-SYSTEM.md, "Panel builder" phase 5 step 5).

Each preset re-expresses an R&L ArtiosCAD ServerLib standard's formulas as a
builder structure (score sizes) and declares its inside `targets` so the fold
model reports any difference between the standard's allowances and the builder's
generic rules. Every preset is flagged `calibrated=False` until verified by an
ArtiosCAD rebuild or calibrated sample-table export.

All 7 Phase 5.5 shop-standard presets are live:
- `4cnr_gl`               (4CNR-GL: four-corner glued tray)
- `file_box_1`            (File_Box_1: banker's / file box)
- `quadlock`              (QUADLOCK: 6-panel glued carton with integral divider)
- `tuck_123`              (TUCK_123: 1-2-3 bottom, tuck-top folding carton)
- `brake_shoe_wing_locks` (Brake_Shoe_Wing_Locks: wing-lock mailer)
- `meatbox_wl_df_1sl`     (MEATBOX_WL_DF_1SL: wing-lock + dust-flap + 1-slot rollover meat box)
- `brake_shoe_tuck_top`   (Brake_Shoe_Tuck_Top: tuck-top brake shoe mailer)
"""

from __future__ import annotations

from typing import Any

from ..boards import DEFAULT_BOARD, Board, get_board
from ..expressions import env_for, evaluate
from ..styles.slotted import glue_lug as standard_glue_lug
from .presets import FLUTE, Preset, PresetInput, _flute, register


def _board(board: Any) -> Board:
    if isinstance(board, Board):
        return board
    return get_board(board or DEFAULT_BOARD)


def _eval_in(expr: Any, units: str, b: Board) -> float:
    k = 1.0 if units == "in" else 1 / 25.4
    return evaluate(expr, env_for(units, b), "length") * k


def _glue_lug_expr(d_val: Any, units: str, board: Any) -> str:
    b = _board(board)
    d_in = _eval_in(d_val, units, b)
    g = standard_glue_lug(d_in, b.cal, depth_inclusive=True)
    return "1.5in" if g >= 1.5 - 1e-6 else "1.25in"


# ------------------------------------------------------------------ 1. 4CNR-GL


def _4cnr_gl(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's 4CNR-GL four-corner glued tray:

    - PA=1 (side slots): P1X = L + CAL, P1Y = W + 2*CAL
    - PA=2 (end slots):  P1X = W + CAL, P1Y = L + 2*CAL
    - All four walls D + IL deep.
    - Four corner glue flaps attached to the left/right walls, D + IL wide,
      folding inside the front/back walls with 1/4 in slots, 10 deg inner / 3 deg
      outer tapers, and 45-degree corner-web diagonal folds.
    """
    side = v["slots"] == "side"
    p1x = "L + CAL" if side else "W + CAL"
    p1y = "W + 2*CAL" if side else "L + 2*CAL"
    diag = v["diagonal_rule"]
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "root": {"name": "base", "w": p1x, "h": p1y, "dims": "score"},
        "attach": [
            {"to": "base", "edge": "front", "name": "wall_front", "depth": "D + IL"},
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D + IL"},
            {"to": "base", "edge": "left", "name": "wall_left", "depth": "D + IL"},
            {"to": "base", "edge": "right", "name": "wall_right", "depth": "D + IL"},
            {
                "to": "wall_left",
                "edge": "left",
                "name": "glue_back_left",
                "kind": "glue_flap",
                "width": "D + IL",
                "taper": {"angles": [10, 3]},
                "mate": "wall_back",
                "seam": "inside",
                "diagonal_crease": diag,
            },
            {
                "to": "wall_left",
                "edge": "right",
                "name": "glue_front_left",
                "kind": "glue_flap",
                "width": "D + IL",
                "taper": {"angles": [3, 10]},
                "mate": "wall_front",
                "seam": "inside",
                "diagonal_crease": diag,
            },
            {
                "to": "wall_right",
                "edge": "left",
                "name": "glue_front_right",
                "kind": "glue_flap",
                "width": "D + IL",
                "taper": {"angles": [10, 3]},
                "mate": "wall_front",
                "seam": "inside",
                "diagonal_crease": diag,
            },
            {
                "to": "wall_right",
                "edge": "right",
                "name": "glue_back_right",
                "kind": "glue_flap",
                "width": "D + IL",
                "taper": {"angles": [3, 10]},
                "mate": "wall_back",
                "seam": "inside",
                "diagonal_crease": diag,
            },
        ],
        "corners": [
            {"between": ["wall_back", "glue_back_left"], "type": "slot", "width": "1/4in"},
            {"between": ["wall_back", "glue_back_right"], "type": "slot", "width": "1/4in"},
            {"between": ["wall_front", "glue_front_left"], "type": "slot", "width": "1/4in"},
            {"between": ["wall_front", "glue_front_right"], "type": "slot", "width": "1/4in"},
        ],
        "sequence": [
            "wall_left",
            "wall_right",
            "glue_back_left",
            "glue_front_left",
            "glue_back_right",
            "glue_front_right",
            "wall_back",
            "wall_front",
        ],
    }


def _4cnr_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    side = v["slots"] == "side"
    return [
        ("base", "w", "L" if side else "W", "inside length" if side else "inside width"),
        ("base", "h", "W" if side else "L", "inside width" if side else "inside length"),
        ("wall_back", "depth", "D", "inside depth"),
    ]


register(
    Preset(
        "4cnr_gl",
        "Four-corner glued tray, R&L 4CNR-GL",
        "R&L's 4CNR-GL standard: a four-corner glued tray with 1/4 in corner slots, 3 deg / 10 deg "
        "tapered corner glue flaps and 45-degree corner folds, using the standard's own formulas.",
        "tray",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput(
                "slots",
                "side (PA=1: P1X=L+CAL, P1Y=W+2*CAL) or end (PA=2: swapped)",
                "choice",
                "side",
                ("side", "end"),
            ),
            PresetInput(
                "diagonal_rule",
                "crease (CF2/DXF ready) or cut_crease (the standard's 1/2 1/2 cut & crease, unverified for export)",
                "choice",
                "crease",
                ("crease", "cut_crease"),
            ),
            FLUTE,
        ),
        _4cnr_gl,
        _4cnr_targets,
        rule=lambda v: None if v["L"] >= v["W"] else "Length must be >= Width (the 4CNR-GL standard's own check)",
        standard="4CNR-GL",
        notes=(
            "formulas copied from 4CNR-GL; not yet verified by an ArtiosCAD rebuild",
            "4CNR-GL uses P1X = L + CAL and P1Y = W + 2*CAL (extra thickness across the glued walls) vs the "
            "generic tray rule L + 2*IL x W + 2*IL",
            "1/4 in corner slots have square bottoms here; the ArtiosCAD script blends 1/8 in radii at the slot bottom",
        ),
    )
)


# ------------------------------------------------------------------ 2. File_Box_1


def _file_box_1(v: dict[str, Any], units: str, board: Any = None) -> dict[str, Any]:
    """R&L's File_Box_1 (banker's / file box):

    - Four body panels: W+4*CAL+IL, L+5*CAL, W+5*CAL, L+5*CAL; height D+CAL+IL.
    - Glue lug G = 1.5 if (D >= 12 or CAL > 3/16) else 1.25, 1/4 in taper, inside seam on P1.
    - Four double-creased top rollover liner walls: 2*CAL bridge + D+IL inner wall.
    - Fold-in bottom on P2 (W+4*CAL+IL) with D+CAL end flaps, plus inner floor on P4 (W+4*CAL+IL).
    """
    g_expr = _glue_lug_expr(v["D"], units, board)
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {"G": g_expr},
        "root": {"name": "P1", "w": "W + 4*CAL + IL", "h": "D + CAL + IL", "dims": "score"},
        "chains": [
            {
                "name": "body",
                "to": "P1",
                "edge": "right",
                "panels": [
                    {"name": "P2", "depth": "L + 5*CAL"},
                    {"name": "P3", "depth": "W + 5*CAL"},
                    {"name": "P4", "depth": "L + 5*CAL"},
                ],
            }
        ],
        "attach": [
            {
                "to": "P4",
                "edge": "free",
                "name": "glue_lug",
                "kind": "glue_flap",
                "width": "G",
                "taper": "1/4in",
                "mate": "P1",
                "seam": "inside",
            },
            # Top double-creased rollover liner walls (2*CAL bridge + D+IL inner wall) on P1..P4.
            {
                "to": "P1",
                "edge": "back",
                "name": "roll_bridge_1",
                "span": {"from": "left", "offset": 0, "length": "W + 4*CAL"},
                "depth": "2*CAL",
            },
            {"to": "roll_bridge_1", "edge": "free", "name": "roll_inner_1", "depth": "D + IL"},
            {
                "to": "P2",
                "edge": "right",
                "name": "roll_bridge_2",
                "span": {"centred": "L + CAL - 2*IL"},
                "depth": "2*CAL",
            },
            {"to": "roll_bridge_2", "edge": "free", "name": "roll_inner_2", "depth": "D + IL"},
            {
                "to": "P3",
                "edge": "right",
                "name": "roll_bridge_3",
                "span": {"centred": "W + 5*CAL - 2*IL"},
                "depth": "2*CAL",
            },
            {"to": "roll_bridge_3", "edge": "free", "name": "roll_inner_3", "depth": "D + IL"},
            {
                "to": "P4",
                "edge": "right",
                "name": "roll_bridge_4",
                "span": {"centred": "L + CAL - 2*IL"},
                "depth": "2*CAL",
            },
            {"to": "roll_bridge_4", "edge": "free", "name": "roll_inner_4", "depth": "D + IL"},
            # Fold-in bottom (on P2) with end flaps, and inner floor (on P4).
            {
                "to": "P2",
                "edge": "left",
                "name": "bottom",
                "span": {"centred": "L + 5*CAL - 2*IL"},
                "depth": "W + 4*CAL + IL",
            },
            {"to": "bottom", "edge": "left", "name": "bottom_flap_left", "depth": "D + CAL"},
            {"to": "bottom", "edge": "right", "name": "bottom_flap_right", "depth": "D + CAL"},
            {
                "to": "P4",
                "edge": "left",
                "name": "floor",
                "span": {"centred": "L + 3*CAL - 2*IL"},
                "depth": "W + 4*CAL + IL",
            },
        ],
        "sequence": [
            "bottom_flap_left",
            "bottom_flap_right",
            "bottom",
            "floor",
            "roll_inner_1",
            "roll_bridge_1",
            "roll_inner_2",
            "roll_bridge_2",
            "roll_inner_3",
            "roll_bridge_3",
            "roll_inner_4",
            "roll_bridge_4",
            "P2",
            "P3",
            "P4",
            "glue_lug",
        ],
    }


def _file_box_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [
        ("P2", "depth", "L", "inside length"),
        ("P3", "depth", "W", "inside width"),
        ("P1", "h", "D", "inside depth"),
    ]


register(
    Preset(
        "file_box_1",
        "File / banker's box, R&L File_Box_1",
        "R&L's File_Box_1 standard: glued 4-wall double-walled file box with 2*CAL rollover liner walls "
        "and fold-in bottom/floor panels. Add the standard 3 5/8 x 1 3/8 handholes via set_features.",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width (must be >= D)"),
            PresetInput("D", "inside depth (must be <= W)"),
            FLUTE,
        ),
        _file_box_1,
        _file_box_targets,
        rule=lambda v: (
            "Length must be >= Width (the File_Box_1 standard's own check)"
            if v["L"] < v["W"]
            else ("Depth must be <= Width (the File_Box_1 standard's own check)" if v["D"] > v["W"] else None)
        ),
        standard="File_Box_1",
        notes=(
            "formulas copied from File_Box_1; not yet verified by an ArtiosCAD rebuild",
            "File_Box_1 sizes the four body walls to W+4*CAL+IL, L+5*CAL, W+5*CAL, L+5*CAL to absorb "
            "its double-walled inner liners and bottom end flaps; FoldModel measures P3 between the outer "
            "walls (+4*CAL because roll_inner_2/4 step in 2*CAL+IL at the corners) and P1.h without the "
            "P2-hinged bottom (+CAL), while the 3D fold preview measures the inner-liner cavity at L x W",
            "handholes (1 3/8 x 3 5/8), double-creased end hand flaps (3 1/2 x 1 1/4), 1/2 in thumb notches "
            "and 3/16 x 3/16 bottom-flap perfs are added as features (set_features)",
        ),
    )
)


# ------------------------------------------------------------------ 3. QUADLOCK


def _quadlock(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's QUADLOCK (one-piece 6-panel glued carton with integral centre divider):

    - DLW=1 (divides length): P1A=P3A=P5A=L, P2A=P4A=P6A=W
    - DLW=2 (divides width):  P1A=P3A=P5A=W, P2A=P4A=P6A=L
    - P1 = (P1A+CAL)/2 + G, P2..P4 = P*A+CAL, P5 = (P5A+CAL)/2, P6 = P6A+CAL
    - DP = D + 5*CAL - 4*IL - 1/16, TF = BF = W/2 + CAL - 1/8 on P1..P5 with 3/8 slots
    - P6 recessed 3/16 top and bottom; glue_lug G wide (1/4 taper) glues to P3 inside.
    """
    div_l = v["division"] == "length"
    odd = "L" if div_l else "W"
    even = "W" if div_l else "L"
    attach: list[dict[str, Any]] = [
        {
            "to": "P5",
            "edge": "free",
            "name": "P6",
            "span": {"centred": "DP - 3/8in"},
            "depth": f"{even} + CAL",
        },
        {
            "to": "P6",
            "edge": "free",
            "name": "glue_lug",
            "kind": "glue_flap",
            "width": "G",
            "taper": "1/4in",
            "mate": "P3",
            "seam": "inside",
            "hinge_rule": v["hinge_rule"],
        },
        # Top and bottom flaps on P1..P5 (3/8 in slots across hinges are automatic).
        {"to": "P1", "edge": "back", "name": "P1_top_flap", "depth": "TF"},
        {"to": "P1", "edge": "front", "name": "P1_btm_flap", "depth": "BF"},
    ]
    for p in ("P2", "P3", "P4"):
        attach.append({"to": p, "edge": "right", "name": f"{p}_top_flap", "depth": "TF"})
        attach.append({"to": p, "edge": "left", "name": f"{p}_btm_flap", "depth": "BF"})
    p5_span = {"from": "hinge", "offset": 0, "length": f"({odd} + CAL)/2 - 3/16in"}
    attach.append({"to": "P5", "edge": "right", "name": "P5_top_flap", "span": p5_span, "depth": "TF"})
    attach.append({"to": "P5", "edge": "left", "name": "P5_btm_flap", "span": p5_span, "depth": "BF"})

    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "G": v["glue_lug"],
            "DP": "D + 5*CAL - 4*IL - 1/16in",
            "TF": "W/2 + CAL - 1/8in",
            "BF": "W/2 + CAL - 1/8in",
        },
        "root": {"name": "P1", "w": f"({odd} + CAL)/2 + G", "h": "DP", "dims": "score"},
        "chains": [
            {
                "name": "body",
                "to": "P1",
                "edge": "right",
                "panels": [
                    {"name": "P2", "depth": f"{even} + CAL"},
                    {"name": "P3", "depth": f"{odd} + CAL"},
                    {"name": "P4", "depth": f"{even} + CAL"},
                    {"name": "P5", "depth": f"({odd} + CAL)/2"},
                ],
            }
        ],
        "attach": attach,
        "sequence": ["glue_lug", "P6", "P5", "P4", "P3", "P2"],
    }


def _quadlock_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    div_l = v["division"] == "length"
    return [
        ("P3", "depth", "L" if div_l else "W", "inside length" if div_l else "inside width"),
        ("P2", "depth", "W" if div_l else "L", "inside width" if div_l else "inside length"),
        ("P1", "h", "D", "inside depth"),
    ]


register(
    Preset(
        "quadlock",
        "One-piece divided carton, R&L QUADLOCK",
        "R&L's QUADLOCK standard: a 6-panel glued carton whose 6th panel folds across the interior as "
        "an integral centre divider and glues to the opposite wall, with regular 3/8 in slotted flaps.",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput(
                "division",
                "length (DLW=1: divider splits length) or width (DLW=2: splits width)",
                "choice",
                "length",
                ("length", "width"),
            ),
            PresetInput("glue_lug", "glue lug width G (default 1 1/2 in)", "length", "1.5in"),
            PresetInput(
                "hinge_rule",
                "crease (CF2/DXF ready) or perf (the standard's 1/2 1/2 perf on the divider lug, unverified for export)",
                "choice",
                "crease",
                ("crease", "perf"),
            ),
            FLUTE,
        ),
        _quadlock,
        _quadlock_targets,
        rule=lambda v: None if v["L"] >= v["W"] else "Length must be >= Width (the QUADLOCK standard's own check)",
        standard="QUADLOCK",
        notes=(
            "formulas copied from QUADLOCK; not yet verified by an ArtiosCAD rebuild",
            "body depth uses the shop RSC formula D + 5*CAL - 4*IL - 1/16; TF and BF are computed exactly "
            "(ArtiosCAD rounds TF/BF to 1/16)",
            "P1 extends by G to overlap P5 on the divided face; P6 folds inside as the centre divider and "
            "glue_lug lands on P3's inside surface",
        ),
    )
)


# ------------------------------------------------------------------ 4. TUCK_123


def _tuck_123(v: dict[str, Any], units: str, board: Any = None) -> dict[str, Any]:
    """R&L's TUCK_123 (1-2-3 snap-lock bottom, tuck-top folding carton):

    - P1 = W + IL, P2 = L + CAL, P3 = W + CAL, P4 = L + CAL, DP = D + CAL.
    - Glue lug G = 1.5 if (D >= 12 or CAL >= 3/16) else 1.25, 1/4 in taper, inside seam on P1.
    - Bottom 1-2-3 flaps: BF = min(L/2 - 1/16, W/2 + IL + BLP) on P1/P3, W/2 + IL + BLP on P2 (rounded 1/2) & P4.
    - Top: dust/minor flaps TF = max(L/2 - 1, 1/2) on P1/P3 (5 deg taper; 1/2 in floor guards tiny L <= 2
      above the script's raw L/2 - 1), lid LP = W + IL on P4, rounded tuck panel.
    """
    g_expr = _glue_lug_expr(v["D"], units, board)
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "G": g_expr,
            "BLG": v["btm_lug"],
            "BLP": v["btm_overlap"],
            "TF": "max(L/2 - 1in, 1/2in)",
            "BF": "min(L/2 - 1/16in, W/2 + IL + BLP)",
            "TUCK": v["tuck_depth"],
        },
        "root": {"name": "P1", "w": "W + IL", "h": "D + CAL", "dims": "score"},
        "chains": [
            {
                "name": "body",
                "to": "P1",
                "edge": "right",
                "panels": [
                    {"name": "P2", "depth": "L + CAL"},
                    {"name": "P3", "depth": "W + CAL"},
                    {"name": "P4", "depth": "L + CAL"},
                ],
            }
        ],
        "attach": [
            {
                "to": "P4",
                "edge": "free",
                "name": "glue_lug",
                "kind": "glue_flap",
                "width": "G",
                "taper": "1/4in",
                "mate": "P1",
                "seam": "inside",
            },
            # Bottom 1-2-3 flaps.
            {
                "to": "P1",
                "edge": "front",
                "name": "btm_P1",
                "span": {"from": "left", "offset": 0, "length": "W"},
                "depth": "BF",
            },
            {
                "to": "P2",
                "edge": "left",
                "name": "btm_P2",
                "depth": "W/2 + IL + BLP",
                "profile": {"rounded": "1/2in"},
            },
            {
                "to": "P3",
                "edge": "left",
                "name": "btm_P3",
                "span": {"from": "hinge", "offset": "IL", "length": "W + CAL - IL"},
                "depth": "BF",
            },
            {
                "to": "P4",
                "edge": "left",
                "name": "btm_P4",
                "span": {"centred": "L + CAL - 2*IL"},
                "depth": "W/2 + IL + BLP",
            },
            # Top minor flaps, lid and tuck panel.
            {
                "to": "P1",
                "edge": "back",
                "name": "top_P1",
                "span": {"from": "left", "offset": 0, "length": "W - CAL"},
                "depth": "TF",
                "profile": {"tapered": [0, 5]},
            },
            {
                "to": "P3",
                "edge": "right",
                "name": "top_P3",
                "span": {"from": "hinge", "offset": "CAL + IL", "length": "W - IL"},
                "depth": "TF",
                "profile": {"tapered": [0, 5]},
            },
            {
                "to": "P4",
                "edge": "right",
                "name": "lid",
                "span": {"centred": "L + CAL - 2*IL"},
                "depth": "W + IL",
            },
            {
                "to": "lid",
                "edge": "free",
                "name": "tuck",
                "span": {"centred": "L - CAL - 4*IL"},
                "depth": "TUCK",
                "profile": {"rounded": "1/2in"},
            },
        ],
        "sequence": [
            "P2",
            "P3",
            "P4",
            "glue_lug",
            "btm_P4",
            "btm_P1",
            "btm_P3",
            "btm_P2",
            "top_P1",
            "top_P3",
            "tuck",
            "lid",
        ],
    }


def _tuck_123_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [
        ("P2", "depth", "L", "inside length"),
        ("P3", "depth", "W", "inside width"),
        ("P1", "h", "D", "inside depth"),
    ]


register(
    Preset(
        "tuck_123",
        "1-2-3 bottom tuck-top carton, R&L TUCK_123",
        "R&L's TUCK_123 folding carton: glued 4-panel body (W+IL, L+CAL, W+CAL, L+CAL), 1-2-3 bottom "
        "flap envelopes, tapered top minor flaps, lid (W+IL) and rounded tuck panel.",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput("btm_lug", "1-2-3 bottom lug BLG (default 1 1/2 in)", "length", "1.5in"),
            PresetInput("btm_overlap", "1-2-3 bottom overlap BLP (default 1 1/4 in)", "length", "1.25in"),
            PresetInput("tuck_depth", "top tuck flap depth (default 2 1/2 in)", "length", "2.5in"),
            FLUTE,
        ),
        _tuck_123,
        _tuck_123_targets,
        rule=lambda v: None if v["L"] >= v["W"] else "Length must be >= Width (the TUCK_123 standard's own check)",
        standard="TUCK_123",
        notes=(
            "formulas copied from TUCK_123; not yet verified by an ArtiosCAD rebuild",
            "P1 is W + IL (half a caliper shorter than P3 = W + CAL) to clear the inside glue seam",
            "top minor flaps use TF = max(L/2 - 1, 1/2) (a 1/2 in safety floor above the script's raw L/2 - 1 "
            "for very small L <= 2)",
            "1-2-3 interlocking bottom shoulder cuts, the lid's IL step-up, the 2 in friction-lock slit and "
            "front thumb notch are simplified to plain flap envelopes until confirmed by a TUCK_123 rebuild",
        ),
    )
)


# ------------------------------------------------------------------ 5. Brake_Shoe_Wing_Locks


def _brake_shoe_wing_locks(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's Brake_Shoe_Wing_Locks mailer:

    - Bottom (L + 5*CAL + 3*IL) x (W + CAL); front wall (L + 3*CAL - IL) x D with
      inner side flaps (W + IL) x (D - CAL - IL).
    - Back spine wall (L + 5*CAL + IL) x (D + CAL) with side walls (W + IL) x (D + CAL - 2*IL),
      bottom flaps BF1 = min(W + CAL + IL, min(W + 3*CAL, (L + 5*CAL)/2 - 1/32)), and double-creased
      rollover cavities (2*CAL + IL bridge + D - IL inner wall).
    - Lid (W + CAL + IL), front lid wall (L + 4*CAL) x D, and two wing_lock wings with
      radius D, setback CAL + IL and Wing Lock Small Radius WR (default 1/2 in).
    """
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "SL": v["slot_length"],
            "WR": v["wing_radius"],
            "BF": "min(W + 3*CAL, (L + 5*CAL)/2 - 1/32in)",
            "BF1": "min(W + CAL + IL, BF)",
        },
        "root": {"name": "bottom", "w": "L + 5*CAL + 3*IL", "h": "W + CAL", "dims": "score"},
        "attach": [
            # Front wall + inner side flaps (bottom-front in flat blank).
            {
                "to": "bottom",
                "edge": "front",
                "name": "wall_front",
                "span": {"centred": "L + 3*CAL - IL"},
                "depth": "D",
            },
            {
                "to": "wall_front",
                "edge": "left",
                "name": "inner_side_left",
                "span": {"from": "free", "offset": 0, "length": "D - CAL - IL"},
                "depth": "W + IL",
            },
            {
                "to": "wall_front",
                "edge": "right",
                "name": "inner_side_right",
                "span": {"from": "free", "offset": 0, "length": "D - CAL - IL"},
                "depth": "W + IL",
            },
            # Back spine wall + side walls + bottom flaps + rollover cavities.
            {
                "to": "bottom",
                "edge": "back",
                "name": "wall_back",
                "span": {"centred": "L + 5*CAL + IL"},
                "depth": "D + CAL",
            },
            # wall_back.left is on the box's right side; wall_back.right is on the box's left side.
            {
                "to": "wall_back",
                "edge": "left",
                "name": "side_right",
                "span": {"from": "hinge", "offset": "IL", "length": "D + CAL - 2*IL"},
                "depth": "W + IL",
            },
            {
                "to": "side_right",
                "edge": "left",
                "name": "btm_flap_right",
                "span": {"from": "hinge", "offset": "IL", "length": "W"},
                "depth": "BF1",
            },
            {"to": "side_right", "edge": "right", "name": "roll_bridge_right", "depth": "2*CAL + IL"},
            {"to": "roll_bridge_right", "edge": "free", "name": "roll_inner_right", "depth": "D - IL"},
            {
                "to": "wall_back",
                "edge": "right",
                "name": "side_left",
                "span": {"from": "hinge", "offset": "IL", "length": "D + CAL - 2*IL"},
                "depth": "W + IL",
            },
            {
                "to": "side_left",
                "edge": "right",
                "name": "btm_flap_left",
                "span": {"from": "hinge", "offset": "IL", "length": "W"},
                "depth": "BF1",
            },
            {"to": "side_left", "edge": "left", "name": "roll_bridge_left", "depth": "2*CAL + IL"},
            {"to": "roll_bridge_left", "edge": "free", "name": "roll_inner_left", "depth": "D - IL"},
            # Lid + lid front wall + two wing locks catching in the side rollover cavities.
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W + CAL + IL"},
            {
                "to": "lid",
                "edge": "free",
                "name": "lid_front",
                "span": {"centred": "L + 4*CAL"},
                "depth": "D",
            },
            {
                "to": "lid_front",
                "edge": "left",
                "name": "wing_right",
                "kind": "wing_lock",
                "small_radius": "WR",
                "setback": "CAL + IL",
                "mates": {"face": "side_right", "inner_face": "roll_inner_right", "mode": "cavity"},
            },
            {
                "to": "lid_front",
                "edge": "right",
                "name": "wing_left",
                "kind": "wing_lock",
                "small_radius": "WR",
                "setback": "CAL + IL",
                "mates": {"face": "side_left", "inner_face": "roll_inner_left", "mode": "cavity"},
            },
        ],
        "sequence": [
            "wall_front",
            "inner_side_left",
            "inner_side_right",
            "btm_flap_left",
            "btm_flap_right",
            "wall_back",
            "side_left",
            "side_right",
            "roll_bridge_left",
            "roll_inner_left",
            "roll_bridge_right",
            "roll_inner_right",
            "lid",
            "lid_front",
            "wing_left",
            "wing_right",
        ],
    }


def _brake_shoe_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    return [
        ("bottom", "w", "L", "inside length"),
        ("bottom", "h", "W", "inside width"),
        ("wall_back", "depth", "D", "inside depth"),
    ]


register(
    Preset(
        "brake_shoe_wing_locks",
        "Brake-shoe wing-lock mailer, R&L Brake_Shoe_Wing_Locks",
        "R&L's Brake_Shoe_Wing_Locks mailer: rollover side cavities, bottom flaps (BF1), hinged lid "
        "and front wing locks with circular cam arcs and Wing Lock Small Radius (WR, default 1/2 in).",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput("slot_length", "rollover lock slot length SL (default 1 1/4 in)", "length", "1.25in"),
            PresetInput("wing_radius", "Wing Lock Small Radius WR (default 1/2 in)", "length", "0.5in"),
            FLUTE,
        ),
        _brake_shoe_wing_locks,
        _brake_shoe_targets,
        rule=lambda v: (
            None if v["L"] >= v["W"] else "Length must be >= Width (the Brake_Shoe_Wing_Locks standard's own check)"
        ),
        standard="Brake_Shoe_Wing_Locks",
        notes=(
            "formulas copied from Brake_Shoe_Wing_Locks; not yet verified by an ArtiosCAD rebuild",
            "BF and BF1 are computed exactly (ArtiosCAD rounds them to 1/16); wall_front is L + 3*CAL - IL "
            "per the script (stepping in CAL + IL each side from L + 5*CAL + IL, vs L + 4*CAL - IL on "
            "Brake_Shoe_Tuck_Top which steps in IL from L + 4*CAL + IL)",
            "FoldModel measures bottom.w as its raw score L + 5*CAL + 3*IL (+5*CAL + 3*IL) because side_left "
            "and side_right hinge off wall_back rather than bottom; the 3D fold preview measures between the "
            "inner rollover walls (L - IL on 32 B KR)",
            "wing locks reproduce the exact radius-D cam arc, CAL+IL setback and WR small-radius shoulder "
            "seating inside the rollover side cavities",
        ),
    )
)


# ------------------------------------------------------------------ 6 & 7. MEATBOX_WL_DF_1SL & Brake_Shoe_Tuck_Top


def meatbox_formulas(L: float, W: float, D: float, b: Board, sl: float = 2.0, wr: float = 0.5) -> dict[str, float]:
    """Exact MEATBOX_WL_DF_1SL score-to-score formulas (inches) from the ServerLib script.

    Verified against sample-table DXF (32 B KR, L=5.5, W=5.75, D=2.5, SL=1.75, WR=0.5):
    blank width = D + (W+CAL) + (D+CAL) + (W+CAL+IL) + D = 19.4375 in,
    blank height = (L+7*CAL+IL) + 2*((D+IL) + (2*CAL+IL) + D + (CAL+IL)) = 17.5625 in.
    """
    cal, il = b.cal, b.il
    tf = min(2 * D + 6 * cal, W / 2)
    return {
        "bottom_w": W + cal,
        "bottom_l": L + 7 * cal + il,
        "front_wall": D,
        "back_wall": D + cal,
        "lid": W + cal + il,
        "lid_w": L + cal,
        "lid_front": D,
        "lid_front_w": L + 6 * cal,
        "roll_outer": D + il,
        "roll_bridge": 2 * cal + il,
        "roll_inner": D,
        "lock_tab_depth": cal + il,
        "lock_slot_w": 3 * cal,
        "lock_slot_l": sl,
        "dust_flap": tf,
        "wing_radius": D,
        "wing_small_radius": wr,
        "wing_setback": cal + il,
        "wing_hinge_len": D - (cal + il),
        "blank_w": D + (W + cal) + (D + cal) + (W + cal + il) + D,
        "blank_h": (L + 7 * cal + il) + 2 * ((D + il) + (2 * cal + il) + D + (cal + il)),
    }


def _meatbox_wl_df_1sl(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's MEATBOX_WL_DF_1SL structure using dust_flap, rollover, lock_tab and wing_lock."""
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "SL": v["slot_length"],
            "WR": v["wing_radius"],
            "TF": "min(2*D + 6*CAL, W/2)",
        },
        "root": {"name": "bottom", "w": "L + 7*CAL + IL", "h": "W + CAL", "dims": "score"},
        "attach": [
            {"to": "bottom", "edge": "front", "name": "wall_front", "depth": "D"},
            {
                "to": "wall_front",
                "edge": "left",
                "name": "dust_front_left",
                "kind": "dust_flap",
                "length": "TF",
                "inset": "CAL + IL",
                "setback": "1/4in",
                "taper": 10,
            },
            {
                "to": "wall_front",
                "edge": "right",
                "name": "dust_front_right",
                "kind": "dust_flap",
                "length": "TF",
                "inset": "CAL + IL",
                "setback": "1/4in",
                "taper": 10,
            },
            {"to": "bottom", "edge": "back", "name": "wall_back", "depth": "D + CAL"},
            {
                "to": "wall_back",
                "edge": "left",
                "name": "dust_back_right",
                "kind": "dust_flap",
                "span": {"from": "hinge", "offset": 0, "length": "D"},
                "length": "TF",
                "inset": "IL",
                "setback": "1/4in",
                "taper": 10,
            },
            {
                "to": "wall_back",
                "edge": "right",
                "name": "dust_back_left",
                "kind": "dust_flap",
                "span": {"from": "hinge", "offset": 0, "length": "D"},
                "length": "TF",
                "inset": "IL",
                "setback": "1/4in",
                "taper": 10,
            },
            {"to": "bottom", "edge": "left", "name": "wall_left", "depth": "D + IL"},
            {
                "to": "wall_left",
                "edge": "free",
                "name": "roll_left",
                "kind": "rollover",
                "bridge": "2*CAL + IL",
                "depth": "D",
                "traps": ["dust_front_left", "dust_back_left"],
            },
            {
                "to": "roll_left",
                "edge": "free",
                "name": "lock_left",
                "kind": "lock_tab",
                "tabs": {"centred": "SL"},
                "depth": "CAL + IL",
                "mates": {"face": "bottom", "near": "left"},
                "slot": {"from": "edge", "depth": "max(3*CAL, 2*CAL + IL + OG)", "clearance": 0, "corners": "square"},
            },
            {"to": "bottom", "edge": "right", "name": "wall_right", "depth": "D + IL"},
            {
                "to": "wall_right",
                "edge": "free",
                "name": "roll_right",
                "kind": "rollover",
                "bridge": "2*CAL + IL",
                "depth": "D",
                "traps": ["dust_front_right", "dust_back_right"],
            },
            {
                "to": "roll_right",
                "edge": "free",
                "name": "lock_right",
                "kind": "lock_tab",
                "tabs": {"centred": "SL"},
                "depth": "CAL + IL",
                "mates": {"face": "bottom", "near": "right"},
                "slot": {"from": "edge", "depth": "max(3*CAL, 2*CAL + IL + OG)", "clearance": 0, "corners": "square"},
            },
            {
                "to": "wall_back",
                "edge": "free",
                "name": "lid",
                "span": {"centred": "L + 6*CAL"},
                "depth": "W + CAL + IL",
            },
            {
                "to": "lid",
                "edge": "free",
                "name": "lid_front",
                "depth": "D",
            },
            {
                "to": "lid_front",
                "edge": "left",
                "name": "wing_right",
                "kind": "wing_lock",
                "small_radius": "WR",
                "setback": "CAL + IL",
                "mates": {"face": "wall_right", "inner_face": "roll_right", "mode": "cavity"},
            },
            {
                "to": "lid_front",
                "edge": "right",
                "name": "wing_left",
                "kind": "wing_lock",
                "small_radius": "WR",
                "setback": "CAL + IL",
                "mates": {"face": "wall_left", "inner_face": "roll_left", "mode": "cavity"},
            },
        ],
        "sequence": [
            "wall_front",
            "dust_front_left",
            "dust_front_right",
            "wall_back",
            "dust_back_left",
            "dust_back_right",
            "wall_left",
            "roll_left",
            "lock_left",
            "wall_right",
            "roll_right",
            "lock_right",
            "lid",
            "lid_front",
            "wing_left",
            "wing_right",
        ],
    }


register(
    Preset(
        "meatbox_wl_df_1sl",
        "Meat box (wing locks + dust flaps + 1-slot rollover), R&L MEATBOX_WL_DF_1SL",
        "R&L's MEATBOX_WL_DF_1SL mailer / meat box: front and back dust flaps (TF = min(2*D+6*CAL, W/2)), "
        "single-slot rollover end walls (2*CAL + IL bridge, centred lock tab/slot) and front wing locks "
        "(radius D, CAL + IL setback, Wing Lock Small Radius WR default 1/2 in).",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W and > D)"),
            PresetInput("W", "inside width (must be > D)"),
            PresetInput("D", "inside depth (must be < L and < W)"),
            PresetInput("slot_length", "rollover lock slot length SL (default 2 in)", "length", "2in"),
            PresetInput("wing_radius", "Wing Lock Small Radius WR (default 1/2 in)", "length", "0.5in"),
            FLUTE,
        ),
        _meatbox_wl_df_1sl,
        lambda v: [
            ("bottom", "w", "L", "inside length"),
            ("bottom", "h", "W", "inside width"),
            ("wall_front", "depth", "D", "inside depth"),
        ],
        rule=lambda v: (
            "Length must be >= Width (the MEATBOX_WL_DF_1SL standard's own check)"
            if v["L"] < v["W"]
            else (
                "Depth must be < Length and Width (the MEATBOX_WL_DF_1SL standard's own check)"
                if not (v["D"] < v["L"] and v["D"] < v["W"])
                else None
            )
        ),
        standard="MEATBOX_WL_DF_1SL",
        notes=(
            "formulas copied from MEATBOX_WL_DF_1SL and corroborated against a real 32 B KR sample-table DXF "
            "(blank size and wing geometry match to 0.0001 in); not yet verified by an ArtiosCAD rebuild",
            "bottom length L + 7*CAL + IL absorbs two rollover cavities, dust flaps and wing locks "
            "(measuring L + 3*IL between the inner rollover walls on 32 B KR); lock slot depth is 3*CAL "
            "(widened to 2*CAL + IL + OG on boards where IL + OG > CAL)",
            "lid is drawn L + 6*CAL wide to carry lid_front and its wing locks directly; the script's separate "
            "L + CAL lid with side ears is simplified to the continuous L + 6*CAL lid envelope",
        ),
    )
)


def brake_shoe_tuck_formulas(
    L: float, W: float, D: float, b: Board, sl: float = 1.5, tf: float = 1.25
) -> dict[str, float]:
    """Exact Brake_Shoe_Tuck_Top score-to-score formulas (inches) from the ServerLib script."""
    cal, il = b.cal, b.il
    bf = min(W + 3 * cal, (L + cal) / 2 - 1 / 32)
    return {
        "body_w": L + 4 * cal + il,
        "bottom_w": L + 4 * cal + 3 * il,
        "bottom_h": W + cal,
        "wall_back": D + cal,
        "wall_front": D,
        "wall_front_w": L + 4 * cal - il,
        "side_w": W + il,
        "roll_bridge": 2 * cal,
        "roll_inner": D - il,
        "lock_slot_w": 2 * cal + il,
        "lock_slot_l": sl,
        "btm_flap": bf,
        "lid": W + il,
        "tuck_flap": tf,
        "tuck_inset": 2 * cal + il,
        "tuck_radius": 3 / 8,
        "blank_w": (L + 4 * cal + il) + 2 * (W + il),
        "blank_h": D + (W + cal) + (D + cal) + (W + il) + tf,
    }


def _brake_shoe_tuck_top(v: dict[str, Any], units: str) -> dict[str, Any]:
    """R&L's Brake_Shoe_Tuck_Top structure using tuck_flap."""
    return {
        "units": units,
        "flute": _flute(v, "y"),
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "SL": v["slot_length"],
            "TF": v["tuck_flap"],
            "BF": "min(W + 3*CAL, (L + CAL)/2 - 1/32in)",
        },
        "root": {"name": "bottom", "w": "L + 4*CAL + 3*IL", "h": "W + CAL", "dims": "score"},
        "attach": [
            {
                "to": "bottom",
                "edge": "front",
                "name": "wall_front",
                "span": {"centred": "L + 4*CAL - IL"},
                "depth": "D",
            },
            {
                "to": "wall_front",
                "edge": "left",
                "name": "inner_side_left",
                "span": {"from": "free", "offset": 0, "length": "D - CAL - IL"},
                "depth": "W + IL",
            },
            {
                "to": "wall_front",
                "edge": "right",
                "name": "inner_side_right",
                "span": {"from": "free", "offset": 0, "length": "D - CAL - IL"},
                "depth": "W + IL",
            },
            {
                "to": "bottom",
                "edge": "back",
                "name": "wall_back",
                "span": {"centred": "L + 4*CAL + IL"},
                "depth": "D + CAL",
            },
            {
                "to": "wall_back",
                "edge": "left",
                "name": "side_right",
                "span": {"from": "hinge", "offset": "IL", "length": "D + CAL - 2*IL"},
                "depth": "W + IL",
            },
            {
                "to": "side_right",
                "edge": "left",
                "name": "btm_flap_right",
                "span": {"from": "hinge", "offset": "IL", "length": "W"},
                "depth": "BF",
            },
            {"to": "side_right", "edge": "right", "name": "roll_bridge_right", "depth": "2*CAL"},
            {"to": "roll_bridge_right", "edge": "free", "name": "roll_inner_right", "depth": "D - IL"},
            {
                "to": "wall_back",
                "edge": "right",
                "name": "side_left",
                "span": {"from": "hinge", "offset": "IL", "length": "D + CAL - 2*IL"},
                "depth": "W + IL",
            },
            {
                "to": "side_left",
                "edge": "right",
                "name": "btm_flap_left",
                "span": {"from": "hinge", "offset": "IL", "length": "W"},
                "depth": "BF",
            },
            {"to": "side_left", "edge": "left", "name": "roll_bridge_left", "depth": "2*CAL"},
            {"to": "roll_bridge_left", "edge": "free", "name": "roll_inner_left", "depth": "D - IL"},
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W + IL"},
            {
                "to": "lid",
                "edge": "free",
                "name": "tuck",
                "kind": "tuck_flap",
                "depth": "TF",
                "shoulder": "2*CAL + IL",
                "radius": "3/8in",
            },
        ],
        "sequence": [
            "wall_front",
            "inner_side_left",
            "inner_side_right",
            "btm_flap_left",
            "btm_flap_right",
            "wall_back",
            "side_left",
            "side_right",
            "roll_bridge_left",
            "roll_inner_left",
            "roll_bridge_right",
            "roll_inner_right",
            "lid",
            "tuck",
        ],
    }


register(
    Preset(
        "brake_shoe_tuck_top",
        "Brake-shoe tuck-top mailer, R&L Brake_Shoe_Tuck_Top",
        "R&L's Brake_Shoe_Tuck_Top mailer: rollover side walls (2*CAL bridge), bottom flaps (BF) and "
        "a friction tuck-top lid (TF default 1 1/4 in, 2*CAL + IL shoulder, 3/8 in tip radius).",
        "wrap",
        (
            PresetInput("L", "inside length (must be >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput("slot_length", "rollover lock slot length SL (default 1 1/2 in)", "length", "1.5in"),
            PresetInput("tuck_flap", "tuck flap depth TF (default 1 1/4 in)", "length", "1.25in"),
            FLUTE,
        ),
        _brake_shoe_tuck_top,
        _brake_shoe_targets,
        rule=lambda v: (
            None if v["L"] >= v["W"] else "Length must be >= Width (the Brake_Shoe_Tuck_Top standard's own check)"
        ),
        standard="Brake_Shoe_Tuck_Top",
        notes=(
            "formulas copied from Brake_Shoe_Tuck_Top; not yet verified by an ArtiosCAD rebuild",
            "BF is computed exactly (ArtiosCAD rounds BF to 1/16); wall_front is L + 4*CAL - IL per the "
            "script (vs L + 3*CAL - IL on Brake_Shoe_Wing_Locks)",
            "FoldModel measures bottom.w as its raw score L + 4*CAL + 3*IL because side_left/right hinge off "
            "wall_back rather than bottom; the 3D fold preview measures between the inner rollover walls "
            "(L - IL on 32 B KR); the front-wall 1/2 in thumb notch can be added via set_features",
            "slot_length (SL) is accepted for parity with the standard, while the tuck currently uses a "
            "friction catch without a front-wall slot cut until calibrated",
        ),
    )
)
