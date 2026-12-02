# Plan

## Principle

**Agents choose parameters; a deterministic engine draws geometry.** An agent never writes coordinates. It calls tools like `create_box(style, dims, board)`, and the engine produces the dieline. Checks verify every result.

## Architecture

1. **Style library:** box styles written as code (start with the RSC/FEFCO 0201 shipping box, then a tuck-end carton and a mailer), each with board-allowance rules.
2. **Board table:** caliper and flute for each board grade.
3. **Geometry model:** an internal representation of lines and arcs with line types. CF2 and DXF are just ways of writing it out.
4. **Checks**, easiest to hardest:
   - Geometry: closed outline, no duplicate or overlapping lines, valid line types.
   - Manufacturing: glue flap width, minimum panel sizes, flute direction, blank fits the sheet or press.
   - Fold simulation: fold along the creases in 3D; panels close, flaps don't collide, inside dimensions within tolerance.
   - Comparison with ArtiosCAD: the same style built in ArtiosCAD and exported, scorelines compared.
5. **Exporters:** CF2 (main), DXF (ezdxf, one layer per line type), a preview image.
6. **Agent interface:** an MCP server or tool API (`create_box`, `validate`, `preview`, `export_cf2`). An optional plain form drives the same engine without AI.

## Milestones

1. **RSC generator plus CF2 writer.** One style, with board allowances.
2. **Geometry and manufacturing checks.**
3. **Import test on the ArtiosCAD workstation.** Check that line types come through and 3D folding works. This is the cheap test of the whole approach.
4. **Calibrate against ArtiosCAD's RSC** using exported scoreline data.
5. Then add the agent tools, fold simulation, more styles, DXF export and previews.

**Progress (2026-11-25):** the Windows desktop app is scaffolded (see [ARCHITECTURE.md](ARCHITECTURE.md)). Milestone 1 is in place with placeholder allowances; milestone 2 has the geometry checks and first manufacturing checks. The agent tools and CF2 preview from milestone 5 came early so the whole pipeline can be exercised. Milestones 3 and 4 (ArtiosCAD import test and calibration) are next.

**Progress (2026-11-25, later):** the engine now replicates R&L's own ServerLib standards (REG-GLIO-NX, HSC_GL, Tube_Glued) in inches with their board codes. It also writes the sample table's DXF format. The formulas reproduce two real R&L blanks to the 1/10,000". Research and evidence: `.local/ARTIOS-WORKFLOW.md` (private). Next: the import test (milestone 3), confirming board values from the board library, then 5PW, die-cut trays and the wing-lock mailers.

**Progress (2026-11-26):** phase 2 of the design system is built: handholes, hand flaps, vents, windows, extra scores, notches, perforations and tear strips on the four standards, placed from named faces and checked, with the agent's `set_features` tool and the features list in the preview. Perforations, reverse creases and cut-scores draw but block CF2 and DXF exports until the import and cut fixture (DESIGN-SYSTEM.md phase 2) verifies their codes.

**Next (2026-11-25):** custom designs: features (handholes, hand flaps, vents, perfs, tear strips, scores, notches), slotted partitions, a panel builder for one-offs, and cut-out artwork. Spec and phases: [DESIGN-SYSTEM.md](DESIGN-SYSTEM.md).

**Progress (2026-11-26):** design-system phase 3 is built: slotted partition sets from four input modes (box and cells, cell sizes, pieces, or a product count with layout cards), their checks, fit links and stacks, and part tabs with design-level checks. Every partition is flagged "not calibrated" until real R&L sets are compared.

**Progress (2026-11-26):** design-system phase 4 is built: artwork from the shape library, stencil and stroke lettering, the agent's sketch and approved SVG/DXF imports, fitted with arcs; islands with bridges, stencil, partial cut or drop-out; aggregated tooling checks; and suspicious-artwork flags only the designer can acknowledge. The phase-5 panel builder is next.

**Progress (2026-12-01):** a 3D fold preview: the preview's 3D view folds the part on screen from its face map (three.js, lazy-loaded), with a fold slider in folding order, board thickness, kraft outside and light inside, holes cut through, partitions' assembled sets, and the folded inside size the fold model measures. The agent can look at the same with `view_design(view: "folded")`. Hinges now carry a fold sign and target angle for the panel builder to fill. Visualisation only; the builder's fold model owns collision checks.

