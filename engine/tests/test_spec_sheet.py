"""Tests for the dimensioned Spec / Approval Sheet (spec_sheet.py) and PDF manifest exports."""

from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from pypdf import PdfReader

from dieline_engine import designs, exports, partitions, spec_sheet
from dieline_engine.agent import Agent, Session, Turn
from dieline_engine.designs import BoxParams
from dieline_engine.designstore import DesignStore, new_design, with_artwork, with_features
from dieline_engine.exports import ExportPart
from dieline_engine.settings import SettingsStore


def test_fmt_frac16_conventions():
    assert spec_sheet.fmt_frac16(14.0) == '14"'
    assert spec_sheet.fmt_frac16(14.125) == '14 1/8"'
    assert spec_sheet.fmt_frac16(0.4375) == '7/16"'
    assert spec_sheet.fmt_frac16(10.5) == '10 1/2"'
    assert spec_sheet.fmt_frac16(10.25) == '10 1/4"'
    # Rounding to nearest 1/16: 10 + 1/32 rounds to 10" or 10 1/16" (Python round-to-even -> 160/16 = 10")
    assert spec_sheet.fmt_frac16(10.0625) == '10 1/16"'
    assert spec_sheet.fmt_frac16(-2.5) == '-2 1/2"'
    assert spec_sheet.fmt_frac16(300.0, "mm") == "300 mm"
    assert spec_sheet.fmt_frac16(125.4, "mm") == "125.4 mm"


def test_extract_rl_number():
    assert spec_sheet.extract_rl_number("RL26-0771") == "RL26-0771"
    assert spec_sheet.extract_rl_number("job rl26-0771 rev 2") == "RL26-0771"
    assert spec_sheet.extract_rl_number("FD26-0123_box") == "FD26-0123"
    assert spec_sheet.extract_rl_number("plain shipping box") is None


def test_spec_pdf_and_svg_structure_for_rsc_with_features_and_artwork():
    params = BoxParams(style="reg-glio-nx", length="14 1/8", width="10 1/2", depth="8 1/4", units="in", board="32 B KR")
    params, _ = with_features(
        params,
        [
            {
                "kind": "handhole",
                "placement": {
                    "on": "end_panels",
                    "x": "centred",
                    "y": {"from": "top_score", "to": "near_edge", "distance": 2},
                },
            }
        ],
    )
    params, _ = with_artwork(
        params,
        [
            {
                "kind": "sketch",
                "label": "badge",
                "width": 2,
                "sketch": {"shapes": [{"type": "circle", "cx": 50, "cy": 50, "r": 40}]},
                "placement": {"on": "P2", "x": "centred", "y": "centred"},
            }
        ],
    )
    d = designs.build(params)
    drawing = spec_sheet.build_spec_drawing(
        d,
        design_name="Shipper RL26-0771",
        part_id="p1",
        part_label="Main Carton",
        quantity=2,
        date_str="2026-12-01",
        revision=3,
    )

    # 1. PDF structure & extracted text via pypdf.PdfReader.
    pdf_bytes = spec_sheet.render_spec_pdf(drawing)
    assert pdf_bytes.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert float(page.mediabox.width) == pytest.approx(792.0)
    assert float(page.mediabox.height) == pytest.approx(612.0)
    assert reader.metadata is not None
    assert "RL26-0771" in (reader.metadata.title or "")
    assert reader.metadata.creator == "Dieline Studio"

    text = page.extract_text() or ""
    assert "Shipper RL26-0771" in text
    assert "RL26-0771" in text
    assert "Rev 3" in text
    assert "2026-12-01" in text
    assert "32 B KR" in text
    assert "REG-GLIO-NX" in text
    assert '14 1/8"' in text
    assert '10 1/2"' in text
    assert '8 1/4"' in text
    assert "Qty: 2" in text
    assert "FLUTE (Y)" in text
    assert "NOT CALIBRATED" in text
    assert "AGENT-DRAWN" in text
    assert "handhole" in text.lower()
    # Confirm vector drawing operators exist in content stream (lines + cubic arcs for handhole/circle).
    raw_stream = page.get_contents().get_data().decode("latin-1")
    assert " m " in raw_stream and " l S" in raw_stream
    assert " c " in raw_stream  # arcs emitted as cubic Beziers

    # 2. SVG structure via XML parser.
    svg = spec_sheet.render_spec_svg(drawing)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    ids = {el.attrib.get("id") for el in root.iter() if "id" in el.attrib}
    assert {"dieline", "faces", "dimensions", "flute", "specifications", "folded-view", "title-block"} <= ids
    assert "RL26-0771" in svg
    assert "NOT CALIBRATED" in svg


