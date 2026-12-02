"""Tests for phase 5 step 5: `glue_flap`, `wing_lock`, and shop-standard mailer/tray/carton presets
(docs/DESIGN-SYSTEM.md, "Panel builder" and "Builder as built")."""

from __future__ import annotations

import math

import pytest

from dieline_engine import designs, exports
from dieline_engine.boards import get_board
from dieline_engine.builder import BuilderParams, BuilderRefused, built, checks_for, read_back
from dieline_engine.builder.mailer_presets import brake_shoe_tuck_formulas, meatbox_formulas
from dieline_engine.geometry import Arc, LineType
from dieline_engine.topology import validate


def part(structure=None, board="32 B KR", **kw):
    if structure is not None:
        kw["structure"] = structure
    return BuilderParams(board=board, **kw)


def creases(d):
    return [s for s in d.segments if s.type == LineType.CREASE]


def arcs(d):
    return [s for s in d.segments if isinstance(s, Arc)]


def _glued_tube(seam: str = "inside", width: str = "1.25in", **extra):
    gf = {"to": "P4", "edge": "free", "name": "glue", "kind": "glue_flap", "width": width, "mate": "P1", "seam": seam}
    gf.update(extra)
    return {
        "units": "in",
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": 8},
        "root": {"name": "P1", "w": "W", "h": "D", "dims": "inside"},
        "chains": [
            {
                "to": "P1",
                "edge": "right",
                "panels": [
                    {"name": "P2", "depth": "L"},
                    {"name": "P3", "depth": "W"},
                    {"name": "P4", "depth": "L"},
                ],
            }
        ],
        "attach": [gf],
        "sequence": ["P2", "P3", "P4", "glue"],
    }


def _slit_wing_box(board="32 B KR", **wing_extra):
    w_r = {
        "to": "front_tuck",
        "edge": "left",
        "name": "wing_r",
        "kind": "wing_lock",
        "small_radius": "0.5in",
        "mates": {"face": "wall_right", "mode": "slit"},
    }
    w_l = {
        "to": "front_tuck",
        "edge": "right",
        "name": "wing_l",
        "kind": "wing_lock",
        "small_radius": "0.5in",
        "mates": {"face": "wall_left", "mode": "slit"},
    }
    w_r.update(wing_extra)
    w_l.update(wing_extra)
    return {
        "units": "in",
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [
            {"to": "base", "edge": "left", "name": "wall_left", "depth": "D"},
            {"to": "base", "edge": "right", "name": "wall_right", "depth": "D"},
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D"},
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W"},
            {"to": "lid", "edge": "free", "name": "front_tuck", "depth": "D"},
            w_r,
            w_l,
        ],
        "sequence": ["wall_left", "wall_right", "wall_back", "lid", "front_tuck", "wing_l", "wing_r"],
    }


# ------------------------------------------------------------------ glue_flap kind


def test_glue_flap_inside_and_outside_seams_constraint_and_keepout():
    b = get_board("32 B KR")
    d_in, p_in = built(part(_glued_tube("inside")))
    d_out, p_out = built(part(_glued_tube("outside")))
    assert validate(d_in).ok and validate(d_out).ok
    # Inside seam doesn't grow P4 past L+2*IL; outside seam wraps P1 (+CAL).
    assert math.isclose(p_in.st.nodes["P4"].depth, 10 + 2 * b.il)
    assert math.isclose(p_out.st.nodes["P4"].depth, 10 + 2 * b.il + b.cal)
    assert p_in.seams[0]["status"] == "pass" and p_out.seams[0]["status"] == "pass"
    assert any(c.kind == "glue" and c.a == "glue" and c.b == "P1" for c in p_in.constraints)
    assert any(ko.kind == "glue_landing" and ko.side == "inside" for ko in d_in.faces.faces["P1"].keepouts)
    assert any(ko.kind == "glue_landing" and ko.side == "outside" for ko in d_out.faces.faces["P1"].keepouts)
    assert "seams: glue -> P1 (inside, pass)" in read_back(part(_glued_tube("inside")))


def test_glue_flap_keepout_triggers_feature_glue_zone_warning():
    from dieline_engine.designstore import with_features

    bp = part(_glued_tube("inside"))
    # Vent placed 1/2 in from P1's left edge lands inside the 1 1/4 in glue landing zone.
    vent = {
        "kind": "vent",
        "diameter": "1/2",
        "placement": {
            "on": "P1",
            "x": {"from": "left_edge", "to": "centre", "distance": "1/2"},
            "y": "centred",
        },
    }
    bp2, _ = with_features(bp, [vent], None)
    out = designs.create_box(bp2)
    assert any("glue" in c["message"].lower() and c["status"] == "warn" for c in out["checks"])


def test_glue_flap_warns_when_missing_mate_or_narrow():
    # Mate is P3 (opposite panel), so glue flap misses P3 when folded.
    s = _glued_tube("inside", width="0.5in", mate="P3")
    c = {x.id: x for x in checks_for(part(s))}
    assert c["builder_glue_glue"].status == "warn"
    assert c["builder_glue_glue_width"].status == "warn"


