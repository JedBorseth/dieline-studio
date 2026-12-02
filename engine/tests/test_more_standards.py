"""Tests for the additional R&L slotted-family standards and telescoping pairs:
Reg_Taped, RSC-GS-NX, Reg_Gli_Ext_2pc, Tel_Body_Side_Sl, Tel_Lid_Side_SL, and create_telescope.
"""

from __future__ import annotations

import json
import math

import pytest

from dieline_engine import agent as agent_mod
from dieline_engine import designs, exports, fold3d, render, telescope
from dieline_engine.boards import get_board
from dieline_engine.checks import overall, run_checks
from dieline_engine.designs import BoxParams
from dieline_engine.designstore import DesignStore, new_design
from dieline_engine.geometry import Arc, LineType
from dieline_engine.settings import SettingsStore
from dieline_engine.styles import STYLES, Dims, get_style


def _creases(d):
    v = sorted({round(s.start[0], 6) for s in d.of_type(LineType.CREASE) if abs(s.start[0] - s.end[0]) < 1e-6})
    h = sorted({round(s.start[1], 6) for s in d.of_type(LineType.CREASE) if abs(s.start[1] - s.end[1]) < 1e-6})
    return v, h


def _agent(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    ag = agent_mod.Agent(store, lambda e: None)
    s = agent_mod.Session("s1", turns=1)
    t = agent_mod.Turn("s1", 1, [{"role": "user", "content": "test"}], None)
    s.active = t
    ag.sessions["s1"] = s
    return ag, s, t


# ------------------------------------------------------------------ Reg_Taped


def test_reg_taped_formulas_and_geometry():
    # 14 x 8 x 6 in 32 B KR (CAL 1/8, IL 1/16), E-S-E-S, regular flaps.
    b = get_board("32 B KR")
    d = get_style("reg-taped").make(Dims(14, 8, 6), b, {})
    m = d.meta
    assert m["standard"] == "Reg_Taped"
    assert m["calibrated"] is False
    # P1 = W + CAL - 1/16, P2 = L + CAL, P3 = W + CAL, P4 = L + CAL - 1/16
    assert m["panels_in"] == [8.0625, 14.125, 8.125, 14.0625]
    assert m["glue_lug_in"] == 0.0
    assert m["body_height_in"] == 6.3125
    assert m["top_flaps_in"] == [4.0, 4.0]
    assert m["bottom_flaps_in"] == [4.0, 4.0]
    assert d.size() == (44.375, 14.3125)
    # 3 vertical panel creases (no glue score) and 2 horizontal flap score rows.
    vx, hy = _creases(d)
    assert vx == [14.0625, 22.1875, 36.3125]
    assert hy == [4.0, 10.3125]
    # Both P4 (left, x=0) and P1 (right, x=width) have full-height straight free-edge cuts.
    w, h = d.size()
    for edge_x in (0.0, w):
        edge = [s for s in d.of_type(LineType.CUT) if abs(s.start[0] - edge_x) < 1e-6 and abs(s.end[0] - edge_x) < 1e-6]
        assert len(edge) == 1 and {edge[0].start[1], edge[0].end[1]} == {0.0, h}
    checks = {r.id: r for r in run_checks(d)}
    assert checks["closed_outline"].status == "pass"
    assert checks["crossings"].status == "pass"
    assert checks["length_width"].status == "pass"
    assert checks["preflight_panels"].status == "pass"
    assert checks["calibration"].status == "warn"
    assert overall(list(checks.values())) != "fail"


@pytest.mark.parametrize(
    "top,bottom", [("regular", "regular"), ("full_overlap", "cssc"), ("gap_lap", "regular"), ("cssc", "full_overlap")]
)
def test_reg_taped_flap_styles_and_faces(top, bottom):
    d = get_style("reg-taped").make(
        Dims(16, 10, 8),
        get_board("32 C KR"),
        {"order": "sese", "top_flaps": top, "bottom_flaps": bottom, "top_lap": 1.0, "bottom_lap": -0.5},
    )
    assert overall(run_checks(d)) != "fail"
    fm = d.faces
    assert "glue_lug" not in fm.faces
    assert fm.faces["P1"].lines["left"].kind == "free_edge"
    assert fm.faces["P4"].lines["right"].kind == "free_edge"
    assert fm.faces["P1"].keepouts == []
    # Rounding check watches CD and all four flap variables.
    assert set(d.meta["rounded_in"]) == {"CD", "TF1", "TF2", "BF1", "BF2"}


def test_reg_taped_features_and_tear_strip_warns_on_taped_joint():
    params = BoxParams(
        style="reg-taped",
        length=14,
        width=8,
        depth=8,
        board="32 B KR",
        features=[
            {
                "kind": "handhole",
                "placement": {
                    "on": "end_panels",
                    "x": "centred",
                    "y": {"from": "top_score", "to": "near_edge", "distance": 2},
                },
            },
            {
                "kind": "tear_strip",
                "route": {
                    "faces": "body_panels",
                    "direction": "horizontal",
                    "at": {"from": "bottom_score", "distance": 2},
                },
            },
        ],
    )
    res = designs.create_box(params)
    assert res["overall"] != "fail"
    joint = [c for c in res["checks"] if c["id"].endswith("_joint")]
    assert len(joint) == 1 and joint[0]["status"] == "warn"
    assert "taped P1/P4 butt joint" in joint[0]["message"]


def test_reg_taped_checks_length_ge_width_and_rejects_closure():
    bad = get_style("reg-taped").make(Dims(8, 12, 6), get_board("32 B KR"), {})
    assert {r.id: r.status for r in run_checks(bad)}["length_width"] == "fail"
    with pytest.raises(ValueError, match="no option"):
        get_style("reg-taped").make(Dims(14, 8, 6), get_board("32 B KR"), {"closure": "inside"})


# ------------------------------------------------------------------ RSC-GS-NX


def test_rsc_gs_nx_shared_reference_and_distinguishing_behaviour():
    # Sample-table DXF reference (17 1/2 x 13 1/4 x 16 1/4, 32 B KR, S-E-S-E, inside):
    # shared with test_engine.py's REG-GLIO-NX test because both standards produce identical
    # dimensions for regular flaps + inside closure on whole-sixteenth sizes.
    d = get_style("rsc-gs-nx").make(Dims(17.5, 13.25, 16.25), get_board("32 B KR"), {"order": "sese"})
    assert d.meta["standard"] == "RSC-GS-NX"
    assert d.meta["calibrated"] is False
    assert _creases(d) == ([1.5, 14.875, 32.5, 45.875], [6.625, 23.1875])
    assert d.size() == (63.375, 29.8125)
    assert "rounded_in" not in d.meta
    checks = {r.id: r for r in run_checks(d)}
    assert "rounding" not in checks
    assert checks["closed_outline"].status == "pass"
    assert checks["calibration"].status == "warn"

    # Distinguishing behaviour 1: RSC-GS-NX has NO 1/16 rounding on depth or flaps, unlike REG-GLIO-NX.
    # D = 6 1/32 on 32 B KR -> CD = 6 11/32 (between sixteenths).
    b = get_board("32 B KR")
    reg = get_style("reg-glio-nx").make(Dims(14, 8, 6.03125), b, {})
    gs = get_style("rsc-gs-nx").make(Dims(14, 8, 6.03125), b, {})
    assert {r.id: r.status for r in run_checks(reg)}["rounding"] == "warn"
    assert "rounding" not in {r.id: r.status for r in run_checks(gs)}
    assert gs.meta["body_height_in"] == 6.03125 + 5 * b.cal - 4 * b.il - 0.0625

    # Distinguishing behaviour 2: regular flaps only (rejects flap-style and lap options).
    for opt in ("top_flaps", "bottom_flaps", "top_lap", "bottom_lap"):
        with pytest.raises(ValueError, match="no option"):
            get_style("rsc-gs-nx").make(Dims(14, 8, 6), b, {opt: "full_overlap" if "flaps" in opt else 0.5})

    # Distinguishing behaviour 3: CL=1 (inside) vs CL=2 (outside) closure mapping across orders and boards.
    for board_id in ("32 B KR", "32 C KR", "48 BC KR"):
        bd = get_board(board_id)
        for order in ("eses", "sese"):
            raw = [8.0, 14.0, 8.0, 14.0] if order == "eses" else [14.0, 8.0, 14.0, 8.0]
            ins = get_style("rsc-gs-nx").make(Dims(14, 8, 6), bd, {"order": order, "closure": "inside"})
            out = get_style("rsc-gs-nx").make(Dims(14, 8, 6), bd, {"order": order, "closure": "outside"})
            assert ins.meta["panels_in"] == [raw[0] + bd.cal - 0.125, raw[1] + bd.cal, raw[2] + bd.cal, raw[3] + bd.cal]
            assert out.meta["panels_in"] == [
                raw[0] + bd.cal - bd.il - 0.125,
                raw[1] + bd.cal,
                raw[2] + bd.cal,
                raw[3] + bd.cal + bd.il,
            ]


# ------------------------------------------------------------------ Reg_Gli_Ext_2pc


def test_reg_gli_ext_2pc_formulas_and_inclusive_depth_lug():
    b = get_board("32 B KR")
    # D = 11.5 -> lug 1.25; D = 12.0 -> lug 1.5 (D >= 12 is inclusive in Reg_Gli_Ext_2pc).
    d_short = get_style("reg-gli-ext-2pc").make(Dims(40, 20, 11.5), b, {})
    assert d_short.meta["glue_lug_in"] == 1.25
    d = get_style("reg-gli-ext-2pc").make(Dims(40, 20, 12.0), b, {})
    m = d.meta
    assert m["standard"] == "Reg_Gli_Ext_2pc"
    assert m["calibrated"] is False
    assert m["pieces_per_box"] == 2
    assert m["glue_lug_in"] == 1.5
    assert m["lug_extension_in"] == 1.25
    assert m["panels_in"] == [20.0, 40.125]  # [W + CAL - 1/8, L + CAL]
    assert m["body_height_in"] == 12.3125
    assert m["top_flaps_in"] == [10.0, 10.0]
    assert m["bottom_flaps_in"] == [10.0, 10.0]
    assert d.size() == (1.5 + 40.125 + 20.0, 12.3125 + 20.0)
    assert set(m["rounded_in"]) == {"DP"}  # only DP rounds in Reg_Gli_Ext_2pc
    vx, hy = _creases(d)
    assert vx == [1.5, 41.625]  # glue score, P1/P2 score
    assert hy == [10.0, 22.3125]
    checks = {r.id: r for r in run_checks(d)}
    assert checks["closed_outline"].status == "pass"
    assert checks["preflight_panels"].status == "pass"
    assert checks["calibration"].status == "warn"
    # Face map: P1, P2, glue_lug hinged from P2, extended lug faces, flaps on P1 & P2.
    fm = d.faces
    assert fm.resolve("body_panels") == ["P1", "P2"]
    assert fm.faces["glue_lug"].parent == "P2"
    assert {"glue_lug_ext_top", "glue_lug_ext_bottom"} <= set(fm.faces)
    assert any(k.kind == "glue_landing" for k in fm.faces["P1"].keepouts)
    assert any(k.kind == "glue_landing" for k in fm.faces["top_flap_P1"].keepouts)


def test_reg_gli_ext_2pc_defaults_to_quantity_2_everywhere(tmp_path):
    assert get_style("reg-gli-ext-2pc").default_quantity == 2
    cat = {s["id"]: s for s in designs.catalog()["styles"]}
    assert cat["reg-gli-ext-2pc"]["default_quantity"] == 2
    # Store (used by plain form) defaults to quantity 2.
    p = BoxParams(style="reg-gli-ext-2pc", length=40, width=20, depth=12, board="32 B KR")
    st = new_design(p)
    assert len(st.parts) == 1 and st.parts[0].quantity == 2
    # Agent create_box defaults to quantity 2 and honours explicit override.
    ag, _, t = _agent(tmp_path)
    out = ag._dispatch(
        t,
        "create_box",
        {"style": "reg-gli-ext-2pc", "length": 40, "width": 20, "depth": 12, "units": "in", "board": "32 B KR"},
        "c1",
    )
    assert out["parts"][0]["quantity"] == 2
    out2 = ag._dispatch(
        t,
        "create_box",
        {
            "style": "reg-gli-ext-2pc",
            "length": 40,
            "width": 20,
            "depth": 12,
            "units": "in",
            "board": "32 B KR",
            "quantity": 4,
        },
        "c2",
    )
    assert out2["parts"][0]["quantity"] == 4
    assert not any(c["id"] == "part_p1_quantity" for c in out2.get("design_checks", []))
    # Dropping quantity to 1 via update_part warns that it is only half a box.
    half = ag._dispatch(t, "update_part", {"quantity": 1}, "c3")
    q_chk = next(c for c in half["design_checks"] if c["id"] == "part_p1_quantity")
    assert q_chk["status"] == "warn" and "half a box" in q_chk["message"]
    # Odd quantity > 1 also warns.
    odd = ag._dispatch(t, "update_part", {"quantity": 3}, "c4")
    q_odd = next(c for c in odd["design_checks"] if c["id"] == "part_p1_quantity")
    assert q_odd["status"] == "warn" and "odd quantity 3" in q_odd["message"]


def test_reg_gli_ext_2pc_features_and_tear_strip():
    params = BoxParams(
        style="reg-gli-ext-2pc",
        length=40,
        width=20,
        depth=12,
        board="32 B KR",
        features=[
            {
                "kind": "handhole",
                "placement": {
                    "on": "end_panels",
                    "x": "centred",
                    "y": {"from": "top_score", "to": "near_edge", "distance": 2},
                },
            },
            {
                "kind": "tear_strip",
                "route": {
                    "faces": ["P1", "P2"],
                    "direction": "horizontal",
                    "at": {"from": "bottom_score", "distance": 3},
                },
            },
        ],
    )
    res = designs.create_box(params)
    assert res["overall"] != "fail"
    # Tear strip with default glue_joint="cross" carries across glue_lug beyond P2.
    ts = next(f for f in res["features"] if f["kind"] == "tear_strip")
    assert "glue_lug" in ts["faces"]


# ------------------------------------------------------------------ Tel_Body_Side_Sl & Tel_Lid_Side_SL


def test_tel_body_and_lid_formulas_hand_slots_and_checks():
    b = get_board("32 C KR")  # CAL 3/16 = 0.1875, IL 1/8 = 0.125
    body = get_style("tel-body-side-sl").make(Dims(14, 8, 6), b, {})
    body_solid = get_style("tel-body-side-sl").make(Dims(14, 8, 6), b, {"hand_slots": "none"})
    lid = get_style("tel-lid-side-sl").make(Dims(14, 8, 6), b, {})

    # Tel_Body_Side_Sl: base (L + CAL) x (W + 2*CAL), walls D + IL, default hand_slots="standard".
    assert body.meta["standard"] == "Tel_Body_Side_Sl"
    assert body.meta["calibrated"] is False
    assert body.meta["center_panel_in"] == {"length": 14.1875, "width": 8.375}
    assert body.meta["wall_depth_in"] == 6.125
    assert body.meta["hand_slots"] is True
    assert body.meta["die_cut_features"] == 2
    assert body.size() == (14.1875 + 2 * 6.125, 8.375 + 2 * 6.125)
    assert len(body.of_type(LineType.CREASE)) == 8
    # 20 outline cuts + 2 obround hand slots (2 lines + 2 arcs each = 8 segments).
    assert len(body.of_type(LineType.CUT)) == 28
    assert {"hand_slot_wall_left", "hand_slot_wall_right"} <= set(body.ops)
    # Verify hand-slot placement matches Tel_Body_Side_Sl.txt (3.5" x 1.25", r=5/8", 2.5" from open rim).
    base_y0 = 6.125
    base_yc = base_y0 + 8.375 / 2
    for op_name, open_x, sign in (
        ("hand_slot_wall_left", 0.0, 1.0),
        ("hand_slot_wall_right", 14.1875 + 2 * 6.125, -1.0),
    ):
        segs = [s for s in body.segments if s.op == op_name]
        arcs = [s for s in segs if isinstance(s, Arc)]
        assert len(arcs) == 2
        assert all(pytest.approx(0.625) == a.radius for a in arcs)
        xs = [p[0] for s in segs for p in (s.start, s.end)]
        ys = [p[1] for s in segs for p in (s.start, s.end)]
        # Arc endpoints are at the straight-segment tangents; true y-extent adds 0.625 radius each end.
        assert min(ys) == pytest.approx(base_yc - 1.75 + 0.625)
        assert max(ys) == pytest.approx(base_yc + 1.75 - 0.625)
        if sign > 0:
            assert min(xs) == pytest.approx(open_x + 2.5)
            assert max(xs) == pytest.approx(open_x + 3.75)
        else:
            assert max(xs) == pytest.approx(open_x - 2.5)
            assert min(xs) == pytest.approx(open_x - 3.75)
    designs.check_outputs(body, {"cf2": designs.write_cf2(body), "dxf": designs.write_dxf(body)})
    # Solid end walls option omits the two hand slots.
    assert len(body_solid.of_type(LineType.CUT)) == 20
    assert "hand_slots" not in body_solid.meta
    # Shallow tray refuses default hand_slots="standard" and works with hand_slots="none".
    with pytest.raises(ValueError, match="hand_slots"):
        get_style("tel-body-side-sl").make(Dims(14, 8, 3), b, {})
    shallow = get_style("tel-body-side-sl").make(Dims(14, 8, 3), b, {"hand_slots": "none"})
    assert len(shallow.of_type(LineType.CUT)) == 20

    # Tel_Lid_Side_SL: top (L + 3*CAL) x (W + 5*CAL), walls D + 2*IL, flap-consistent inside (L+2CAL)x(W+2CAL).
    assert lid.meta["standard"] == "Tel_Lid_Side_SL"
    assert lid.meta["calibrated"] is False
    assert lid.meta["center_panel_in"] == {"length": 14 + 3 * 0.1875, "width": 8 + 5 * 0.1875}
    assert lid.meta["wall_depth_in"] == 6 + 2 * 0.125
    assert lid.meta["lid_inside_in"] == {"length": 14 + 2 * 0.1875, "width": 8 + 2 * 0.1875, "depth": 6 + 0.125}
    assert lid.size() == (14.5625 + 2 * 6.25, 8.9375 + 2 * 6.25)
    assert len(lid.of_type(LineType.CREASE)) == 8
    assert len(lid.of_type(LineType.CUT)) == 20

    for d in (body, body_solid, lid):
        checks = {r.id: r for r in run_checks(d)}
        assert checks["closed_outline"].status == "pass"
        assert checks["crossings"].status == "pass"
        assert checks["material"].status == "pass"
        assert checks["length_width"].status == "pass"
        assert checks["calibration"].status == "warn"
    # L < W fails.
    bad = get_style("tel-body-side-sl").make(Dims(6, 10, 4), b, {})
    assert {r.id: r.status for r in run_checks(bad)}["length_width"] == "fail"
    # Double-wall triggers preflight_pointage warning.
    dw = get_style("tel-body-side-sl").make(Dims(14, 8, 6), get_board("48 BC KR"), {})
    assert {r.id: r.status for r in run_checks(dw)}["preflight_pointage"] == "warn"


def test_telescope_faces_selectors_and_features():
    b = get_board("32 B KR")
    body = get_style("tel-body-side-sl").make(Dims(14, 8, 6), b, {})
    lid = get_style("tel-lid-side-sl").make(Dims(14, 8, 3), b, {})

    # Body has 'base' (box-side names only) and walls with open_edge at top; lid has 'top' and open_edge at bottom.
    assert "base" in body.faces.faces and "top" not in body.faces.faces
    assert "top" in lid.faces.faces and "base" not in lid.faces.faces
    base_lines = set(body.faces.faces["base"].lines)
    assert {"front_edge", "back_edge", "left_edge", "right_edge", "centre_x", "centre_y"} == base_lines
    assert body.faces.faces["wall_left"].lines["top"].kind == "open_edge"
    assert body.faces.faces["wall_left"].lines["bottom"].kind == "score"
    assert lid.faces.faces["wall_left"].lines["top"].kind == "score"
    assert lid.faces.faces["wall_left"].lines["bottom"].kind == "open_edge"
    assert body.faces.resolve("end_panels") == ["wall_left", "wall_right"]
    assert body.faces.resolve("side_panels") == ["wall_front", "wall_back"]
    assert len(body.faces.resolve("corner_flaps")) == 4

    # Custom handholes on end_panels (with hand_slots="none") + vent on base using box-side edges + artwork on lid top.
    body_feat = designs.create_box(
        BoxParams(
            style="tel-body-side-sl",
            length=14,
            width=8,
            depth=6,
            board="32 B KR",
            options={"hand_slots": "none"},
            features=[
                {
                    "kind": "handhole",
                    "placement": {
                        "on": "end_panels",
                        "x": "centred",
                        "y": {"from": "open_edge", "to": "near_edge", "distance": 1.5},
                    },
                },
                {
                    "kind": "vent",
                    "diameter": 1,
                    "placement": {
                        "on": "base",
                        "x": {"from": "left_edge", "to": "centre", "distance": 3},
                        "y": {"from": "front_edge", "to": "centre", "distance": 3},
                    },
                },
            ],
        )
    )
    assert body_feat["overall"] != "fail"
    # Generic 'left' is not defined on 'base' per DESIGN-SYSTEM.md (becomes stale / blocks export).
    bad_ref = designs.create_box(
        BoxParams(
            style="tel-body-side-sl",
            length=14,
            width=8,
            depth=6,
            board="32 B KR",
            features=[
                {
                    "kind": "vent",
                    "diameter": 1,
                    "placement": {
                        "on": "base",
                        "x": {"from": "left", "to": "centre", "distance": 3},
                        "y": "centred",
                    },
                }
            ],
        )
    )
    assert bad_ref["overall"] == "fail"
    assert bad_ref["features"][0]["status"] == "stale"
    assert "no reference line 'left'" in bad_ref["features"][0]["reason"]
    # Artwork on lid top.
    lid_art = designs.create_box(
        BoxParams(
            style="tel-lid-side-sl",
            length=14,
            width=8,
            depth=3,
            board="32 B KR",
            artwork=[
                {
                    "kind": "shape",
                    "shape": "star",
                    "diameter": 3,
                    "placement": {"on": "top", "x": "centred", "y": "centred"},
                }
            ],
        )
    )
    assert lid_art["overall"] != "fail"


# ------------------------------------------------------------------ Telescope set (create_telescope + fit)


def test_create_telescope_full_and_partial_fit_checks(tmp_path):
    ag, _, t = _agent(tmp_path)
    # Full telescope (default side_slotted, default 1/8" clearance).
    out = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "units": "in", "board": "32 B KR"},
        "tel1",
    )
    assert len(out["parts"]) == 2
    assert [p["label"] for p in out["parts"]] == ["body", "lid"]
    assert len(out["groups"]) == 1 and out["groups"][0]["kind"] == "telescoping"
    assert len(out["links"]) == 1
    lk = out["links"][0]
    assert lk["container"] == "p2" and lk["contained"] == "p1"  # lid contains body
    dchecks = {c["id"]: c for c in out["design_checks"]}
    assert dchecks[lk["id"]]["status"] == "pass"
    assert "1/8 in clearance along the length, 1/8 in clearance across" in dchecks[lk["id"]]["message"]
    assert f"{lk['id']}_depth" not in dchecks  # full telescope sits cleanly on rim
    assert dchecks["fit_telescoping_unchecked"]["status"] == "info"
    assert out["_image"][:8] == b"\x89PNG\r\n\x1a\n"
    assert out["read_back"]["full_telescope"] is True

    # Partial telescope lid (lid_depth 2 1/2" over 8" base): no false "lid won't close" warning.
    out_p = ag._dispatch(
        t,
        "create_telescope",
        {"length": 16, "width": 10, "depth": 8, "lid_depth": "2 1/2", "units": "in", "board": "32 C KR"},
        "tel2",
    )
    lk2 = out_p["links"][0]["id"]
    dchecks2 = {c["id"]: c for c in out_p["design_checks"]}
    assert dchecks2[lk2]["status"] == "pass"
    assert f"{lk2}_depth" not in dchecks2
    assert out_p["read_back"]["full_telescope"] is False