**Progress (2026-12-01):** added the remaining slotted-family R&L ServerLib standards (`Reg_Taped`, `RSC-GS-NX`, `Reg_Gli_Ext_2pc` as a quantity-2 half-blank, `Tel_Body_Side_Sl` and `Tel_Lid_Side_SL`) with face maps, checks and catalog/form support, plus the `create_telescope` pair convenience (sizing lid inside = body outside + clearance in a `telescoping` group with a fit link and fit check). All remain flagged "not calibrated" until confirmed by ArtiosCAD rebuilds.

**Progress (2026-12-02):** design-system phase 5 steps 1 and 2 are built: the panel builder core (structure parsing and refusals, a kind registry, the allowance policy with its independent fold-model check, corners, the hinge tree, layer stacks and the assembly sweep), pads and layer pads, and wraps, with `build_part` and presets. The `5pw` preset reproduces the shop's 5PW formulas; where they differ from the generic wrap rules is recorded in DESIGN-SYSTEM.md, "Builder as built". Trays (rollovers, dust flaps, lock tabs) are next.

**Progress (2026-12-02):** design-system phase 5 step 4, changes to a standard, is built: `flap_depth`, `flap_profile`, `remove_flap` and `cut_down` (straight or U-cut) on the slotted standards, through `set_overrides` and `overrides` on `create_box` / `update_part`, with the compatibility rules, glue-lug and flap checks, and features or artwork whose references an override changes going stale (ghosted, export blocked) until placed again. Phase 2's import and cut fixture is in place too (`fixture.write`, [IMPORT-FIXTURE.md](IMPORT-FIXTURE.md)); perforation, reverse crease, partial cut and mixed pointage stay blocked until the designer runs it and the confirmed codes are wired in.

**Progress (2026-12-02, later):** phase 5 step 3 is built: trays. The builder's `rollover`, `dust_flap`, `lock_tab` and `tuck_flap` kinds, engine-made lock slots and slits from the folded part, hinge connectivity after them, and the assembly sweep's lock motion. The spec's 12 × 8 × 3 rollover tray validates. Presets for the shop's DC_TRAY_2_ROLLOVERS (the gating reference), DC_TRAY_4_ROLLOVERS, Can_Style_Tray and COW reproduce their formulas; DC_TRAY_2_ROLLOVERS and COW also match real sample-table exports line for line apart from the designers' hand edits. All flagged not calibrated until an ArtiosCAD rebuild. Readings and differences: DESIGN-SYSTEM.md, "Builder as built".

**Progress (2026-12-02, later):** design-system phase 5 step 5 is built, completing phase 5 steps 1–5: `glue_flap` (inside/outside glue seams, constraint-graph and 3D landing checks, `glue_landing` keep-out zones, 45° corner-web folds) and `wing_lock` (circular cam arc + Wing Lock Small Radius detail, cavity verification and engine-placed slits from the 3D fold model, corroborated against a real MEATBOX sample-table DXF), plus all 7 shop-standard presets (`4cnr_gl`, `file_box_1`, `quadlock`, `tuck_123`, `brake_shoe_wing_locks`, `brake_shoe_tuck_top` and `meatbox_wl_df_1sl`), all flagged not calibrated until confirmed by ArtiosCAD rebuilds.

**Progress (2026-12-01):** multi-up die-board sheet layouts (`sheet_layout.py`, `layout_sheet` / `choose_sheet_layout`, Layout preview view, `<stem>-layout.cf2/.dxf` manifest export) and dimensioned spec/approval sheets (`spec_sheet.py`, pure-Python PDF via `pypdf` and SVG, 3D folded view integration, `<stem>-spec.pdf` export format in the agent and export bar) are built. Layout margins and gutters carry provisional notices until confirmed per press.

## Open questions

- ~~Which box styles does the company use most?~~ From this year's designs: REG-GLIO-NX (RSC) by far, then REG_GLI_EXT, HSC_GL, MEATBOX wing-lock, Tube_Glued, die-cut trays, 5PW.
- Confirm the CF2 units keyword and arc direction on import. (Cut = 1 and crease = 2 are confirmed by the shop's import tuning.)
- Copy the real board values (CAL, IL, OG, CRRV) for each board code from ArtiosCAD's board library.
- Find or rebuild the "export to YAML" ArtiosCAD Output, and decide on its fields.
- The die maker's and sample cutter's accepted formats (CF2 directly?).
- Ownership and licensing of the code (see the local notes).