def test_glue_flap_taper_modes_and_perf_hinge_blocks_export(tmp_path):
    for taper in ("none", "1/4in", {"left": "1/8in", "right": "3/8in"}, {"angle": 12}, {"angles": [5, 15]}):
        d, _ = built(part(_glued_tube("inside", taper=taper)))
        assert validate(d).ok
    bp_perf = part(_glued_tube("inside", hinge_rule="perf"))
    d_perf, _ = built(bp_perf)
    assert validate(d_perf).ok
    assert any(s.type == LineType.PERFORATION for s in d_perf.segments)
    out = designs.create_box(bp_perf)
    assert not out["targets"]["cf2"]["ready"] and not out["targets"]["dxf"]["ready"]


@pytest.mark.parametrize(
    "change, match",
    [
        (lambda s: s["attach"][0].pop("width"), r"width is required"),
        (lambda s: s["attach"][0].update(depth="1in"), r"not both"),
        (lambda s: s["attach"][0].pop("mate"), r"mate is required"),
        (lambda s: s["attach"][0].update(mate="ghost"), r"isn't a panel here"),
        (lambda s: s["attach"][0].update(mate="glue"), r"can't be itself"),
        (lambda s: s["attach"][0].update(mate="P4"), r"own parent"),
        (lambda s: s["attach"][0].update(seam="middle"), r"inside.*outside"),
        (lambda s: s["attach"][0].update(taper="5in"), r"comes to a point"),
    ],
)
def test_glue_flap_refusals(change, match):
    s = _glued_tube("inside")
    change(s)
    with pytest.raises(BuilderRefused, match=match):
        built(part(s))


# ------------------------------------------------------------------ wing_lock kind


def test_wing_lock_slit_mode_engine_places_slot_and_exports(tmp_path):
    s = _slit_wing_box()
    bp = part(s)
    d, p = built(bp)
    assert validate(d).ok
    holes = [op for op in d.ops.values() if op.kind == "hole"]
    assert {h.id for h in holes} == {"wing_slot_wing_r", "wing_slot_wing_l"}
    assert all(lk["status"] == "pass" and lk["mode"] == "slit" for lk in p.wing_locks)
    # 32 B KR: CAL = 1/8, clearance = 1/32 each side -> 3/16 wide, square ends (3/32 < 1/8 min bend).
    for lk in p.wing_locks:
        assert math.isclose(lk["slot_in"]["width_in"], 3 / 16)
        assert lk["slot_in"]["corner_radius_in"] == 0.0
    assert any(c.kind == "lock" and c.a == "wing_r" and c.b == "wall_right" for c in p.constraints)
    assert "locks: wing_r slit on wall_right (pass)" in read_back(bp)
    out = exports.export_design([exports.ExportPart("p1", "mailer", bp)], tmp_path, "slit_mailer", ["cf2", "dxf"])
    assert {f["format"] for f in out["files"]} == {"cf2", "dxf"}