def test_create_telescope_flap_consistent_32c_and_raw_interference(tmp_path):
    """Regression for review finding 1: 14 x 8 x 6 on 32 C KR (CAL 3/16) with 1/8" default clearance.

    Body outside = (14 + 2*3/16, 8 + 3*3/16) = (14 3/8, 8 9/16).
    Lid clear inside (accounting for lid's own two corner flaps inside wall_front/wall_back) =
    (L_lid + 2*CAL, W_lid + 2*CAL). Solving for 1/8" clearance gives L_lid = 14 1/8, W_lid = 8 5/16,
    lid top panel = (14 11/16, 9 1/4), lid clear inside = (14 1/2, 8 11/16) -> true 1/8" clearance
    on both axes.
    """
    ag, _, t = _agent(tmp_path)
    out = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "units": "in", "board": "32 C KR"},
        "c32",
    )
    lid_part = next(p for p in out["pair"] if p["role"] == "lid")
    body_part = next(p for p in out["pair"] if p["role"] == "base")
    assert body_part["params"]["options"]["hand_slots"] == "standard"
    assert lid_part["params"]["length"] == 14.125
    assert lid_part["params"]["width"] == 8.3125  # W + CAL (3/16) + clearance (1/8)
    assert lid_part["summary"]["center_panel_in"] == {"length": 14.6875, "width": 9.25}
    # Geometric inside between lid side walls (9 1/4 - 3/16 = 9 1/16) minus 2 corner flaps (3/8) = 8 11/16;
    # minus body outside (8 9/16) = exact 1/8" clearance!
    assert lid_part["summary"]["lid_inside_in"] == {"length": 14.5, "width": 8.6875, "depth": 6.125}
    fit_c = next(c for c in out["design_checks"] if c["id"] == out["links"][0]["id"])
    assert fit_c["status"] == "pass"
    assert "1/8 in clearance along the length, 1/8 in clearance across" in fit_c["message"]

    # Square telescope box (10 x 10 x 6 on 32 C KR): W_lid exceeds L_lid by CAL (3/16), still passes cleanly.
    sq = ag._dispatch(
        t,
        "create_telescope",
        {"length": 10, "width": 10, "depth": 6, "units": "in", "board": "32 C KR"},
        "sq1",
    )
    assert sq["design_overall"] != "fail"
    fit_sq = next(c for c in sq["design_checks"] if c["id"] == sq["links"][0]["id"])
    assert (
        fit_sq["status"] == "pass" and "1/8 in clearance along the length, 1/8 in clearance across" in fit_sq["message"]
    )

    # Pairing raw Tel_Body_Side_Sl(14,8,6) + Tel_Lid_Side_SL(14,8,6) on 32 C KR reveals the -3/16" width bind.
    ag._dispatch(
        t,
        "create_box",
        {
            "style": "tel-body-side-sl",
            "length": 14,
            "width": 8,
            "depth": 6,
            "units": "in",
            "board": "32 C KR",
            "label": "body",
        },
        "raw1",
    )
    ag._dispatch(
        t,
        "create_box",
        {
            "style": "tel-lid-side-sl",
            "length": 14,
            "width": 8,
            "depth": 6,
            "units": "in",
            "board": "32 C KR",
            "action": "add",
            "label": "lid",
        },
        "raw2",
    )
    linked = ag._dispatch(t, "link_fit", {"container": "lid", "contained": "body"}, "raw3")
    fit_raw = next(c for c in linked["design_checks"] if c["id"] == linked["links"][0]["id"])
    assert (
        fit_raw["status"] == "warn"
        and "3/16 in too big" in fit_raw["message"]
        and "doesn't go in" in fit_raw["message"]
    )


