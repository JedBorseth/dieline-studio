"""Tray presets: the shop's die-cut tray standards re-expressed as builder structures (phase 5 step 3).

Each one writes the standard's own formulas as score sizes (and the kinds' parameters where the standard
differs from the builder's generic rules), so the part draws what the standard draws. Where they differ from
the generic rules is recorded in docs/DESIGN-SYSTEM.md, "Builder as built". All are flagged not calibrated
until an ArtiosCAD rebuild or a real export confirms them.

- `dc_tray_2_rollovers` (DC_TRAY_2_ROLLOVERS): a tray with rollovers on two opposite walls, dust (tuck)
  flaps on the other two, and lock tabs into slots at the base of the rolled walls.
- `dc_tray_4_rollovers` (DC_TRAY_4_ROLLOVERS): rollovers on all four walls; the long walls own the dust flaps.
- `can_style_tray` (Can_Style_Tray): four walls and corner locks: a corner flap on each end of the long
  walls whose tongue weaves through an L-slit in the short wall.
- `cow` (COW): a cover with side panels and major flaps that meet over the top, and end panels with tucks.
"""

from __future__ import annotations

from typing import Any

from .presets import FLUTE, Preset, PresetInput, register

DC2_TF = "min(2*D + 4*CAL + IL, BP1/2)"
DC4_TF = "min(2*D + 4*CAL + IL, W/2)"
COW_MF = "round((W + CAL)/2, 1/16in)"

# A wall's side edges, seen from outside with its free edge up: which box side each one is on.
SIDE_EDGES = {
    "front": {"left": "left", "right": "right"},
    "back": {"left": "right", "right": "left"},
    "left": {"left": "back", "right": "front"},
    "right": {"left": "front", "right": "back"},
}


def _edge_towards(wall_side: str, box_side: str) -> str:
    return next(e for e, s in SIDE_EDGES[wall_side].items() if s == box_side)


def _l_ge_w(v: dict[str, float]) -> str | None:
    return None if v["L"] >= v["W"] - 1e-9 else "Length must be >= Width (the standard's own check)"


# ------------------------------------------------------------------ DC_TRAY_2_ROLLOVERS


def _dc2(v: dict[str, Any], units: str) -> dict[str, Any]:
    """DC_TRAY_2_ROLLOVERS (inches):

    - bottom BP1 x BP2: side rollovers (RL > 1) L + CAL by W + 5*CAL + IL; end rollovers W + CAL by
      L + 5*CAL + IL. The rolled walls are on BP1's edges.
    - plain walls D deep, shortened IL at each end, owning the tuck (dust) flaps: TF = min(2*D + 4*CAL + IL,
      BP1/2) long, the edge along the base set in IL with a 45 degree start, stepped back 1/4 past the
      rollover's top and tapered 10 degrees.
    - rolled walls: outer D + IL (lapping IL past each corner), bridge 2*CAL, inner wall D, stepped in 2*IL a
      side across the bridge; tabs SL long at SD from the plain walls' creases, CAL + IL deep with 45 degree
      sides, into slots SL x (2*CAL + IL) opening from the bottom's crease, square cornered.
    """
    side = v["rollovers"] == "side"
    bp1, bp2 = ("L + CAL", "W + 5*CAL + IL") if side else ("W + CAL", "L + 5*CAL + IL")
    s: dict[str, Any] = {
        "units": units,
        "flute": v.get("flute") or "y",
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {"BP1": bp1, "SD": v["slot_distance"], "SL": v["slot_length"]},
        "root": {"name": "bottom", "w": "BP1", "h": bp2, "dims": "score"},
        "attach": [],
        "sequence": [],
    }
    s["params"]["TF"] = v["tuck"]
    plain, rolled = ("left", "right"), ("front", "back")
    for p in plain:
        s["attach"].append({"to": "bottom", "edge": p, "name": f"wall_{p}", "depth": "D"})
        s["sequence"].append(f"wall_{p}")
        for r in rolled:
            name = f"tuck_{p}_{r}"
            s["attach"].append(
                {
                    "to": f"wall_{p}",
                    "edge": _edge_towards(p, r),
                    "name": name,
                    "kind": "dust_flap",
                    "length": "TF",
                    "taper": 10,
                    "inset": "IL",
                    "setback": "1/4in",
                }
            )
            s["sequence"].append(name)
    for r in rolled:
        s["attach"] += [
            {"to": "bottom", "edge": r, "name": f"wall_{r}", "depth": "D + IL"},
            {
                "to": f"wall_{r}",
                "edge": "free",
                "name": f"roll_{r}",
                "kind": "rollover",
                "bridge": "2*CAL",
                "traps": [f"tuck_{p}_{r}" for p in plain],
            },
            {
                "to": f"roll_{r}",
                "edge": "free",
                "name": f"locks_{r}",
                "kind": "lock_tab",
                "tabs": [
                    {"from": "left", "offset": "SD - IL", "length": "SL"},
                    *([{"centred": "SL"}] if v["centre_tab"] == "yes" else []),
                    {"from": "right", "offset": "SD - IL", "length": "SL"},
                ],
                "depth": "CAL + IL",
                "mates": {"face": "bottom", "near": r},
                "slot": {"from": "edge", "depth": "2*CAL + IL", "clearance": 0, "corners": "square"},
            },
        ]
        s["sequence"] += [f"wall_{r}", f"roll_{r}", f"locks_{r}"]
    return s


