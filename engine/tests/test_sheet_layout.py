"""Tests for multi-up sheet layouts (sheet_layout.py, sheet_layout_tools.py, designstore & exports)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dieline_engine import designs, exports, partitions, sheet_layout
from dieline_engine.agent import Agent, Turn
from dieline_engine.cf2 import read_cf2
from dieline_engine.checks import MACHINES
from dieline_engine.designs import BoxParams
from dieline_engine.designstore import (
    DesignStore,
    add_part,
    design_from_parts,
    new_design,
    remove_part,
    set_sheet_layout,
)
from dieline_engine.dxf import read_dxf
from dieline_engine.geometry import Arc, Dieline, Line, LineType, Operation
from dieline_engine.rpc import Server
from dieline_engine.settings import SettingsStore
from dieline_engine.topology import validate


def _rsc(length=10, width=8, depth=6, board="32 B KR", **opts):
    params = BoxParams(
        style="reg-glio-nx", length=length, width=width, depth=depth, units="in", board=board, options=opts
    )
    return params, designs.build(params)


def _hsc(length=10, width=8, depth=6, board="32 B KR"):
    params = BoxParams(style="hsc-gl", length=length, width=width, depth=depth, units="in", board=board)
    return params, designs.build(params)


def _rect_part(w: float, h: float, flute: str = "y", board: str = "32 B KR") -> Dieline:
    d = Dieline(
        name=f"rect {w}x{h}",
        units="in",
        meta={"style": "custom", "board": board, "cal_in": 0.125, "flute": flute, "calibrated": False},
    )
    d.add_op(Operation("outline", "outline", closed=True))
    d.add_polyline([(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)], LineType.CUT, closed=True, op="outline")
    return d


def _partition_parts():
    spec = partitions.spec_from_inputs(
        "box_cells",
        {"length": 12, "width": 8, "depth": 6, "cells_long": 3, "cells_short": 2, "board": "32 B KR"},
    )
    plan = partitions.plan_set(spec)
    out = []
    for idx, piece in enumerate(plan.pieces, start=1):
        pp = partitions.PartitionParams(units="in", board=piece.board, role=piece.role, set=spec)
        out.append((f"p{idx}", pp, designs.build(pp)))
    return out


# ------------------------------------------------------------------ maths & known yields


def test_known_yield_plain_grid_fixed_sheet():
    # 10 x 10 blank on 22 x 22 sheet with 0.5 trim L/R/T, 0.75 gripper, 0.5 gutter:
    # Usable = 21 x 20.75 -> fits 2 x 2 = 4 ups with common-line (20 x 20 <= 21 x 20.75),
    # and with 0.5 gutter: 20.5 x 20.5 <= 21 x 20.75 -> ALSO fits 4 ups!
    # Known exact yield = (4 * 100) / (22 * 22) * 100 = 400 / 484 * 100 = 82.64%.
    part = _rect_part(10.0, 10.0)
    margins = sheet_layout.LayoutMargins(
        gripper_in=0.75, trim_top_in=0.5, trim_left_in=0.5, trim_right_in=0.5, gutter_in=0.5
    )
    cands = sheet_layout.compute_candidates(
        [("p1", part)],
        sheet={"w": 22.0, "h": 22.0},
        margins=margins,
        allow_rotation=False,
        common_line=False,
    )
    assert len(cands) == 1
    built, summ = cands[0]
    assert summ["ups"] == 4
    assert summ["rows"] == 2 and summ["cols"] == 2
    assert summ["yield_pct"] == pytest.approx(400.0 / 484.0 * 100.0, abs=0.05)
    assert built.overall == "warn"  # provisional calibration warning only
    assert all(c.status != "fail" for c in built.checks)


def test_common_line_fits_more_ups_and_deduplicates_knives():
    # 10 x 10 part on 21.5 x 21.5 sheet with 0.5 trims & 0.75 gripper:
    # Usable = 20.5 x 20.25 -> with 0.5 gutter, 2x2 needs 20.5 x 20.5 (only 2 ups fit in Y!).
    # With common-line, 2x2 needs 20.0 x 20.0 <= 20.5 x 20.25 -> 4 ups fit!
    part = _rect_part(10.0, 10.0)
    margins = sheet_layout.LayoutMargins(
        gripper_in=0.75, trim_top_in=0.5, trim_left_in=0.5, trim_right_in=0.5, gutter_in=0.5
    )
    cands_no_cl = sheet_layout.compute_candidates(
        [("p1", part)], sheet={"w": 21.5, "h": 21.5}, margins=margins, allow_rotation=False, common_line=False
    )
    cands_cl = sheet_layout.compute_candidates(
        [("p1", part)], sheet={"w": 21.5, "h": 21.5}, margins=margins, allow_rotation=False, common_line=True
    )
    assert cands_no_cl[0][1]["ups"] == 2
    top_built, top_summ = cands_cl[0]
    assert top_summ["ups"] == 4
    assert top_summ["common_line"] is True
    assert top_built.shared_cut_count >= 4  # 2x2 grid shares 4 interior 10" cut edges
    assert top_built.shared_cut_length_in == pytest.approx(40.0, abs=0.01)
    # Topology validate confirms ZERO overlapping/duplicate knives on the composed sheet!
    rep = validate(top_built.dieline)
    assert rep.ok, f"expected valid topology, got {rep.invalid}"
    assert rep.material_faces == 4
    # A 4-up 10x10 without dedup would have 16 cut segments (160" knife). Deduplicated has 120" knife.
    total_cut_len = sum(s.length for s in top_built.dieline.of_type(LineType.CUT))
    assert total_cut_len == pytest.approx(120.0, abs=0.01)


def test_rsc_on_presses_and_common_line_180_cols():
    _, d = _rsc(8, 6, 4)
    cands = sheet_layout.compute_candidates([("p1", d)], press="Pioneer 120 x 100")
    assert cands
    top_built, top_summ = cands[0]
    assert top_summ["press"] == "Pioneer 120 x 100"
    assert top_summ["ups"] >= 4
    assert 0 < top_summ["yield_pct"] <= 100
    assert all(c.status != "fail" for c in top_built.checks)
    # Verify common-line 180-deg alternate columns shares the straight P1 free edge on an RSC!
    cands_2up = sheet_layout.compute_candidates(
        [("p1", d)], press="Pioneer 120 x 100", max_ups=2, allow_rotation=True, common_line=True
    )
    assert any(s["common_line"] and s["allow_rotation"] for _, s in cands_2up)
    shared_cand = next(b for b, s in cands_2up if s["common_line"])
    assert shared_cand.shared_cut_count >= 1
    assert validate(shared_cand.dieline).ok


def test_press_resolution_all_shop_presses():
    for m in MACHINES:
        assert sheet_layout.resolve_press(m.name) == m
    assert sheet_layout.resolve_press("flatbed").name == "Flatbed 60 x 46"
    assert sheet_layout.resolve_press("bausse").name == "Bausse 44 x 33"
    assert sheet_layout.resolve_press("pioneer").name == "Pioneer 120 x 100"
    assert sheet_layout.resolve_press("jumbo 66x190").name == "Jumbo 66 x 190"
    with pytest.raises(ValueError, match="matches several"):
        sheet_layout.resolve_press("jumbo")
    with pytest.raises(ValueError, match="unknown press"):
        sheet_layout.resolve_press("nonexistent press")


def test_flute_direction_strictly_respected():
    # Vertical flute part (flute="y"): on sheet_flute="y", MUST only ever get 0 or 180 deg, NEVER 90 or 270!
    _, d = _rsc(10, 6, 5)
    cands = sheet_layout.compute_candidates(
        [("p1", d)], sheet={"w": 60.0, "h": 46.0}, sheet_flute="y", allow_rotation=True
    )
    assert cands
    for _, summ in cands:
        for p in summ["placements"]:
            assert p["rotation_deg"] in (0, 180)

    # Horizontal flute part (flute="x"): on sheet_flute="y", MUST rotate 90 or 270 so flutes align with sheet Y!
    part_h = _rect_part(12.0, 6.0, flute="x")
    cands_h = sheet_layout.compute_candidates([("p1", part_h)], sheet={"w": 30.0, "h": 30.0}, sheet_flute="y")
    assert cands_h
    for _, summ in cands_h:
        for p in summ["placements"]:
            assert p["rotation_deg"] in (90, 270)
            assert sheet_layout.rotated_flute_axis("x", p["rotation_deg"]) == "y"

    # Forged 90-deg rotation on a vertical-flute part MUST fail layout_flute check!
    d_in = sheet_layout._to_inches(d)
    bw, bh = d_in.size()
    bad_up = sheet_layout.UpPlacement(0, "p1", 1.0, 1.0, 90, 0, 0, bh, bw)
    margins = sheet_layout.LayoutMargins()
    comp, shared, polys = sheet_layout.build_sheet_dieline({"p1": d_in}, [bad_up], "bad", 80.0, 80.0, "y", margins)
    checks = sheet_layout.check_layout(comp, {"p1": d_in}, [bad_up], polys, shared, 80.0, 80.0, "y", margins)
    flute_chk = next(c for c in checks if c.id == "layout_flute")
    assert flute_chk.status == "fail"


def test_partition_180_alternate_rows_shared_cut():
    parts = _partition_parts()
    pid, _, long_d = parts[0]
    cands = sheet_layout.compute_candidates(
        [(pid, long_d)], press="Flatbed 60 x 46", allow_rotation=True, common_line=True
    )
    assert cands
    top_built, top_summ = cands[0]
    assert top_summ["ups"] >= 4
    assert top_summ["common_line"] is True
    assert top_built.shared_cut_count >= 1
    assert validate(top_built.dieline).ok


def test_mixed_parts_partition_sheet_layout():
    parts = _partition_parts()
    d_list = [(pid, d) for pid, _, d in parts]
    cands = sheet_layout.compute_candidates(d_list, press="Flatbed 60 x 46", common_line=True)
    assert cands
    top_built, top_summ = cands[0]
    assert set(top_summ["part_ids"]) == {pid for pid, _, _ in parts}
    assert len({p["part_id"] for p in top_summ["placements"]}) == len(parts)
    assert top_summ["common_line"] is True
    assert all(c.status != "fail" for c in top_built.checks)
    assert validate(top_built.dieline).ok

    # Mixed parts with DIFFERENT boards must be refused.
    a = _rect_part(8.0, 6.0, board="32 B KR")
    b = _rect_part(8.0, 6.0, board="48 BC KR")
    with pytest.raises(ValueError, match="same board"):
        sheet_layout.compute_candidates([("p1", a), ("p2", b)], press="Flatbed 60 x 46")


def test_max_ups_and_no_rotation():
    part = _rect_part(8.0, 6.0)
    cands = sheet_layout.compute_candidates(
        [("p1", part)], press="Flatbed 60 x 46", max_ups=3, allow_rotation=False, common_line=False
    )
    assert cands
    assert cands[0][1]["ups"] == 3
    assert all(p["rotation_deg"] == 0 for p in cands[0][1]["placements"])


# ------------------------------------------------------------------ layout checks (failures & warnings)


def test_layout_checks_detect_overlap_margins_press_web():
    part = _rect_part(10.0, 10.0)
    margins = sheet_layout.LayoutMargins(
        gripper_in=0.75, trim_top_in=0.5, trim_left_in=0.5, trim_right_in=0.5, min_web_in=0.25
    )

    # 1. Overlapping ups fail layout_overlap.
    ups_ov = [
        sheet_layout.UpPlacement(0, "p1", 1.0, 1.0, 0, 0, 0, 10.0, 10.0),
        sheet_layout.UpPlacement(1, "p1", 5.0, 1.0, 0, 0, 1, 10.0, 10.0),
    ]
    comp, shared, polys = sheet_layout.build_sheet_dieline({"p1": part}, ups_ov, "ov", 30.0, 20.0, "y", margins)
    checks = sheet_layout.check_layout(comp, {"p1": part}, ups_ov, polys, shared, 30.0, 20.0, "y", margins)
    assert next(c for c in checks if c.id == "layout_overlap").status == "fail"

    # 2. Intrusion into gripper / trim fails layout_margins.
    ups_m = [sheet_layout.UpPlacement(0, "p1", 0.2, 0.2, 0, 0, 0, 10.0, 10.0)]
    comp, shared, polys = sheet_layout.build_sheet_dieline({"p1": part}, ups_m, "m", 20.0, 20.0, "y", margins)
    checks = sheet_layout.check_layout(comp, {"p1": part}, ups_m, polys, shared, 20.0, 20.0, "y", margins)
    assert next(c for c in checks if c.id == "layout_margins").status == "fail"

    # 3. Sheet exceeding press max fails layout_press.
    bausse = sheet_layout.resolve_press("Bausse 44 x 33")
    ups_ok = [sheet_layout.UpPlacement(0, "p1", 1.0, 1.0, 0, 0, 0, 10.0, 10.0)]
    comp, shared, polys = sheet_layout.build_sheet_dieline(
        {"p1": part}, ups_ok, "big", 80.0, 60.0, "y", margins, bausse.name
    )
    checks = sheet_layout.check_layout(comp, {"p1": part}, ups_ok, polys, shared, 80.0, 60.0, "y", margins, bausse)
    assert next(c for c in checks if c.id == "layout_press").status == "fail"

    # 4. Thin web (0.1" < 0.25" min_web) warns on layout_web.
    ups_web = [
        sheet_layout.UpPlacement(0, "p1", 1.0, 1.0, 0, 0, 0, 10.0, 10.0),
        sheet_layout.UpPlacement(1, "p1", 11.1, 1.0, 0, 0, 1, 10.0, 10.0),
    ]
    comp, shared, polys = sheet_layout.build_sheet_dieline({"p1": part}, ups_web, "web", 30.0, 20.0, "y", margins)
    checks = sheet_layout.check_layout(comp, {"p1": part}, ups_web, polys, shared, 30.0, 20.0, "y", margins)
    assert next(c for c in checks if c.id == "layout_web").status == "warn"

    # 5. Un-deduplicated duplicate knife on composed dieline fails layout_dedup.
    comp_dup = Dieline("dup", "in", list(comp.segments), dict(comp.meta), dict(comp.ops))
    comp_dup.add_line((1.0, 1.0), (11.0, 1.0), LineType.CUT, "up0.outline")
    checks_dup = sheet_layout.check_layout(comp_dup, {"p1": part}, ups_web, polys, shared, 30.0, 20.0, "y", margins)
    assert next(c for c in checks_dup if c.id == "layout_dedup").status == "fail"


# ------------------------------------------------------------------ tools, designstore & exports


def test_agent_layout_tools_choose_commit_and_export_round_trip(tmp_path: Path):
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update({"output_dir": str(tmp_path / "out")})
    events: list[dict] = []
    store = DesignStore(events.append)
    agent = Agent(settings, events.append, store)

    # Create a box in session "s".
    from dieline_engine.agent import Session

    params, _ = _rsc(8, 6, 4)
    state = new_design(params)
    payload = store.mutate("s", lambda _: state, origin="form")
    turn = Turn("s", 1, [], (payload["design_id"], payload["revision"]), payload["seq"])
    sess = Session("s", active=turn)
    agent.sessions["s"] = sess

    # 1. layout_sheet offers candidates without mutating the design.
    res = agent._dispatch(turn, "layout_sheet", {"press": "Flatbed 60 x 46"}, "tc1")
    assert res["design_unchanged"] is True
    assert len(res["candidates"]) >= 1
    assert "_image" in res and res["_image"].startswith(b"\x89PNG")
    cid = res["candidates"][0]["id"]
    assert store.current("s").revision == 1
    assert store.current("s").sheet_layouts == ()

    # 2. Agent cannot commit before the designer names the candidate in a later message.
    agent.sessions["s"].user_messages["m1"] = "layout this on the flatbed"
    with pytest.raises(ValueError, match="hasn't named"):
        agent._dispatch(turn, "choose_sheet_layout", {"candidate_id": cid, "message_id": "m1"}, "tc2")

    # 3. Designer names candidate in message m2 -> choose_sheet_layout commits through designstore.
    agent.sessions["s"].user_messages["m2"] = f"Use {cid} please"
    turn.number = 2
    chosen = agent._dispatch(turn, "choose_sheet_layout", {"candidate_id": cid, "message_id": "m2"}, "tc3")
    assert chosen["revision"] == 2
    assert chosen["layout"]["ups"] == res["candidates"][0]["ups"]
    assert "read_back" in chosen
    assert len(store.current("s").sheet_layouts) == 1

    # 4. Export writes unchanged single-up <stem>.cf2 PLUS <stem>-layout.cf2 and <stem>-layout.dxf in manifest!
    exp = agent._dispatch(turn, "export_files", {"filename": "RL26-9001", "formats": ["cf2", "dxf"]}, "tc4")
    assert any(p.endswith("RL26-9001-layout.cf2") for p in exp["paths"])
    out_dir = tmp_path / "out"
    single_cf2 = out_dir / "RL26-9001.cf2"
    layout_cf2 = out_dir / "RL26-9001-layout.cf2"
    layout_dxf = out_dir / "RL26-9001-layout.dxf"
    manifest_path = out_dir / "RL26-9001.dieline.json"

    assert single_cf2.is_file()
    assert layout_cf2.is_file()
    assert layout_dxf.is_file()
    assert manifest_path.is_file()

    # Single-up export matches standalone single-up CF2 byte-for-byte.
    expected_single = designs.write_cf2(designs.build(params))
    assert single_cf2.read_bytes() == expected_single.encode("ascii")

    # Layout CF2 & DXF read back cleanly.
    back_cf2 = read_cf2(layout_cf2.read_text(encoding="ascii"))
    assert len(back_cf2.dieline.segments) > len(designs.build(params).segments)
    back_dxf, _ = read_dxf(layout_dxf.read_text(encoding="ascii"), "in", strict=True)
    assert len(back_dxf.segments) > 0

    # Manifest includes sheet_layouts with hashes, and verify_set confirms complete.
    record = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert len(record["sheet_layouts"]) == 1
    assert len(record["sheet_layouts"][0]["files"]) == 2
    status, notes = exports.verify_set(record)
    assert status == "complete", notes

    # Tampering with layout CF2 is caught by verify_set.
    layout_cf2.write_text(layout_cf2.read_text(encoding="ascii") + "\r\n", encoding="ascii")
    status2, notes2 = exports.verify_set(record)
    assert status2 == "incomplete"
    assert any("RL26-9001-layout.cf2" in n for n in notes2)

    # Reopening job restores sheet_layouts.
    reopened = exports.open_job(record, mode="regenerate")
    assert len(reopened.get("sheet_layouts", [])) == 1
    assert reopened["sheet_layouts"][0]["ups"] == chosen["layout"]["ups"]


def test_rpc_card_click_compute_and_remove(tmp_path: Path):
    import io

    settings = SettingsStore(tmp_path / "settings.json")
    srv = Server(io.StringIO(), settings)
    params, _ = _rsc(8, 6, 4)
    d1 = srv.methods["design.replace"]({"session_id": "ui", "params": params.model_dump()})
    comp = srv.methods["sheet_layout.compute"]({"session_id": "ui", "press": "Bausse 44 x 33"})
    assert len(comp["candidates"]) >= 1
    cid = comp["candidates"][0]["id"]
    d2 = srv.methods["sheet_layout.choose"]({"session_id": "ui", "candidate_id": cid})
    assert d2["revision"] == d1["revision"] + 1
    assert len(d2["sheet_layouts"]) == 1
    lid = d2["sheet_layouts"][0]["id"]

    # Expired candidate refused after design changed.
    with pytest.raises(ValueError, match="expired"):
        srv.methods["sheet_layout.choose"]({"session_id": "ui", "candidate_id": cid})

    d3 = srv.methods["sheet_layout.remove"]({"session_id": "ui", "layout_id": lid})
    assert "sheet_layouts" not in d3


def test_removed_part_marks_layout_stale():
    store = DesignStore()
    p1, _ = _rsc(8, 6, 4)
    p2, _ = _rsc(10, 8, 6)
    s0 = new_design(p1)
    from dieline_engine.designstore import add_part

    s1 = add_part(s0, p2, label="box2")
    d2 = designs.build(p2)
    cands = sheet_layout.compute_candidates([("p2", d2)], press="Flatbed 60 x 46")
    spec = {**cands[0][0].spec, "id": "sl_test"}
    s2 = set_sheet_layout(s1, spec)
    s3 = remove_part(s2, "p2")
    payload = store.payload(s3)
    assert any(c["status"] == "stale" and "sl_test" in c["id"] for c in payload["design_checks"])
    assert payload["overall"] == "fail"


def test_tiny_part_on_jumbo_press_is_bounded_and_fast():
    import time

    tiny = _rect_part(2.0, 2.0)
    t0 = time.monotonic()
    cands = sheet_layout.compute_candidates([("p1", tiny)], press="Jumbo 66 x 190")
    elapsed = time.monotonic() - t0
    assert cands
    assert elapsed < 5.0, f"tiny part on Jumbo took too long: {elapsed:.2f}s"
    for built, summ in cands:
        assert summ["ups"] <= sheet_layout.DEFAULT_MAX_UPS
        assert (
            summ["rows"] * summ["cols"] <= sheet_layout.DEFAULT_MAX_UPS or summ["ups"] <= sheet_layout.DEFAULT_MAX_UPS
        )
        assert len(summ["placements"]) == summ["ups"]
        assert validate(built.dieline).ok

    # Mixed tiny parts on the largest press also stay bounded and include every part.
    tiny2 = _rect_part(2.5, 2.0)
    t1 = time.monotonic()
    mixed = sheet_layout.compute_candidates([("p1", tiny), ("p2", tiny2)], press="Jumbo 66 x 190")
    elapsed_m = time.monotonic() - t1
    assert mixed
    assert elapsed_m < 5.0, f"mixed tiny parts on Jumbo took too long: {elapsed_m:.2f}s"
    for built, summ in mixed:
        assert summ["ups"] <= sheet_layout.DEFAULT_MAX_UPS
        assert {p["part_id"] for p in summ["placements"]} == {"p1", "p2"}
        assert validate(built.dieline).ok


def test_committed_layout_built_once_per_payload_and_cached(monkeypatch: pytest.MonkeyPatch):
    store = DesignStore()
    p1, d1 = _rsc(8, 6, 4)
    cands = sheet_layout.compute_candidates([("p1", d1)], press="Flatbed 60 x 46")
    spec = {**cands[0][0].spec, "id": "sl_cache"}
    state = set_sheet_layout(new_design(p1), spec)

    calls = 0
    orig = sheet_layout.rebuild_layout

    def counting_rebuild(sp, parts):
        nonlocal calls
        calls += 1
        return orig(sp, parts)

    monkeypatch.setattr(sheet_layout, "rebuild_layout", counting_rebuild)

    # One payload() call must build the layout at most once (not once for checks and once for payload).
    p_first = store.payload(state)
    assert calls == 1
    assert len(p_first["sheet_layouts"]) == 1

    # Repeated payload() and check_exportable() with unchanged part params hit the cache.
    store.payload(state)
    store.check_exportable(state)
    assert calls == 1

    # Resizing the part invalidates the cache and rebuilds once.
    from dieline_engine.designstore import update_part

    p1_resized, _ = _rsc(9, 6, 4)
    state2 = update_part(state, "p1", p1_resized)
    store.payload(state2)
    assert calls == 2


def test_can_share_cut_arc_and_non_cut_checks_are_symmetric():
    # Part A: plain 4x4 square at [0..4] x [0..4].
    poly_a = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
    segs_a = [
        Line((0.0, 0.0), (4.0, 0.0), LineType.CUT, "outline"),
        Line((4.0, 0.0), (4.0, 4.0), LineType.CUT, "outline"),
        Line((4.0, 4.0), (0.0, 4.0), LineType.CUT, "outline"),
        Line((0.0, 4.0), (0.0, 0.0), LineType.CUT, "outline"),
    ]
    # Part B: 4x4 square at [4..8] x [0..4] with a tangent arc (CW from bottom to top -> passes through (4, 2)).
    poly_b = [(4.0, 0.0), (8.0, 0.0), (8.0, 4.0), (4.0, 4.0)]
    segs_b = [
        Line((4.0, 0.0), (8.0, 0.0), LineType.CUT, "outline"),
        Line((8.0, 0.0), (8.0, 4.0), LineType.CUT, "outline"),
        Line((8.0, 4.0), (4.0, 4.0), LineType.CUT, "outline"),
        Line((4.0, 4.0), (4.0, 0.0), LineType.CUT, "outline"),
        Arc((4.5, 1.5), (4.5, 2.5), (4.5, 2.0), True, LineType.CUT, False, "hole"),
    ]
    # Both orders (A, B) and (B, A) must refuse because the arc touches the shared edge x=4.
    assert sheet_layout._can_share_cut(segs_a, segs_b, poly_a, poly_b)[0] is False
    assert sheet_layout._can_share_cut(segs_b, segs_a, poly_b, poly_a)[0] is False

    # Collinear crease along the shared edge is also refused symmetrically.
    segs_b_crease = segs_b[:-1] + [Line((4.0, 0.5), (4.0, 3.5), LineType.CREASE, "crease")]
    assert sheet_layout._can_share_cut(segs_a, segs_b_crease, poly_a, poly_b)[0] is False
    assert sheet_layout._can_share_cut(segs_b_crease, segs_a, poly_b, poly_a)[0] is False


def test_design_from_parts_validates_sheet_layouts_and_set_replaces_unordered():
    p1, _ = _rsc(8, 6, 4)
    p2, _ = _rsc(10, 8, 6)
    raw_parts = [{"part_id": "p1", "label": "box1", "params": p1, "quantity": 1}]

    # Missing required placement keys must raise ValueError cleanly (never KeyError).
    with pytest.raises(ValueError, match="missing required field"):
        design_from_parts(
            raw_parts,
            sheet_layouts=[
                {
                    "id": "sl_bad",
                    "part_ids": ["p1"],
                    "sheet_in": {"width": 40, "height": 30},
                    "placements": [{"part_id": "p1"}],
                }
            ],
        )

    # Missing sheet_in raises ValueError cleanly.
    with pytest.raises(ValueError, match="sheet_in"):
        design_from_parts(
            raw_parts,
            sheet_layouts=[
                {
                    "id": "sl_nosheet",
                    "part_ids": ["p1"],
                    "placements": [
                        {
                            "index": 0,
                            "part_id": "p1",
                            "x": 1.0,
                            "y": 1.0,
                            "rotation_deg": 0,
                            "width_in": 10.0,
                            "height_in": 10.0,
                        }
                    ],
                }
            ],
        )

    # set_sheet_layout treats part_ids as a set: ["p2", "p1"] replaces ["p1", "p2"].
    s = add_part(new_design(p1), p2, label="box2")
    base_placements = [
        {"index": 0, "part_id": "p1", "x": 1.0, "y": 1.0, "rotation_deg": 0, "width_in": 10.0, "height_in": 10.0},
        {"index": 1, "part_id": "p2", "x": 12.0, "y": 1.0, "rotation_deg": 0, "width_in": 10.0, "height_in": 10.0},
    ]
    s1 = set_sheet_layout(
        s,
        {
            "id": "sl_a",
            "part_ids": ["p1", "p2"],
            "sheet_in": {"width": 40.0, "height": 30.0},
            "placements": base_placements,
        },
    )
    s2 = set_sheet_layout(
        s1,
        {
            "id": "sl_b",
            "part_ids": ["p2", "p1"],
            "sheet_in": {"width": 40.0, "height": 30.0},
            "placements": base_placements,
        },
    )
    assert len(s2.sheet_layouts) == 1
    assert s2.sheet_layouts[0]["id"] == "sl_b"


def test_sheet_layouts_across_all_part_types_and_unconfirmed_rule_blocking(tmp_path: Path):
    from dieline_engine import rules
    from dieline_engine.builder import BuilderParams
    from dieline_engine.designstore import with_features, with_overrides
    from dieline_engine.exports import ExportPart

    # 1. New slotted & telescope standards (PR #5)
    for style in ("reg-taped", "rsc-gs-nx", "reg-gli-ext-2pc", "tel-body-side-sl", "tel-lid-side-sl"):
        p = BoxParams(style=style, length=8, width=6, depth=4, units="in", board="32 B KR")
        d = designs.build(p)
        cands = sheet_layout.compute_candidates([("p1", d)], press="Flatbed 60 x 46", max_ups=4)
        assert cands, f"expected layout candidates for {style}"
        assert validate(cands[0][0].dieline).ok

    # 2. Overridden standard (PR #6): U-cut + tapered flap
    base = BoxParams(style="reg-glio-nx", length=8, width=6, depth=4, units="in", board="32 B KR")
    ov_params, _ = with_overrides(
        base,
        [
            {"kind": "cut_down", "face": "P2", "remaining_height": 2.5, "mode": "u_cut", "shoulder": 1.5},
            {"kind": "flap_profile", "face": "top_flap_P3", "profile": "tapered", "angle_deg": 15},
        ],
    )
    d_ov = designs.build(ov_params)
    cands_ov = sheet_layout.compute_candidates([("p1", d_ov)], press="Flatbed 60 x 46", max_ups=4)
    assert cands_ov
    assert validate(cands_ov[0][0].dieline).ok

    # 3. Panel-builder parts (PR #7): pad, 5pw, and horizontal-flute builder part
    bp_pad = BuilderParams(preset={"id": "pad", "params": {"L": 10, "W": 8}}, board="32 B KR")
    d_pad = designs.build(bp_pad)
    cands_pad = sheet_layout.compute_candidates([("p1", d_pad)], press="Flatbed 60 x 46", max_ups=6)
    assert cands_pad
    assert cands_pad[0][1]["common_line"] is True
    assert validate(cands_pad[0][0].dieline).ok

    bp_5pw = BuilderParams(preset={"id": "5pw", "params": {"L": 10, "W": 6, "D": 2}}, board="32 B KR")
    d_5pw = designs.build(bp_5pw)
    cands_5pw = sheet_layout.compute_candidates([("p1", d_5pw)], press="Pioneer 120 x 100", max_ups=4)
    assert cands_5pw
    assert validate(cands_5pw[0][0].dieline).ok

    # Horizontal-flute builder part MUST rotate 90/270 onto a sheet_flute="y" board!
    bp_horiz = BuilderParams(
        board="32 B KR",
        structure={
            "units": "in",
            "flute": "x",
            "dims": {"L": 8, "W": 6, "D": 2},
            "root": {"name": "base", "w": "L", "h": "W", "dims": "inside"},
            "attach": [
                {
                    "to": "base",
                    "edge": "front",
                    "name": "lip",
                    "kind": "panel",
                    "depth": "D",
                    "fold": "reverse_crease",
                    "angle": 90,
                }
            ],
        },
    )
    d_horiz = designs.build(bp_horiz)
    assert sheet_layout.part_flute_axis(d_horiz) == "x"
    cands_horiz = sheet_layout.compute_candidates([("p1", d_horiz)], press="Flatbed 60 x 46", max_ups=4)
    assert cands_horiz
    for p_up in cands_horiz[0][1]["placements"]:
        assert p_up["rotation_deg"] in (90, 270)
    assert validate(cands_horiz[0][0].dieline).ok

    # 4. Unconfirmed rules (reverse crease on builder part, perforation on RSC, 3pt pointage)
    #    MUST block multi-up CF2 and DXF exports while allowing PDF spec sheet export.
    rev_spec = {**cands_horiz[0][0].spec, "id": "sl_rev"}
    out_dir = tmp_path / "blocked_out"
    plan_rev = exports.plan(
        [ExportPart("p1", "rev_part", bp_horiz)],
        out_dir,
        "REV-BLOCK",
        ["cf2", "dxf", "pdf"],
        None,
        sheet_layouts=[rev_spec],
    )
    assert plan_rev["formats"]["cf2"]["ready"] is False
    assert plan_rev["formats"]["dxf"]["ready"] is False
    assert plan_rev["formats"]["pdf"]["ready"] is True
    with pytest.raises(designs.TargetBlocked):
        exports.export_design(
            [ExportPart("p1", "rev_part", bp_horiz)], out_dir, "REV-BLOCK", ["cf2"], sheet_layouts=[rev_spec]
        )
    with pytest.raises(designs.TargetBlocked):
        exports.export_design(
            [ExportPart("p1", "rev_part", bp_horiz)], out_dir, "REV-BLOCK", ["dxf"], sheet_layouts=[rev_spec]
        )

    perf_params, _ = with_features(
        base,
        [
            {
                "kind": "perforation",
                "route": {"faces": ["P2"], "direction": "horizontal", "at": {"from": "bottom_score", "distance": 2}},
            }
        ],
    )
    d_perf = designs.build(perf_params)
    cands_perf = sheet_layout.compute_candidates([("p1", d_perf)], press="Flatbed 60 x 46", max_ups=2)
    perf_spec = {**cands_perf[0][0].spec, "id": "sl_perf"}
    with pytest.raises(designs.TargetBlocked):
        exports.export_design(
            [ExportPart("p1", "perf_box", perf_params)], out_dir, "PERF-BLOCK", ["cf2"], sheet_layouts=[perf_spec]
        )
    with pytest.raises(designs.TargetBlocked):
        exports.export_design(
            [ExportPart("p1", "perf_box", perf_params)], out_dir, "PERF-BLOCK", ["dxf"], sheet_layouts=[perf_spec]
        )

    # Non-2pt part pointage preserved on composed multi-up dieline also blocks CF2.
    heavy = _rect_part(8.0, 6.0)
    heavy.meta["pointage"] = 3.0
    cands_heavy = sheet_layout.compute_candidates([("p1", heavy)], press="Flatbed 60 x 46", max_ups=2)
    assert rules.blocks(cands_heavy[0][0].dieline, "cf2")