def test_create_telescope_clearance_bounds_overhang_and_mixed_boards(tmp_path):
    ag, _, t = _agent(tmp_path)
    # clearance = 0 gives exact 0" flap-consistent clearance (L_lid = L, W_lid = W + CAL) and warns tight.
    zero = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "units": "in", "board": "32 B KR", "clearance": 0},
        "t0",
    )
    lid_part = next(p for p in zero["pair"] if p["role"] == "lid")
    assert lid_part["params"]["length"] == 14 and lid_part["params"]["width"] == 8.125
    fit0 = next(c for c in zero["design_checks"] if c["id"] == zero["links"][0]["id"])
    assert fit0["status"] == "warn" and "tight (0 in clearance)" in fit0["message"]

    # Shallow body (depth 3") automatically sets hand_slots='none' so it builds cleanly.
    shallow = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 3, "units": "in", "board": "32 B KR"},
        "t_sh",
    )
    body_sh = next(p for p in shallow["pair"] if p["role"] == "base")
    assert body_sh["params"]["options"]["hand_slots"] == "none"

    # Over-loose clearance (3/4") warns loose.
    loose = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "units": "in", "board": "32 B KR", "clearance": "3/4"},
        "t1",
    )
    fit1 = next(c for c in loose["design_checks"] if c["id"] == loose["links"][0]["id"])
    assert fit1["status"] == "warn" and "loose" in fit1["message"]

    # Lid deeper than body warns skirt overhangs bottom.
    deep = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "lid_depth": 8, "units": "in", "board": "32 B KR"},
        "t2",
    )
    depth_chk = next(c for c in deep["design_checks"] if c["id"].endswith("_depth"))
    assert depth_chk["status"] == "warn" and "overhang" in depth_chk["message"]

    # Mixed boards (48 BC KR body + 32 C KR lid): lid still hits exact 1/8" clearance.
    mixed = ag._dispatch(
        t,
        "create_telescope",
        {
            "length": 20,
            "width": 12,
            "depth": 8,
            "lid_depth": 3,
            "units": "in",
            "board": "48 BC KR",
            "lid_board": "32 C KR",
            "clearance": "1/8",
        },
        "t3",
    )
    fit_m = next(c for c in mixed["design_checks"] if c["id"] == mixed["links"][0]["id"])
    assert (
        fit_m["status"] == "pass" and "1/8 in clearance along the length, 1/8 in clearance across" in fit_m["message"]
    )