def test_spec_sheet_for_partition_piece():
    spec = partitions.spec_from_inputs(
        "box_cells",
        {"length": 12, "width": 8, "depth": 6, "cells_long": 3, "cells_short": 2, "board": "32 B KR"},
    )
    plan = partitions.plan_set(spec)
    pp = partitions.PartitionParams(units="in", board=plan.pieces[0].board, role=plan.pieces[0].role, set=spec)
    d = designs.build(pp)
    pdf_bytes = spec_sheet.write_spec_pdf(
        d, design_name="Divider Set", part_id="p1", part_label="long", quantity=2, revision=1
    )
    reader = PdfReader(io.BytesIO(pdf_bytes))
    text = reader.pages[0].extract_text() or ""
    assert "Slotted Partition" in text
    assert "32 B KR" in text
    assert "NOT CALIBRATED" in text
    assert "Qty: 2" in text


def test_fold_scene_auto_wires_fold3d_and_falls_back_safely():
    from dieline_engine.geometry import Dieline, LineType, Operation

    params = BoxParams(style="reg-glio-nx", length=12, width=8, depth=6, units="in", board="32 B KR")
    d = designs.build(params)

    # 1. Built part with face map automatically renders live fold3d vector polygons in PDF and SVG.
    drawing_auto = spec_sheet.build_spec_drawing(d, params=params)
    assert drawing_auto.folded is not None
    assert len(drawing_auto.folded.polys) >= 4
    svg_auto = spec_sheet.render_spec_svg(drawing_auto)
    assert "Available when 3D fold scene is attached" not in svg_auto
    root_auto = ET.fromstring(svg_auto)
    fold_g_auto = next(el for el in root_auto.iter() if el.attrib.get("id") == "folded-view")
    assert any(c.tag.endswith("path") for c in fold_g_auto)
    pdf_auto = spec_sheet.render_spec_pdf(drawing_auto)
    assert "Available when 3D fold scene is attached" not in (
        PdfReader(io.BytesIO(pdf_auto)).pages[0].extract_text() or ""
    )

    # 2. Dieline without a face map (e.g. raw CF2) safely falls back to the placeholder without error.
    raw = Dieline(name="Raw Blank", units="in", meta={"board": "32 B KR"})
    raw.add_op(Operation("outline", "outline", closed=True))
    raw.add_polyline([(0, 0), (10, 0), (10, 8), (0, 8)], LineType.CUT, closed=True, op="outline")
    svg_no_fold = spec_sheet.write_spec_svg(raw)
    assert "Available when 3D fold scene is attached" in svg_no_fold

    # 3. Explicit fold_hook override still works cleanly.
    mock_scene = {
        "panels": [
            {"name": "bottom", "vertices": [[0, 0, 0], [12, 0, 0], [12, 8, 0], [0, 8, 0]]},
            {"name": "front", "vertices": [[0, 0, 0], [12, 0, 0], [12, 0, 6], [0, 0, 6]]},
        ]
    }
    svg_with_hook = spec_sheet.write_spec_svg(raw, fold_hook=lambda _dl: mock_scene)
    assert "Available when 3D fold scene is attached" not in svg_with_hook
    root = ET.fromstring(svg_with_hook)
    fold_g = next(el for el in root.iter() if el.attrib.get("id") == "folded-view")
    assert len([c for c in fold_g if c.tag.endswith("line")]) == 8

    # 4. Also picked up from dieline.extras["fold_scene"] when attached.
    raw.extras["fold_scene"] = {
        "edges": [
            {"a": [0, 0, 0], "b": [10, 0, 0], "kind": "outer"},
            {"a": [0, 0, 0], "b": [0, 8, 0], "kind": "crease"},
        ]
    }
    pdf_with_extras = spec_sheet.write_spec_pdf(raw)
    reader = PdfReader(io.BytesIO(pdf_with_extras))
    assert "Available when 3D fold scene is attached" not in (reader.pages[0].extract_text() or "")