def _dc2_targets(v: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    side = v["rollovers"] == "side"
    a, b = ("L", "W") if side else ("W", "L")
    return [
        ("bottom", "w", a, "inside between the plain walls"),
        ("bottom", "h", b, "inside between the inner walls"),
        ("wall_left", "depth", "D", "inside depth"),
    ]


register(
    Preset(
        "dc_tray_2_rollovers",
        "Die-cut tray, 2 rollovers (R&L DC_TRAY_2_ROLLOVERS)",
        "R&L's DC_TRAY_2_ROLLOVERS: a die-cut tray with rollovers on two opposite walls (the ends, or the sides), "
        "tuck flaps on the plain walls trapped inside the rollovers, and lock tabs into slots at the base of "
        "the rolled walls. The standard's own formulas, as score sizes.",
        "tray",
        (
            PresetInput("L", "inside length (L >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput(
                "rollovers",
                "end: rollovers on the end walls (the standard's default); side: on the side walls",
                "choice",
                "end",
                ("end", "side"),
            ),
            PresetInput("slot_distance", "SD: from the plain wall's crease to the slot", "length", "1.5in"),
            PresetInput("slot_length", "SL: slot and tab length", "length", "2in"),
            PresetInput("tuck", "TF: tuck flap length (the standard's formula by default)", "length", DC2_TF),
            PresetInput(
                "centre_tab",
                "yes: a third tab and slot centred on each rolled wall (not in the standard; designers add it on "
                "long walls)",
                "choice",
                "no",
                ("no", "yes"),
            ),
            FLUTE,
        ),
        _dc2,
        _dc2_targets,
        rule=_l_ge_w,
        standard="DC_TRAY_2_ROLLOVERS",
        notes=(
            "formulas copied from the DC_TRAY_2_ROLLOVERS construction script; not yet verified by an ArtiosCAD "
            "rebuild",
            "the standard's own check: L >= W",
            "the gating reference for rollover trays (DESIGN-SYSTEM.md, Fold model)",
        ),
    )
)

# ------------------------------------------------------------------ DC_TRAY_4_ROLLOVERS


def _dc4(v: dict[str, Any], units: str) -> dict[str, Any]:
    """DC_TRAY_4_ROLLOVERS (inches): bottom L + 4*CAL + IL by W + 4*CAL + IL; every wall D + IL, bridge 2*CAL,
    inner wall D, tabs CAL + IL deep. The long walls own the tuck flaps (D high, TF = min(2*D + 4*CAL + IL, W/2)
    long, set in IL, stepped back to 1/4 from the bottom's crease past the rollover's top, tapered 15 degrees)
    and step their inner walls in 2*CAL; the short walls lap IL past each corner and step in 2*IL. Side tabs
    SL at SD from the short walls' creases; end tabs SL2 at SD2 from the long walls' creases; slots open from
    the crease, 2*CAL + IL deep."""
    s: dict[str, Any] = {
        "units": units,
        "flute": v.get("flute") or "y",
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {
            "SD": v["slot_distance"],
            "SL": v["slot_length"],
            "SD2": v["slot_distance_end"],
            "SL2": v["slot_length_end"],
            "TF": v["tuck"],
        },
        "root": {"name": "bottom", "w": "L + 4*CAL + IL", "h": "W + 4*CAL + IL", "dims": "score"},
        "attach": [],
        "sequence": [],
    }
    longs, shorts = ("front", "back"), ("left", "right")
    for w in longs:
        s["attach"].append({"to": "bottom", "edge": w, "name": f"wall_{w}", "depth": "D + IL"})
        s["sequence"].append(f"wall_{w}")
        for e in shorts:
            name = f"tuck_{w}_{e}"
            s["attach"].append(
                {
                    "to": f"wall_{w}",
                    "edge": _edge_towards(w, e),
                    "name": name,
                    "kind": "dust_flap",
                    "span": {"from": "hinge", "offset": 0, "length": "D"},
                    "length": "TF",
                    "taper": 15,
                    "inset": "IL",
                    "setback": "1/4in - IL",
                }
            )
            s["sequence"].append(name)
    for w in shorts + longs:
        long_wall = w in longs
        s["attach"] += [
            {"to": "bottom", "edge": w, "name": f"wall_{w}", "depth": "D + IL"} if not long_wall else None,
            {
                "to": f"wall_{w}",
                "edge": "free",
                "name": f"roll_{w}",
                "kind": "rollover",
                "bridge": "2*CAL",
                "traps": [] if long_wall else [f"tuck_{x}_{w}" for x in longs],
            },
            {
                "to": f"roll_{w}",
                "edge": "free",
                "name": f"locks_{w}",
                "kind": "lock_tab",
                "tabs": {
                    "pair": {"inset": "SD - IL - 2*CAL", "length": "SL"}
                    if long_wall
                    else {"inset": "SD2 - IL", "length": "SL2"}
                },
                "depth": "CAL + IL",
                "mates": {"face": "bottom", "near": w},
                "slot": {"from": "edge", "depth": "2*CAL + IL", "clearance": 0, "corners": "square"},
            },
        ]
        s["sequence"] += ([] if long_wall else [f"wall_{w}"]) + [f"roll_{w}", f"locks_{w}"]
    s["attach"] = [a for a in s["attach"] if a is not None]
    return s


register(
    Preset(
        "dc_tray_4_rollovers",
        "Die-cut tray, 4 rollovers (R&L DC_TRAY_4_ROLLOVERS)",
        "R&L's DC_TRAY_4_ROLLOVERS: a die-cut tray rolled over on all four walls, the long walls' tuck flaps "
        "trapped in the short walls' rollovers, and lock tabs on every inner wall. The standard's own "
        "formulas, as score sizes.",
        "tray",
        (
            PresetInput("L", "inside length (L >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth"),
            PresetInput(
                "slot_distance", "SD (side): from a short wall's crease to the long walls' slots", "length", "2in"
            ),
            PresetInput("slot_length", "SL (side): the long walls' slot and tab length", "length", "2in"),
            PresetInput(
                "slot_distance_end", "SD2 (end): from a long wall's crease to the short walls' slots", "length", "2in"
            ),
            PresetInput("slot_length_end", "SL2 (end): the short walls' slot and tab length", "length", "2in"),
            PresetInput("tuck", "TF: tuck flap length (the standard's formula by default)", "length", DC4_TF),
            FLUTE,
        ),
        _dc4,
        lambda v: [
            ("bottom", "w", "L", "inside length between the inner walls"),
            ("bottom", "h", "W", "inside width between the inner walls"),
        ],
        rule=_l_ge_w,
        standard="DC_TRAY_4_ROLLOVERS",
        notes=(
            "formulas copied from the DC_TRAY_4_ROLLOVERS construction script; not yet verified by an ArtiosCAD "
            "rebuild",
            "the standard's own check: L >= W",
        ),
    )
)

# ------------------------------------------------------------------ Can_Style_Tray

# Which end of each corner flap's free edge is at the base (fixed by the frames: see test_builder).
_CAN_BASE_END = {
    ("left", "back"): "left",
    ("left", "front"): "right",
    ("right", "front"): "left",
    ("right", "back"): "right",
}


def _can(v: dict[str, Any], units: str) -> dict[str, Any]:
    """Can_Style_Tray (inches): bottom W + CAL by L + 2*CAL; every wall D + IL. The long (side) walls carry a
    corner flap at each end, creased on the line of the short wall's crease, behind a 3/8 slot centred on
    the side crease; the flap reaches CLO along the short wall, then a tongue (from the slot up to CLH) reaches
    on to D + IL and weaves through a slit in the short wall CLO from the corner, from its crease up CLH,
    hooked D - CLO toward the middle."""
    s: dict[str, Any] = {
        "units": units,
        "flute": v.get("flute") or "y",
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {"CLO": v["lock_offset"], "CLH": v["lock_height"]},
        "root": {"name": "bottom", "w": "W + CAL", "h": "L + 2*CAL", "dims": "score"},
        "attach": [],
        "sequence": [],
    }
    sides, ends = ("left", "right"), ("front", "back")
    for w in sides:
        s["attach"].append({"to": "bottom", "edge": w, "name": f"wall_{w}", "depth": "D + IL"})
        s["sequence"].append(f"wall_{w}")
        for e in ends:
            flap, tongue = f"corner_{w}_{e}", f"lock_{w}_{e}"
            s["attach"] += [
                {
                    "to": f"wall_{w}",
                    "edge": _edge_towards(w, e),
                    "name": flap,
                    "kind": "dust_flap",
                    "length": "CLO",
                    "taper": 0,
                    "inset": 0,
                    "setback": 0,
                },
                {
                    "to": flap,
                    "edge": "free",
                    "name": tongue,
                    "kind": "lock_tab",
                    "tabs": [{"from": _CAN_BASE_END[(w, e)], "offset": 0, "length": "CLH - 3/16in"}],
                    "depth": "D + IL - CLO",
                    "shoulder": 0,
                    "mates": {"face": f"wall_{e}", "near": "hinge"},
                    "slot": {"from": "edge", "clearance": 0, "relief": "D - CLO"},
                },
            ]
            s["sequence"] += [flap, tongue]
    for e in ends:
        s["attach"].append({"to": "bottom", "edge": e, "name": f"wall_{e}", "depth": "D + IL"})
        s["sequence"].append(f"wall_{e}")
    return s


register(
    Preset(
        "can_style_tray",
        "Can-style tray with corner locks (R&L Can_Style_Tray)",
        "R&L's Can_Style_Tray: a four-wall tray whose long walls carry corner flaps with tongues that weave "
        "through L-slits in the short walls (corner locks); no glue. The standard's own formulas, as score sizes.",
        "tray",
        (
            PresetInput("L", "inside length (L >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth (D <= W)"),
            PresetInput("lock_offset", "CLO: corner lock offset along the short wall", "length", "D/2"),
            PresetInput("lock_height", "CLH: corner lock height", "length", "D/2"),
            FLUTE,
        ),
        _can,
        lambda v: [("bottom", "w", "W", "inside width"), ("bottom", "h", "L", "inside length")],
        rule=lambda v: (
            _l_ge_w(v) or (None if v["D"] <= v["W"] + 1e-9 else "Depth must be <= Width (the standard's check)")
        ),
        standard="Can_Style_Tray",
        notes=(
            "formulas copied from the Can_Style_Tray construction script; not yet verified by an ArtiosCAD rebuild",
            "the standard's own checks: L >= W, D <= W",
        ),
    )
)

# ------------------------------------------------------------------ COW


def _cow(v: dict[str, Any], units: str) -> dict[str, Any]:
    """COW (inches): main panel MPW = W + CAL by MPL = L + CAL; side panels SD = D + CAL + IL with major flaps
    MF = (W + CAL)/2 (rounded to 1/16) on them, meeting over the top; end panels ED = D + CAL, set in IL from
    each side crease, with square tuck flaps TF deep."""
    mf = v["major_flap"]
    s: dict[str, Any] = {
        "units": units,
        "flute": v.get("flute") or "x",
        "dims": {"L": v["L"], "W": v["W"], "D": v["D"]},
        "params": {"MF": mf, "TF": v["tuck"]},
        "root": {"name": "main", "w": "W + CAL", "h": "L + CAL", "dims": "score"},
        "attach": [],
        "sequence": [],
    }
    for w in ("left", "right"):
        s["attach"] += [
            {"to": "main", "edge": w, "name": f"side_{w}", "depth": "D + CAL + IL"},
            {"to": f"side_{w}", "edge": "free", "name": f"major_{w}", "depth": "MF"},
        ]
    for e in ("front", "back"):
        s["attach"] += [
            {"to": "main", "edge": e, "name": f"end_{e}", "span": {"centred": "W + CAL - 2*IL"}, "depth": "D + CAL"},
            {
                "to": f"end_{e}",
                "edge": "free",
                "name": f"tuck_{e}",
                "kind": "tuck_flap",
                "depth": "TF",
                "shoulder": 0,
                "radius": 0,
            },
        ]
    s["sequence"] = [
        "side_left",
        "side_right",
        "end_front",
        "end_back",
        "tuck_front",
        "tuck_back",
        "major_left",
        "major_right",
    ]
    return s


register(
    Preset(
        "cow",
        "Cover with major and tuck flaps (R&L COW)",
        "R&L's COW: a main panel with side panels whose major flaps meet over the top, and end panels whose "
        "square tuck flaps tuck in under them. The standard's own formulas, as score sizes.",
        "tray",
        (
            PresetInput("L", "inside length (L >= W)"),
            PresetInput("W", "inside width"),
            PresetInput("D", "inside depth (D <= L and D <= W)"),
            PresetInput("tuck", "TF: tuck flap depth (the standard's input; its default is 2)", "length", "2in"),
            PresetInput("major_flap", "MF: major flap depth ((W + CAL)/2 to 1/16 by default)", "length", COW_MF),
            PresetInput("flute", "the flat blank's flute axis", "choice", "x", ("x", "y")),
        ),
        _cow,
        lambda v: [("main", "w", "W", "inside width"), ("main", "h", "L", "inside length")],
        rule=lambda v: (
            _l_ge_w(v)
            or (
                None
                if v["D"] <= v["L"] + 1e-9 and v["D"] <= v["W"] + 1e-9
                else "Depth must be < Length and Width (the standard's check)"
            )
        ),
        standard="COW",
        notes=(
            "formulas copied from the COW construction script; not yet verified by an ArtiosCAD rebuild",
            "the standard's own checks: L >= W, D <= L and D <= W",
        ),
    )
)


def tray_presets() -> list[str]:
    return ["dc_tray_2_rollovers", "dc_tray_4_rollovers", "can_style_tray", "cow"]


__all__ = ["tray_presets"]