def test_create_telescope_hsc_variant_dry_run_retry_and_export(tmp_path):
    ag, _, t = _agent(tmp_path)
    # dry_run leaves no design.
    dry = ag._dispatch(
        t,
        "create_telescope",
        {
            "length": 14,
            "width": 10,
            "depth": 6,
            "lid_depth": 3,
            "units": "in",
            "board": "32 B KR",
            "variant": "hsc",
            "dry_run": True,
        },
        "d1",
    )
    assert dry["dry_run"] == "nothing was changed"
    assert ag.store.current("s1") is None

    # Real HSC telescope pair.
    res = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 10, "depth": 6, "lid_depth": 3, "units": "in", "board": "32 B KR", "variant": "hsc"},
        "h1",
    )
    body_p = next(p for p in res["pair"] if p["role"] == "base")
    lid_p = next(p for p in res["pair"] if p["role"] == "lid")
    assert body_p["params"]["style"] == "hsc-gl" and body_p["params"]["options"]["use"] == "tray"
    assert lid_p["params"]["style"] == "hsc-gl" and lid_p["params"]["options"]["use"] == "lid"
    assert math.isclose(lid_p["params"]["length"], 14 + 2 * 0.125 + 0.125)
    assert math.isclose(lid_p["params"]["width"], 10 + 2 * 0.125 + 0.125)
    fit_h = next(c for c in res["design_checks"] if c["id"] == res["links"][0]["id"])
    assert fit_h["status"] == "pass"

    # Retry with same call_id is idempotent.
    again = ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 10, "depth": 6, "lid_depth": 3, "units": "in", "board": "32 B KR", "variant": "hsc"},
        "h1",
    )
    assert again["design_id"] == res["design_id"] and again["revision"] == res["revision"]

    # Export and reopen a side-slotted telescope pair cleanly.
    ag._dispatch(
        t,
        "create_telescope",
        {"length": 14, "width": 8, "depth": 6, "lid_depth": 3, "units": "in", "board": "32 B KR"},
        "s_exp",
    )
    snap = ag.store.current("s1")
    payload = ag.store.payload(snap)
    exported = exports.export_design(
        ag.store.export_parts(snap),
        tmp_path,
        "RL26-TEL1",
        ["cf2", "dxf"],
        design_id=snap.id,
        revision=snap.revision,
        design_checks=ag.store.check_exportable(snap),
        structure={"groups": payload["groups"], "links": payload["links"]},
    )
    record = json.loads(open(exported["job_path"]).read())
    assert len(record["parts"]) == 2
    assert record["groups"][0]["kind"] == "telescoping" and len(record["links"]) == 1
    reopened = designs.open_job(record, "regenerate")
    assert reopened["changes"] == []