def test_spec_sheet_all_part_types_on_main():
    from dieline_engine.builder import BuilderParams
    from dieline_engine.designstore import with_overrides

    # 1. New slotted & telescope standards (PR #5)
    for style in ("reg-taped", "rsc-gs-nx", "reg-gli-ext-2pc", "tel-body-side-sl", "tel-lid-side-sl"):
        p = BoxParams(style=style, length=10, width=8, depth=5, units="in", board="32 B KR")
        d = designs.build(p)
        drw = spec_sheet.build_spec_drawing(d, params=p)
        assert drw.folded is not None and drw.folded.polys
        pdf = spec_sheet.render_spec_pdf(drw)
        assert pdf.startswith(b"%PDF-")

    # 2. Overridden standard (PR #6): U-cut + tapered flap documented on spec sheet
    base = BoxParams(style="reg-glio-nx", length=12, width=10, depth=8, units="in", board="32 B KR")
    ov_params, _ = with_overrides(
        base,
        [
            {"kind": "cut_down", "face": "P2", "remaining_height": 4, "mode": "u_cut", "shoulder": 2},
            {"kind": "flap_profile", "face": "top_flap_P3", "profile": "tapered", "angle_deg": 15},
        ],
    )
    d_ov = designs.build(ov_params)
    drw_ov = spec_sheet.build_spec_drawing(d_ov, params=ov_params)
    assert "(modified)" in drw_ov.style_name
    assert drw_ov.folded is not None and drw_ov.folded.polys
    ov_text = PdfReader(io.BytesIO(spec_sheet.render_spec_pdf(drw_ov))).pages[0].extract_text() or ""
    assert "modified" in ov_text.lower()

    # 3. Partition piece with PartitionParams renders assembled 3D partition set
    spec = partitions.spec_from_inputs(
        "box_cells",
        {"length": 12, "width": 8, "depth": 6, "cells_long": 3, "cells_short": 2, "board": "32 B KR"},
    )
    plan = partitions.plan_set(spec)
    pp = partitions.PartitionParams(units="in", board=plan.pieces[0].board, role=plan.pieces[0].role, set=spec)
    d_part = designs.build(pp)
    drw_part = spec_sheet.build_spec_drawing(d_part, params=pp)
    assert drw_part.folded is not None and len(drw_part.folded.polys) >= 4
    assert spec_sheet.render_spec_pdf(drw_part).startswith(b"%PDF-")

    # 4. Panel-builder parts (PR #7): pad, 5pw preset, and horizontal-flute reverse-crease part
    bp_pad = BuilderParams(preset={"id": "pad", "params": {"L": 12, "W": 8}}, board="32 B KR")
    d_pad = designs.build(bp_pad)
    drw_pad = spec_sheet.build_spec_drawing(d_pad, params=bp_pad)
    assert "Panel Builder (pad)" in drw_pad.style_name
    assert drw_pad.folded is not None and drw_pad.folded.polys

    bp_5pw = BuilderParams(preset={"id": "5pw", "params": {"L": 12, "W": 8, "D": 2}}, board="32 B KR")
    d_5pw = designs.build(bp_5pw)
    drw_5pw = spec_sheet.build_spec_drawing(d_5pw, params=bp_5pw)
    assert "5pw" in drw_5pw.style_name
    assert drw_5pw.folded is not None and drw_5pw.folded.polys
    assert spec_sheet.render_spec_pdf(drw_5pw).startswith(b"%PDF-")

    bp_rev = BuilderParams(
        board="32 B KR",
        structure={
            "units": "in",
            "flute": "x",
            "dims": {"L": 10, "W": 6, "D": 2},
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
    d_rev = designs.build(bp_rev)
    drw_rev = spec_sheet.build_spec_drawing(d_rev, params=bp_rev)
    assert drw_rev.flute_axis == "x"
    assert "reverse crease" in drw_rev.unverified_rules
    rev_text = PdfReader(io.BytesIO(spec_sheet.render_spec_pdf(drw_rev))).pages[0].extract_text() or ""
    assert "FLUTE (X)" in rev_text
    assert "UNVERIFIED FOR CF2/DXF PRODUCTION" in rev_text
    assert "reverse crease" in rev_text


def test_spec_pdf_manifest_export_and_unverified_rule_allowance(tmp_path: Path):
    params = BoxParams(style="reg-glio-nx", length=12, width=10, depth=8, units="in", board="32 B KR")
    out_dir = tmp_path / "exports"

    # 1. Single-part export writes <stem>.cf2 and <stem>-spec.pdf in manifest.
    res = exports.export(params, out_dir, filename="RL26-1234", formats=["cf2", "pdf"])
    assert any(p.endswith("RL26-1234-spec.pdf") for p in res["paths"])
    pdf_path = out_dir / "RL26-1234-spec.pdf"
    cf2_path = out_dir / "RL26-1234.cf2"
    job_path = out_dir / "RL26-1234.dieline.json"
    assert cf2_path.is_file()
    assert pdf_path.is_file()
    assert pdf_path.read_bytes().startswith(b"%PDF-")

    reader = PdfReader(str(pdf_path))
    assert "RL26-1234" in (reader.pages[0].extract_text() or "")

    record = json.loads(job_path.read_text(encoding="utf-8"))
    assert exports.verify_set(record)[0] == "complete"
    assert any(f["format"] == "pdf" and f["path"] == str(pdf_path) for f in record["parts"][0]["files"])

    # 2. Multi-part export writes <stem>-<slug>-spec.pdf per part.
    p2 = BoxParams(style="hsc-gl", length=12, width=10, depth=4, units="in", board="32 B KR")
    exports.export_design(
        [ExportPart("p1", "base", params, 1), ExportPart("p2", "lid", p2, 1)],
        out_dir,
        filename="RL26-2222",
        formats=["pdf"],
    )
    assert (out_dir / "RL26-2222-p1-spec.pdf").is_file()
    assert (out_dir / "RL26-2222-p2-spec.pdf").is_file()

    # 3. Design with an unverified perforation blocks CF2/DXF, yet PDF approval sheet is still ready & exports!
    perf_params, _ = with_features(
        params,
        [
            {
                "kind": "perforation",
                "route": {
                    "faces": ["P2"],
                    "direction": "horizontal",
                    "at": {"from": "bottom_score", "distance": 3},
                },
            }
        ],
    )
    plan_res = exports.plan([ExportPart("p1", "box", perf_params)], out_dir, "RL26-3333", ["pdf"], None)
    assert plan_res["ready"] is True
    assert plan_res["formats"]["pdf"]["ready"] is True
    assert plan_res["formats"]["cf2"]["ready"] is False
    assert plan_res["formats"]["dxf"]["ready"] is False

    exp_perf = exports.export(perf_params, out_dir, filename="RL26-3333", formats=["pdf"])
    assert Path(exp_perf["path"]).name == "RL26-3333-spec.pdf"
    assert Path(exp_perf["path"]).is_file()


def test_agent_export_files_supports_pdf(tmp_path: Path):
    settings = SettingsStore(tmp_path / "settings.json")
    settings.update({"output_dir": str(tmp_path / "out")})
    store = DesignStore()
    agent = Agent(settings, lambda _: None, store)
    params = BoxParams(style="reg-glio-nx", length=10, width=8, depth=6, units="in", board="32 B KR")
    payload = store.mutate("s1", lambda _: new_design(params), origin="form")
    agent.sessions["s1"] = Session("s1")
    turn = Turn("s1", 1, [], (payload["design_id"], payload["revision"]), payload["seq"])

    res = agent._dispatch(turn, "export_files", {"filename": "RL26-4444", "formats": ["cf2", "pdf"]}, "c1")
    names = sorted(Path(p).name for p in res["paths"])
    assert names == ["RL26-4444-spec.pdf", "RL26-4444.cf2"]


def test_spec_pdf_and_svg_warn_unverified_production_rules_near_signoff():
    from dieline_engine.geometry import Dieline, LineType, Operation
    from dieline_engine.rules import RuleSpec

    # 1. Plain 2pt cut + crease RSC has no unverified production rules.
    params = BoxParams(style="reg-glio-nx", length=12, width=10, depth=8, units="in", board="32 B KR")
    d_plain = designs.build(params)
    drawing_plain = spec_sheet.build_spec_drawing(d_plain, design_name="Plain RSC")
    assert drawing_plain.unverified_rules == []
    plain_pdf_text = PdfReader(io.BytesIO(spec_sheet.render_spec_pdf(drawing_plain))).pages[0].extract_text() or ""
    assert "CF2/DXF BLOCKED" not in plain_pdf_text
    assert "CUSTOMER APPROVAL" in plain_pdf_text

    # 2. Box with perforation feature: spec PDF and SVG explicitly list perforation as unverified for CF2/DXF.
    perf_params, _ = with_features(
        params,
        [
            {
                "kind": "perforation",
                "route": {
                    "faces": ["P2"],
                    "direction": "horizontal",
                    "at": {"from": "bottom_score", "distance": 3},
                },
            }
        ],
    )
    d_perf = designs.build(perf_params)
    drawing_perf = spec_sheet.build_spec_drawing(d_perf, design_name="Perf Box")
    assert "perforation" in drawing_perf.unverified_rules
    perf_pdf_text = PdfReader(io.BytesIO(spec_sheet.render_spec_pdf(drawing_perf))).pages[0].extract_text() or ""
    assert "UNVERIFIED FOR CF2/DXF PRODUCTION" in perf_pdf_text
    assert "perforation" in perf_pdf_text.lower()
    assert "APPROVAL (CF2/DXF BLOCKED)" in perf_pdf_text

    perf_svg = spec_sheet.render_spec_svg(drawing_perf)
    assert "UNVERIFIED FOR CF2/DXF PRODUCTION" in perf_svg
    assert "perforation" in perf_svg.lower()
    assert "APPROVAL (CF2/DXF BLOCKED)" in perf_svg

    # 3. Reverse crease, cut-score (partial cut), and 3pt mixed pointage are all named on the spec sheet.
    d_mixed = Dieline(name="Mixed Rules", units="in", meta={"style": "custom", "board": "32 B KR", "calibrated": False})
    d_mixed.add_op(Operation("outline", "outline", closed=True, rule=RuleSpec("cut", pointage=2.0)))
    d_mixed.add_op(Operation("rev", "crease", rule=RuleSpec("crease", pointage=2.0, side="reverse")))
    d_mixed.add_op(Operation("pscore", "cut_score", rule=RuleSpec("cut_score", pointage=2.0)))
    d_mixed.add_op(Operation("heavy", "cut", rule=RuleSpec("cut", pointage=3.0)))
    d_mixed.add_polyline([(0, 0), (10, 0), (10, 8), (0, 8)], LineType.CUT, closed=True, op="outline")
    d_mixed.add_line((2, 0), (2, 8), LineType.CREASE, op="rev")
    d_mixed.add_line((5, 0), (5, 8), LineType.SCORE, op="pscore")
    d_mixed.add_line((7, 1), (7, 7), LineType.CUT, op="heavy")
    drawing_mixed = spec_sheet.build_spec_drawing(d_mixed)
    assert "reverse crease" in drawing_mixed.unverified_rules
    assert "cut-score" in drawing_mixed.unverified_rules
    assert "3 pt cut" in drawing_mixed.unverified_rules
    assert any("mixed pointage" in r for r in drawing_mixed.unverified_rules)
    mixed_pdf_text = PdfReader(io.BytesIO(spec_sheet.render_spec_pdf(drawing_mixed))).pages[0].extract_text() or ""
    assert "reverse crease" in mixed_pdf_text
    assert "cut-score" in mixed_pdf_text
    assert "APPROVAL (CF2/DXF BLOCKED)" in mixed_pdf_text