def test_wing_lock_slit_transverse_crossing_cuts_angled_band_slot():
    """Exercise wing_lock's slit transverse branch (abs(ndot) < 0.7) with a real 3D plane intersection."""
    from dieline_engine.builder.fold import v_dot

    b = get_board("32 B KR")
    s = {
        "units": "in",
        "flute": "y",
        "dims": {"L": 10, "W": 6, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [
            {"to": "base", "edge": "left", "name": "wall_left", "depth": "D"},
            {"to": "base", "edge": "right", "name": "wall_right", "depth": "D"},
            {"to": "base", "edge": "back", "name": "wall_back", "depth": "D"},
            {"to": "wall_back", "edge": "free", "name": "lid", "depth": "W"},
            {"to": "lid", "edge": "free", "name": "front_tuck", "span": {"centred": "L - 2in"}, "depth": "D"},
            {
                "to": "front_tuck",
                "edge": "left",
                "name": "wing_r",
                "kind": "wing_lock",
                "angle": 30,
                "small_radius": "0.5in",
                "mates": {"face": "wall_right", "mode": "slit"},
            },
        ],
        "sequence": ["wall_left", "wall_right", "wall_back", "lid", "front_tuck", "wing_r"],
    }
    d, p = built(part(s, board="32 B KR"))
    assert validate(d).ok
    ndot = v_dot(p.model.frames["wing_r"].n, p.model.frames["wall_right"].n)
    assert abs(ndot) < 0.7
    assert len(p.wing_locks) == 1 and p.wing_locks[0]["status"] == "pass"
    expected_w = b.cal / math.sqrt(1.0 - ndot * ndot) + 2 / 32
    assert math.isclose(p.wing_locks[0]["slot_in"]["width_in"], expected_w, abs_tol=1e-5)
    assert any(op.id == "wing_slot_wing_r" and op.kind == "hole" for op in d.ops.values())


def test_wing_lock_slit_uses_rounded_ends_on_thick_board_when_wide_enough():
    # On 48 BC KR (CAL = 5/16), slot_w = 5/16 + 1/16 = 3/8 -> r = 3/16 >= min_bend (3/16), so rounded ends!
    bp = part(_slit_wing_box(), board="48 BC KR")
    d, p = built(bp)
    assert validate(d).ok
    for lk in p.wing_locks:
        assert lk["status"] == "pass"
        assert math.isclose(lk["slot_in"]["width_in"], 3 / 8)
        assert math.isclose(lk["slot_in"]["corner_radius_in"], 3 / 16)


def test_wing_lock_refuses_missing_sequence_and_agent_coordinates():
    s = _slit_wing_box()
    del s["sequence"]
    with pytest.raises(BuilderRefused, match="sequence is required for a part with wing_lock"):
        built(part(s))

    s2 = _slit_wing_box()
    s2["attach"][-1]["mates"]["x"] = 2.0
    with pytest.raises(BuilderRefused, match="has no field.*x.*never from coordinates"):
        built(part(s2))

    s3 = _slit_wing_box(small_radius="2.9in")
    with pytest.raises(BuilderRefused, match="exceeds the wing radius"):
        built(part(s3))


def test_wing_lock_reproduces_meatbox_sample_dxf_wing_geometry():
    """Compare wing_lock's geometry against a real 32 B KR MEATBOX_WL_DF_1SL sample-table DXF
    (L=5.5, W=5.75, D=2.5, WR=0.5, CAL=0.125, IL=0.0625):
    - wing hinge length = D - (CAL + IL) = 2.3125 in
    - cam arc radius = D = 2.5 in, sweeping ~74.036 deg to projection sqrt(2.5^2 - 0.6875^2) = 2.4036 in
    - Wing Lock Small Radius arc = 0.5 in, 90 deg quarter circle
    - seats in the rollover cavity (pass).
    """
    b = get_board("32 B KR")
    s = {
        "units": "in",
        "flute": "y",
        "dims": {"L": 5.5, "W": 5.75, "D": 2.5},
        "root": {"name": "bottom", "w": "L + 7*CAL + IL", "h": "W + CAL", "dims": "score"},
        "attach": [
            {"to": "bottom", "edge": "left", "name": "wall_left", "depth": "D + IL"},
            {"to": "wall_left", "edge": "free", "name": "bridge_left", "depth": "2*CAL + IL"},
            {"to": "bridge_left", "edge": "free", "name": "inner_left", "depth": "D"},
            {"to": "bottom", "edge": "right", "name": "wall_right", "depth": "D + IL"},
            {"to": "wall_right", "edge": "free", "name": "bridge_right", "depth": "2*CAL + IL"},
            {"to": "bridge_right", "edge": "free", "name": "inner_right", "depth": "D"},
            {"to": "bottom", "edge": "back", "name": "wall_back", "depth": "D + CAL"},
            {
                "to": "wall_back",
                "edge": "free",
                "name": "lid",
                "span": {"centred": "L + 6*CAL"},
                "depth": "W + CAL + IL",
            },
            {"to": "lid", "edge": "free", "name": "lid_front", "depth": "D"},
            {
                "to": "lid_front",
                "edge": "left",
                "name": "wing_right",
                "kind": "wing_lock",
                "small_radius": "0.5in",
                "setback": "CAL + IL",
                "mates": {"face": "wall_right", "inner_face": "inner_right", "mode": "cavity"},
            },
            {
                "to": "lid_front",
                "edge": "right",
                "name": "wing_left",
                "kind": "wing_lock",
                "small_radius": "0.5in",
                "setback": "CAL + IL",
                "mates": {"face": "wall_left", "inner_face": "inner_left", "mode": "cavity"},
            },
        ],
        "sequence": [
            "wall_left",
            "bridge_left",
            "inner_left",
            "wall_right",
            "bridge_right",
            "inner_right",
            "wall_back",
            "lid",
            "lid_front",
            "wing_left",
            "wing_right",
        ],
    }
    d, p = built(part(s, board="32 B KR"))
    assert validate(d).ok
    # Exact wing crease length from sample DXF: 2.3125 in = D - (CAL + IL).
    for wname in ("wing_left", "wing_right"):
        hsegs = p.flat.creases[wname]
        assert len(hsegs) == 1 and math.isclose(hsegs[0].length(), 2.5 - (b.cal + b.il), abs_tol=1e-6)
        assert math.isclose(p.st.nodes[wname].extra["_reach"], math.sqrt(2.5**2 - 0.6875**2), abs_tol=1e-5)
    # Exact arc radii: two R=2.5 cam arcs and two R=0.5 small-radius arcs.
    radii = sorted(round(a.radius, 4) for a in arcs(d))
    assert radii == [0.5, 0.5, 2.5, 2.5]
    cam_sweeps = sorted(round(math.degrees(abs(a.sweep)), 2) for a in arcs(d) if math.isclose(a.radius, 2.5))
    assert all(math.isclose(sw, math.degrees(math.acos(0.6875 / 2.5)), abs_tol=0.02) for sw in cam_sweeps)
    small_sweeps = [math.degrees(abs(a.sweep)) for a in arcs(d) if math.isclose(a.radius, 0.5)]
    assert all(math.isclose(sw, 90.0, abs_tol=1e-4) for sw in small_sweeps)
    assert all(lk["status"] == "pass" for lk in p.wing_locks)


# ------------------------------------------------------------------ 1. 4CNR-GL preset


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("slots", ["side", "end"])
def test_4cnr_gl_matches_standard_formulas_and_checks(board, slots):
    b = get_board(board)
    L, W, D = 20.0, 10.0, 2.5
    bp = part(preset={"id": "4cnr_gl", "params": {"L": L, "W": W, "D": D, "slots": slots}}, board=board)
    d, p = built(bp)
    assert validate(d).ok
    p1x = (L + b.cal) if slots == "side" else (W + b.cal)
    p1y = (W + 2 * b.cal) if slots == "side" else (L + 2 * b.cal)
    wall = D + b.il
    w, h = d.size()
    assert math.isclose(w, p1x + 2 * wall, abs_tol=1e-6)
    assert math.isclose(h, p1y + 2 * wall, abs_tol=1e-6)
    assert math.isclose(p.st.nodes["base"].w, p1x, abs_tol=1e-6)
    assert math.isclose(p.st.nodes["base"].h, p1y, abs_tol=1e-6)
    # 1/4 in slots at all four corners.
    slot_corners = [c for c in p.flat.corners if c.type == "slot"]
    assert len(slot_corners) == 4 and all(math.isclose(c.width, 0.25) for c in slot_corners)
    # All four corner glue seams land cleanly on front/back walls.
    assert len(p.seams) == 4 and all(s["status"] == "pass" for s in p.seams)
    assert p.assembly.status == "fits"
    # Diagonal folds drawn on all four glue flaps.
    diags = [op for op in d.ops.values() if op.id.startswith("glue_diag_")]
    assert len(diags) == 4
    c = {x.id: x for x in checks_for(bp)}
    assert c["length_width"].status == "pass"
    assert c["calibration"].status == "warn" and "4CNR-GL" in c["calibration"].message


def test_4cnr_gl_length_check_and_differences_vs_generic_tray():
    bad = part(preset={"id": "4cnr_gl", "params": {"L": 8, "W": 12, "D": 3}})
    assert {x.id: x for x in checks_for(bad)}["length_width"].status == "fail"
    # Compare 4CNR-GL vs generic inside tray on 32 C KR (CAL=3/16, IL=1/8):
    b = get_board("32 C KR")
    _, shop = built(part(preset={"id": "4cnr_gl", "params": {"L": 12, "W": 8, "D": 3}}, board="32 C KR"))
    gen_tray = {
        "units": "in",
        "flute": "y",
        "dims": {"L": 12, "W": 8, "D": 3},
        "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
        "attach": [
            {"to": "base", "edge": e, "name": f"wall_{e}", "depth": "D"} for e in ("front", "back", "left", "right")
        ],
    }
    _, gen = built(part(gen_tray, board="32 C KR"))
    # Generic tray: base is (L + 2*IL) x (W + 2*IL); 4CNR-GL: (L + CAL) x (W + 2*CAL).
    assert math.isclose(shop.st.nodes["base"].w - gen.st.nodes["base"].w, b.cal - 2 * b.il)
    assert math.isclose(shop.st.nodes["base"].h - gen.st.nodes["base"].h, 2 * b.cal - 2 * b.il)
    # cut_crease diagonal blocks CF2/DXF until verified.
    bp_cc = part(preset={"id": "4cnr_gl", "params": {"L": 12, "W": 8, "D": 3, "diagonal_rule": "cut_crease"}})
    out = designs.create_box(bp_cc)
    assert not out["targets"]["cf2"]["ready"]


# ------------------------------------------------------------------ 2. File_Box_1 preset


@pytest.mark.parametrize(
    "board, D, expect_g", [("32 B KR", 10.0, 1.25), ("32 B KR", 12.0, 1.5), ("32 C KR", 10.0, 1.5)]
)
def test_file_box_1_matches_standard_formulas(board, D, expect_g):
    b = get_board(board)
    L, W = 15.0, 12.0
    bp = part(preset={"id": "file_box_1", "params": {"L": L, "W": W, "D": D}}, board=board)
    d, p = built(bp)
    assert validate(d).ok
    cal, il = b.cal, b.il
    assert math.isclose(p.st.nodes["P1"].w, W + 4 * cal + il)
    assert math.isclose(p.st.nodes["P2"].depth, L + 5 * cal)
    assert math.isclose(p.st.nodes["P3"].depth, W + 5 * cal)
    assert math.isclose(p.st.nodes["P4"].depth, L + 5 * cal)
    assert math.isclose(p.st.nodes["glue_lug"].depth, expect_g)
    w, h = d.size()
    assert math.isclose(w, (W + 4 * cal + il) + (L + 5 * cal) + (W + 5 * cal) + (L + 5 * cal) + expect_g, abs_tol=1e-6)
    assert math.isclose(h, (W + 4 * cal + il) + (D + cal + il) + (2 * cal) + (D + il), abs_tol=1e-6)
    assert p.seams[0]["status"] == "pass" and p.seams[0]["mate"] == "P1"
    c = {x.id: x for x in checks_for(bp)}
    assert c["length_width"].status == "pass"
    assert c["calibration"].status == "warn" and "File_Box_1" in c["calibration"].message


def test_file_box_1_depth_and_width_checks():
    # D barely over W draws without flat overlap and fails the standard's D <= W check.
    bad_d = part(preset={"id": "file_box_1", "params": {"L": 15, "W": 10, "D": 10.25}})
    c = {x.id: x for x in checks_for(bad_d)}
    assert c["length_width"].status == "fail" and "Depth must be <= Width" in c["length_width"].message
    # D far over W causes bottom_flap_right to overlap floor in the flat blank (refused).
    with pytest.raises(BuilderRefused, match="overlap in the flat blank"):
        built(part(preset={"id": "file_box_1", "params": {"L": 15, "W": 10, "D": 12}}))
    # L < W fails L >= W.
    bad_l = part(preset={"id": "file_box_1", "params": {"L": 10, "W": 12, "D": 8}})
    c_l = {x.id: x for x in checks_for(bad_l)}
    assert c_l["length_width"].status == "fail" and "Length must be >= Width" in c_l["length_width"].message


# ------------------------------------------------------------------ 3. QUADLOCK preset


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("division", ["length", "width"])
def test_quadlock_matches_standard_formulas_and_slots(board, division):
    b = get_board(board)
    cal, il = b.cal, b.il
    L, W, D, G = 12.0, 8.0, 6.0, 1.5
    bp = part(
        preset={"id": "quadlock", "params": {"L": L, "W": W, "D": D, "division": division, "glue_lug": G}},
        board=board,
    )
    d, p = built(bp)
    assert validate(d).ok
    odd, even = (L, W) if division == "length" else (W, L)
    p1 = (odd + cal) / 2 + G
    p2 = even + cal
    p3 = odd + cal
    p4 = even + cal
    p5 = (odd + cal) / 2
    p6 = even + cal
    dp = D + 5 * cal - 4 * il - 0.0625
    tf = W / 2 + cal - 0.125
    w, h = d.size()
    assert math.isclose(w, p1 + p2 + p3 + p4 + p5 + p6 + G, abs_tol=1e-6)
    assert math.isclose(h, dp + 2 * tf, abs_tol=1e-6)
    # Wrap-spine 3/8 in slots between flaps on P1..P5.
    slots = [c for c in p.flat.corners if c.type == "slot"]
    assert len(slots) == 8 and all(math.isclose(c.width, 3 / 8) for c in slots)
    # Divider glue lug lands on P3 inside, and folding sequence clears P1 without spurious interference.
    assert p.seams[0]["status"] == "pass" and p.seams[0]["mate"] == "P3"
    assert p.assembly.status != "interferes", p.assembly
    c = {x.id: x for x in checks_for(bp)}
    assert c["calibration"].status == "warn" and "QUADLOCK" in c["calibration"].message


# ------------------------------------------------------------------ 4. TUCK_123 preset


@pytest.mark.parametrize("board, D, expect_g", [("32 B KR", 8.0, 1.25), ("32 B KR", 12.0, 1.5), ("32 C KR", 8.0, 1.5)])
def test_tuck_123_matches_standard_formulas(board, D, expect_g):
    b = get_board(board)
    cal, il = b.cal, b.il
    L, W, BLP, TUCK = 12.0, 8.0, 1.25, 2.5
    bp = part(preset={"id": "tuck_123", "params": {"L": L, "W": W, "D": D}}, board=board)
    d, p = built(bp)
    assert validate(d).ok
    assert math.isclose(p.st.nodes["P1"].w, W + il)
    assert math.isclose(p.st.nodes["P2"].depth, L + cal)
    assert math.isclose(p.st.nodes["P3"].depth, W + cal)
    assert math.isclose(p.st.nodes["P4"].depth, L + cal)
    assert math.isclose(p.st.nodes["P1"].h, D + cal)
    assert math.isclose(p.st.nodes["lid"].depth, W + il)
    assert math.isclose(p.st.nodes["glue_lug"].depth, expect_g)
    w, h = d.size()
    assert math.isclose(w, (W + il) + (L + cal) + (W + cal) + (L + cal) + expect_g, abs_tol=1e-6)
    assert math.isclose(h, (W / 2 + il + BLP) + (D + cal) + (W + il) + TUCK, abs_tol=1e-6)
    assert p.seams[0]["status"] == "pass" and p.seams[0]["mate"] == "P1"
    c = {x.id: x for x in checks_for(bp)}
    assert c["calibration"].status == "warn" and "TUCK_123" in c["calibration"].message


# ------------------------------------------------------------------ 5. Brake_Shoe_Wing_Locks preset


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("L, W, D", [(10.0, 6.0, 3.0), (14.0, 8.0, 2.5)])
def test_brake_shoe_wing_locks_matches_standard_formulas_and_wings(board, L, W, D):
    b = get_board(board)
    cal, il = b.cal, b.il
    bp = part(preset={"id": "brake_shoe_wing_locks", "params": {"L": L, "W": W, "D": D}}, board=board)
    d, p = built(bp)
    assert validate(d).ok
    w, h = d.size()
    assert math.isclose(w, (L + 5 * cal + il) + 2 * (W + il), abs_tol=1e-6)
    assert math.isclose(h, D + (W + cal) + (D + cal) + (W + cal + il) + D, abs_tol=1e-6)
    bf = min(W + 3 * cal, (L + 5 * cal) / 2 - 1 / 32)
    bf1 = min(W + cal + il, bf)
    assert math.isclose(p.st.nodes["btm_flap_left"].depth, bf1, abs_tol=1e-6)
    assert math.isclose(p.st.nodes["lid_front"].depth, D, abs_tol=1e-6)
    # Both wing locks seat in their rollover cavities and have exact R=D and WR=0.5 arcs.
    assert len(p.wing_locks) == 2 and all(lk["status"] == "pass" for lk in p.wing_locks)
    radii = sorted(round(a.radius, 4) for a in arcs(d))
    assert radii == [0.5, 0.5, D, D]
    c = {x.id: x for x in checks_for(bp)}
    assert c["calibration"].status == "warn" and "Brake_Shoe_Wing_Locks" in c["calibration"].message


# ------------------------------------------------------------------ 6 & 7. MEATBOX_WL_DF_1SL & Brake_Shoe_Tuck_Top


def test_meatbox_and_brake_shoe_tuck_formulas_and_catalog_live():
    # MEATBOX_WL_DF_1SL exact match to real 32 B KR sample-table DXF (L=5.5, W=5.75, D=2.5, SL=1.75, WR=0.5).
    mb = meatbox_formulas(5.5, 5.75, 2.5, get_board("32 B KR"), sl=1.75, wr=0.5)
    assert math.isclose(mb["blank_w"], 19.4375, abs_tol=1e-6)
    assert math.isclose(mb["blank_h"], 17.5625, abs_tol=1e-6)
    assert math.isclose(mb["bottom_w"], 5.875) and math.isclose(mb["bottom_l"], 6.4375)
    assert math.isclose(mb["lid_front_w"], 6.25) and math.isclose(mb["wing_hinge_len"], 2.3125)

    # Brake_Shoe_Tuck_Top exact formulas on 32 B KR (L=10, W=6, D=3).
    bst = brake_shoe_tuck_formulas(10.0, 6.0, 3.0, get_board("32 B KR"), sl=1.5, tf=1.25)
    assert math.isclose(bst["body_w"], 10.5625)
    assert math.isclose(bst["blank_w"], 22.6875)
    assert math.isclose(bst["blank_h"], 19.5625)

    cat = {p["id"]: p for p in designs.catalog()["builder"]["presets"]}
    assert not cat["meatbox_wl_df_1sl"].get("waiting_for")
    assert not cat["brake_shoe_tuck_top"].get("waiting_for")


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("L, W, D, SL", [(10.0, 6.0, 3.0, 2.0), (14.0, 8.0, 2.5, 2.0)])
def test_meatbox_wl_df_1sl_matches_standard_formulas_and_locks(board, L, W, D, SL):
    b = get_board(board)
    f = meatbox_formulas(L, W, D, b, sl=SL, wr=0.5)
    bp = part(
        preset={"id": "meatbox_wl_df_1sl", "params": {"L": L, "W": W, "D": D, "slot_length": SL, "wing_radius": 0.5}},
        board=board,
    )
    d, p = built(bp)
    assert validate(d).ok
    w, h = d.size()
    # Blank width (across rollovers) and height (front -> bottom -> back -> lid -> lid_front) match script to 1e-6.
    assert math.isclose(w, f["blank_h"], abs_tol=1e-6)
    assert math.isclose(h, f["blank_w"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["bottom"].w, f["bottom_l"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["bottom"].h, f["bottom_w"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["wall_back"].depth, f["back_wall"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["lid"].depth, f["lid"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["lid_front"].depth, f["lid_front"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["roll_left_bridge"].depth, f["roll_bridge"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["roll_left"].depth, f["roll_inner"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["dust_front_left"].depth, f["dust_flap"], abs_tol=1e-6)
    # Single-slot rollover lock tabs + two cavity wing locks.
    assert {lk.tab for lk in p.locks} == {"lock_left", "lock_right"}
    for lk in p.locks:
        assert lk.mate == "bottom" and lk.opening == "slot" and math.isclose(lk.length, SL, abs_tol=1e-6)
    assert len(p.wing_locks) == 2 and all(lk["status"] == "pass" for lk in p.wing_locks)
    assert p.assembly.status != "interferes"
    c = {x.id: x for x in checks_for(bp)}
    assert c["length_width"].status == "pass"
    assert c["builder_lock_tab"].status == "pass"
    # Heavy board (CAL >= 3/16 or double wall) with rollover creases along the flute warns on outer-liner cracking.
    assert c["builder_rollover"].status == ("pass" if board == "32 B KR" else "warn")
    assert c["calibration"].status == "warn" and "MEATBOX_WL_DF_1SL" in c["calibration"].message


def test_meatbox_wl_df_1sl_reproduces_sample_table_dxf_blank_and_checks():
    """Verify MEATBOX_WL_DF_1SL matches the real 32 B KR sample-table DXF blank (17.5625 x 19.4375 in)."""
    bp = part(
        preset={
            "id": "meatbox_wl_df_1sl",
            "params": {"L": 5.5, "W": 5.75, "D": 2.5, "slot_length": 1.75, "wing_radius": 0.5},
        },
        board="32 B KR",
    )
    d, p = built(bp)
    assert validate(d).ok
    w, h = d.size()
    assert math.isclose(w, 17.5625, abs_tol=1e-6)
    assert math.isclose(h, 19.4375, abs_tol=1e-6)
    # Standard's own L >= W check fails when L=5.5 < W=5.75, and D < L & W check fails when D >= W.
    assert {x.id: x for x in checks_for(bp)}["length_width"].status == "fail"
    bad_d = part(preset={"id": "meatbox_wl_df_1sl", "params": {"L": 10, "W": 6, "D": 6}})
    assert {x.id: x for x in checks_for(bad_d)}["length_width"].status == "fail"


@pytest.mark.parametrize("board", ["32 B KR", "32 C KR", "48 BC KR"])
@pytest.mark.parametrize("L, W, D", [(10.0, 6.0, 3.0), (14.0, 8.0, 2.5)])
def test_brake_shoe_tuck_top_matches_standard_formulas_and_tuck(board, L, W, D):
    b = get_board(board)
    f = brake_shoe_tuck_formulas(L, W, D, b, sl=1.5, tf=1.25)
    bp = part(
        preset={"id": "brake_shoe_tuck_top", "params": {"L": L, "W": W, "D": D, "slot_length": 1.5, "tuck_flap": 1.25}},
        board=board,
    )
    d, p = built(bp)
    assert validate(d).ok
    w, h = d.size()
    assert math.isclose(w, f["blank_w"], abs_tol=1e-6)
    assert math.isclose(h, f["blank_h"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["bottom"].w, f["bottom_w"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["bottom"].h, f["bottom_h"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["wall_back"].depth, f["wall_back"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["lid"].depth, f["lid"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["tuck"].depth, f["tuck_flap"], abs_tol=1e-6)
    assert math.isclose(p.st.nodes["btm_flap_left"].depth, f["btm_flap"], abs_tol=1e-6)
    # Tuck flap catches against wall_front with 3/8 in tip radii and no assembly interference.
    assert any(lk.tab == "tuck" and lk.mate == "wall_front" for lk in p.locks)
    assert p.assembly.status == "final"
    radii = sorted(round(a.radius, 4) for a in arcs(d))
    assert radii == [0.375, 0.375]
    c = {x.id: x for x in checks_for(bp)}
    assert c["length_width"].status == "pass"
    assert c["builder_tuck_flap"].status == "pass"
    assert c["calibration"].status == "warn" and "Brake_Shoe_Tuck_Top" in c["calibration"].message


# ------------------------------------------------------------------ export round-trip


@pytest.mark.parametrize(
    "pid, pparams",
    [
        ("4cnr_gl", {"L": 20, "W": 10, "D": 2.5}),
        ("file_box_1", {"L": 15, "W": 12, "D": 10}),
        ("quadlock", {"L": 12, "W": 8, "D": 6}),
        ("tuck_123", {"L": 12, "W": 8, "D": 8}),
        ("brake_shoe_wing_locks", {"L": 10, "W": 6, "D": 3}),
        ("meatbox_wl_df_1sl", {"L": 10, "W": 6, "D": 3}),
        ("brake_shoe_tuck_top", {"L": 10, "W": 6, "D": 3}),
    ],
)
def test_presets_export_cf2_and_dxf_and_reopen(tmp_path, pid, pparams):
    import json
    from pathlib import Path

    bp = part(preset={"id": pid, "params": pparams})
    out = exports.export_design([exports.ExportPart("p1", pid, bp)], tmp_path, pid, ["cf2", "dxf"])
    assert {f["format"] for f in out["files"]} == {"cf2", "dxf"}
    record = json.loads(Path(out["job_path"]).read_text())
    reopened = exports.open_job(record)
    assert reopened["mode"] == "regenerate" and reopened["changes"] == []


# ------------------------------------------------------------------ agent guidance & dispatch


def test_agent_prompt_and_build_part_mailer_dispatch(tmp_path):
    from dieline_engine import agent as agent_mod
    from dieline_engine.agent import SYSTEM_PROMPT
    from dieline_engine.settings import SettingsStore

    for phrase in (
        "meat box",
        "brake shoe mailer",
        "brake shoe tuck top",
        "file box",
        "tuck carton",
        "4-corner tray",
        "quadlock",
        "glue_flap",
        "wing_lock",
        "glue seam",
    ):
        assert phrase in SYSTEM_PROMPT.lower(), f"missing prompt guidance for {phrase!r}"

    ag = agent_mod.Agent(SettingsStore(tmp_path / "settings.json"), lambda e: None)
    s = agent_mod.Session("s1", turns=1)
    t = agent_mod.Turn("s1", 1, [], None)
    s.active = t
    ag.sessions["s1"] = s

    out = ag._dispatch(
        t,
        "build_part",
        {"preset": "4cnr_gl", "preset_params": {"L": 20, "W": 10, "D": 2.5}, "label": "tray"},
        "c1",
    )
    assert "seams:" in out["read_back"] and out["_image"][:4] == b"\x89PNG"

    out2 = ag._dispatch(
        t,
        "build_part",
        {"preset": "brake_shoe_wing_locks", "preset_params": {"L": 10, "W": 6, "D": 3}, "label": "mailer"},
        "c2",
    )
    assert "locks: wing_right in side_right/roll_inner_right cavity (pass)" in out2["read_back"]

    out3 = ag._dispatch(
        t,
        "build_part",
        {"preset": "meatbox_wl_df_1sl", "preset_params": {"L": 10, "W": 6, "D": 3}, "label": "meatbox"},
        "c3",
    )
    assert (
        "lock_left into" in out3["read_back"]
        and "wing_right in wall_right/roll_right cavity (pass)" in out3["read_back"]
    )
    assert out3["_image"][:4] == b"\x89PNG"

    out4 = ag._dispatch(
        t,
        "build_part",
        {"preset": "brake_shoe_tuck_top", "preset_params": {"L": 10, "W": 6, "D": 3}, "label": "tuck_mailer"},
        "c4",
    )
    assert "tuck tucks in against wall_front" in out4["read_back"] and out4["_image"][:4] == b"\x89PNG"


# ------------------------------------------------------------------ 3D fold preview integration


@pytest.mark.parametrize(
    "pid, pparams, expect_upright, expect_inside, expect_open",
    [
        ("4cnr_gl", {"L": 20, "W": 10, "D": 2.5}, False, {"length": 20.0, "width": 10.125, "depth": 2.5}, ["up"]),
        ("file_box_1", {"L": 15, "W": 12, "D": 10}, True, {"length": 15.0, "width": 12.0, "depth": 10.0625}, []),
        (
            "quadlock",
            {"L": 12, "W": 8, "D": 6, "division": "length"},
            True,
            {"length": 12.0, "width": 8.0, "depth": 6.1875},
            [],
        ),
        (
            "quadlock",
            {"L": 12, "W": 8, "D": 6, "division": "width"},
            True,
            {"length": 12.0, "width": 8.0, "depth": 6.1875},
            [],
        ),
        ("tuck_123", {"L": 12, "W": 8, "D": 8}, True, {"length": 12.0, "width": 7.9375, "depth": 8.0}, []),
        (
            "brake_shoe_wing_locks",
            {"L": 10, "W": 6, "D": 3},
            False,
            {"length": 9.9375, "width": 6.0, "depth": 2.875},
            [],
        ),
        (
            "meatbox_wl_df_1sl",
            {"L": 10, "W": 6, "D": 3},
            False,
            {"length": 10.1875, "width": 6.0, "depth": 2.9375},
            [],
        ),
        (
            "brake_shoe_tuck_top",
            {"L": 10, "W": 6, "D": 3},
            False,
            {"length": 9.9375, "width": 5.9375, "depth": 2.875},
            [],
        ),
    ],
)
def test_presets_fold_cleanly_in_3d_fold_preview(pid, pparams, expect_upright, expect_inside, expect_open):
    from dieline_engine import render

    bp = part(preset={"id": pid, "params": pparams})
    d, _ = built(bp)
    assert getattr(d.faces, "upright_root", False) is expect_upright
    scene = designs.fold_scene(bp, d)
    assert scene["kind"] == "folding" and len(scene["steps"]) > 0
    inside = scene["measured"]["inside_in"]
    for axis, exp in expect_inside.items():
        assert math.isclose(inside[axis], exp, abs_tol=1e-4), (pid, axis, inside, expect_inside)
    assert scene["measured"]["open"] == expect_open, (pid, scene["measured"]["open"])
    if pid == "4cnr_gl":
        lifts = {h["child"]: h.get("shown_lift", 0.0) for h in scene["hinges"] if h["child"].startswith("glue_")}
        assert len(lifts) == 4 and all(math.isclose(v, 0.125, abs_tol=1e-4) for v in lifts.values())
    png, _ = render.render_folded_png(scene, 1.0, pid)
    assert png[:4] == b"\x89PNG"


def test_custom_glued_sleeve_is_upright_in_3d_fold_preview():
    bp = part(_glued_tube("inside"))
    d, _ = built(bp)
    assert getattr(d.faces, "upright_root", False) is True
    scene = designs.fold_scene(bp, d)
    assert scene["measured"]["inside_in"] == {"length": 10.0, "width": 6.0, "depth": 8.0}
    assert scene["measured"]["open"] == ["up"]


def test_wing_lock_slit_cuts_through_in_3d_fold_preview():
    from dieline_engine import render

    bp = part(_slit_wing_box())
    d, _ = built(bp)
    scene = designs.fold_scene(bp, d)
    assert sum(len(f.get("holes", [])) for f in scene["faces"]) == 2
    png, _ = render.render_folded_png(scene, 1.0, "slit")
    assert png[:4] == b"\x89PNG"