def test_catalog_and_agent_tools_expose_all_slotted_standards():
    expected = {
        "reg-glio-nx",
        "reg-gli-ext",
        "hsc-gl",
        "tube-glued",
        "reg-taped",
        "rsc-gs-nx",
        "reg-gli-ext-2pc",
        "tel-body-side-sl",
        "tel-lid-side-sl",
    }
    assert expected <= set(STYLES)
    cat_ids = {s["id"] for s in designs.catalog()["styles"]}
    assert expected <= cat_ids
    tools = {t["name"]: t for t in agent_mod.tools_for(agent_mod.Settings())}
    assert "create_telescope" in tools
    assert expected <= set(tools["create_box"]["input_schema"]["properties"]["style"]["enum"])
    # System prompt mentions the new styles and guidance.
    for token in (
        "reg-taped",
        "rsc-gs-nx",
        "reg-gli-ext-2pc",
        "tel-body-side-sl",
        "tel-lid-side-sl",
        "create_telescope",
    ):
        assert token in agent_mod.SYSTEM_PROMPT


def test_telescope_mm_units_round_trip():
    body, lid, sizing = telescope.pair_params(
        length=355.6, width=203.2, depth=152.4, units="mm", board="32 B KR", clearance=3.175
    )
    assert body.units == lid.units == "mm"
    st, gid, body_id, lid_id, link_id = telescope.add_telescope(None, body, lid, label="shipper")
    store = DesignStore()
    payload = store.mutate("mm", lambda _cur: st)
    fit = next(c for c in payload["design_checks"] if c["id"] == link_id)
    assert fit["status"] == "pass" and "1/8 in clearance" in fit["message"]


def test_all_new_standards_fold_in_3d():
    for style in ("reg-taped", "rsc-gs-nx", "reg-gli-ext-2pc", "tel-body-side-sl", "tel-lid-side-sl"):
        p = BoxParams(style=style, length=14, width=8, depth=6, board="32 C KR")
        d = designs.build(p)
        sc = fold3d.fold_scene(p, d)
        png, _ = render.render_folded_png(sc, title=style)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert all(r["explained"] for r in sc["measured"].get("readings", []))
        if style == "tel-body-side-sl":
            assert sum(len(f["holes"]) for f in sc["faces"]) == 2
