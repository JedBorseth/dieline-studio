"""The import and cut fixture (docs/IMPORT-FIXTURE.md): what it writes, reading ArtiosCAD's files
back, recording confirmed codes, and that nothing it records unblocks an export."""

from pathlib import Path

import pytest

from dieline_engine import fixture, rules
from dieline_engine.cf2 import read_cf2, write_cf2
from dieline_engine.dxf import read_dxf
from dieline_engine.geometry import Arc
from dieline_engine.geometry import LineType as T
from dieline_engine.settings import SettingsStore
from dieline_engine.topology import validate

DOC = Path(__file__).resolve().parents[2] / "docs" / "IMPORT-FIXTURE.md"


def test_the_sheet_covers_every_rule_to_confirm_and_is_valid():
    d = fixture.build()
    assert validate(d).ok
    kinds = {(rules.rule_of(d, s).kind, rules.rule_of(d, s).side, rules.rule_of(d, s).pointage) for s in d.segments}
    assert ("perforation", "normal", 2.0) in kinds and ("crease", "reverse", 2.0) in kinds
    assert ("cut_score", "normal", 2.0) in kinds and ("cut", "normal", 3.0) in kinds
    arcs = [s for s in d.segments if isinstance(s, Arc)]
    assert any(a.full_circle for a in arcs)
    t3 = next(a for a in arcs if a.op == "T3")
    t4 = next(a for a in arcs if a.op == "T4")
    assert t3.clockwise != t4.clockwise  # mirror images: the CF2 direction flag shows
    # Every item's lines fall inside the box the read-back matches it by.
    for it in fixture.ITEMS:
        for s in (s for s in d.segments if s.op == it.id):
            assert fixture._item_at(s.start) == it.id and fixture._item_at(s.end) == it.id


def test_its_rules_stay_blocked_for_export():
    d = fixture.build()
    ready = rules.readiness(d)
    assert not ready["cf2"]["ready"] and not ready["dxf"]["ready"]
    assert any("mixed pointage" in b for b in ready["cf2"]["blocking"])


def test_write_puts_the_cf2_dxf_and_checklist_in_the_folder(tmp_path):
    out = fixture.write(tmp_path / "import-fixture")
    files = {k: Path(v) for k, v in out["files"].items()}
    assert all(p.is_file() for p in files.values())
    cf2 = files["cf2"].read_text(encoding="utf-8")
    back = read_cf2(cf2)
    assert {3, 4} <= set(back.raw_codes) and ",3,1," in cf2  # candidate codes and the 3 pt cut
    dxf, _ = read_dxf(files["dxf"].read_text(encoding="utf-8"), "in", strict=True)
    assert {s.type for s in dxf.segments} <= {T.CUT, T.CREASE}  # the table copy only has known colours
    assert len([s for s in dxf.segments if 5.9 < s.start[1] < 6.1 and s.start[0] < 7]) > 10  # perf as dashes
    assert files["checklist"].read_text(encoding="utf-8") == fixture.checklist()


def test_the_docs_checklist_is_the_one_the_app_writes():
    assert DOC.read_text(encoding="utf-8") == fixture.checklist()


def test_read_back_lists_each_items_codes_from_an_exported_file(tmp_path):
    d = fixture.build()
    rep = fixture.read_back_cf2(write_cf2(d))
    items = rep["items"]
    assert rep["unmatched_records"] == 4  # the outline
    assert items["T5"]["codes"] == ["3"] and items["T7"]["codes"] == ["4"]
    assert items["T9"]["pointages"] == ["3"] and items["T10"]["pointages"] == ["2"]
    assert items["T3"]["arc_flags"] != items["T4"]["arc_flags"]
    assert items["T2"]["arcs"] == 2  # a full circle as two halves
    # ArtiosCAD may write millimetres and move the origin; positions are read from the sheet's corner.
    mm = "\r\n".join(
        ["$BOF", "V2", "MAIN,x", "UM"]
        + [
            f"L,2,1,0,{100 + x * 25.4},{50 + y * 25.4},{100 + x2 * 25.4},{50 + y2 * 25.4},0,0"
            for x, y, x2, y2 in ((0, 0, 14, 0), (1, 6, 6, 6))
        ]
        + ["END", "$EOF"]
    )
    assert fixture.read_back_cf2(mm)["items"]["T5"]["codes"] == ["1"]
    with pytest.raises(ValueError, match="unrecognised CF2 unit marker 'UF'"):
        fixture.read_back_cf2(mm.replace("UM", "UF"))
    with pytest.raises(ValueError, match="before any unit marker"):
        fixture.read_back_cf2(mm.replace("UM\r\n", ""))
    p = tmp_path / "a.dxf"
    fixture.write(tmp_path)
    dx = fixture.read_back(tmp_path / f"{fixture.NAME}.dxf")
    assert dx["items"]["T8"]["colours"] == ["2"] and "CIRCLE" in dx["items"]["T2"]["entities"]
    with pytest.raises(ValueError):
        p.write_text("nothing")
        fixture.read_back(p)


def test_codes_are_recorded_unverified_by_default_and_checked(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.update({"rule_codes": {"cf2.perforation": {"code": 3, "date": "2026-12-01", "note": "from the fixture"}}})
    assert st.settings.rule_codes["cf2.perforation"]["verified"] is False
    assert SettingsStore(tmp_path / "s.json").settings.rule_codes["cf2.perforation"]["code"] == 3
    with pytest.raises(ValueError, match="no entry"):
        st.update({"rule_codes": {"cf2.glue": {"code": 9}}})
    with pytest.raises(ValueError, match="whole number"):
        st.update({"rule_codes": {"cf2.partial_cut": {"code": "4"}}})
    # Recording a code changes nothing about what exports.
    st.update({"rule_codes": {"cf2.perforation": {"code": 3, "verified": True}}})
    assert not rules.readiness(fixture.build())["cf2"]["ready"]


def test_the_rpc_writes_the_fixture_into_the_export_folder(tmp_path):
    import io

    from dieline_engine.rpc import Server

    st = SettingsStore(tmp_path / "s.json")
    st.update({"output_dir": str(tmp_path / "out")})
    srv = Server(io.StringIO(), st)
    out = srv.methods["fixture.write"]({})
    assert Path(out["files"]["cf2"]).parent == tmp_path / "out" / "import-fixture"
    rep = srv.methods["fixture.read_back"]({"path": out["files"]["cf2"]})
    assert rep["items"]["T1"]["arcs"] == 2
    # The app's file picker sends the text and name, not a path.
    text = Path(out["files"]["dxf"]).read_text(encoding="utf-8")
    rep = srv.methods["fixture.read_back"]({"text": text, "name": "fixture-artios.DXF"})
    assert rep["format"] == "dxf" and rep["items"]["T8"]["colours"] == ["2"]
