# Import and cut fixture checklist

The fixture proves which codes ArtiosCAD and the AOLCUT sample table need for
the rules the app can draw but doesn't export yet: perforation, reverse crease,
partial cut (cut-score) and mixed pointage, plus round and mirrored arcs.
Until the codes are confirmed here, those exports stay blocked.

In the app, open Settings, then the import and cut test section, and click
**Write import test files**. It writes three files into the export folder's
`import-fixture` folder and shows where: `dieline-import-fixture.cf2`, `dieline-import-fixture.dxf` and this
checklist. The sheet is a
14 x 10 in cut rectangle. Positions below are the item's
centre, in inches from the sheet's lower-left corner, as seen in ArtiosCAD
after import.

| Item | What | Centre (x, y) | Written in the CF2 | Written in the DXF | Confirm |
|---|---|---|---|---|---|
| T1 | Obround hole 3 5/8 x 1 3/8 (the File_Box_1 handhole), cut 2 pt | 2.5, 8 | cut (code 1) lines and two half-round arcs | colour 1 lines and arcs | a closed hole with round ends, the right size, no gaps at the joins |
| T2 | Circle 1 1/2 dia, cut 2 pt | 6, 8 | two half arcs (a full circle as CF2 carries it) | one CIRCLE, colour 1 | one round hole, 1 1/2 across |
| T3 | D-shape, round side to the RIGHT (arc counter-clockwise) | 8.875, 8 | a line and a counter-clockwise arc | a line and an ARC, colour 1 | the round side faces right, as drawn here |
| T4 | D-shape, round side to the LEFT (its mirror: arc clockwise) | 12.125, 8 | a line and a clockwise arc | a line and an ARC, colour 1 | the round side faces left; if it faces right, the CF2 arc direction flag is read the other way |
| T5 | Perforation 3/16 cut / 3/16 tie, 5 in long | 3.5, 6 | one line, candidate code 3 | dashed cuts, colour 1 (3/16 on, 3/16 off) | ArtiosCAD: which line type it imported as; the table: the dashes cut through and the ties hold |
| T6 | Reverse crease, 5 in long | 10.5, 6 | code 2 (no reverse code is known yet: expect a normal crease) | left out (no table colour known) | ArtiosCAD: what it imported as; then retype it as a reverse crease and export (step 4) |
| T7 | Partial cut (cut-score), 5 in long | 3.5, 4 | one line, candidate code 4 | left out (no table colour known) | ArtiosCAD: what it imported as; the table operator: which tool and colour does a partial cut |
| T8 | Crease 2 pt, 5 in long (control) | 10.5, 4 | code 2 | colour 2 | a normal crease, as every standard has |
| T9 | Rectangle hole 2 x 1, cut 3 pt (mixed pointage) | 3.5, 2 | code 1 at 3 pt (everything else is 2 pt) | colour 1 (DXF carries no pointage) | ArtiosCAD: the hole's rule is 3 pt while the outline stays 2 pt |
| T10 | Rectangle hole 2 x 1, cut 2 pt (control) | 10.5, 2 | code 1 at 2 pt | colour 1 | a plain hole |

## 1. Import the CF2 into ArtiosCAD

1. Open `dieline-import-fixture.cf2` with the shop's CF2 import (the default tuning).
2. For each item, use Info on one of its lines and write down the line type
   and pointage ArtiosCAD shows. Check the shapes against the Confirm column.
3. T3 and T4 must be mirror images: T3's round side to the right, T4's to the
   left. If they're the same way round, stop: the arc direction flag is read the
   other way, and that must be fixed before any arc is trusted.
4. Fold nothing; this sheet is only for line types.

## 2. Retype the test lines in ArtiosCAD and export

1. Change T5 to the shop's 3/16 x 3/16 perforation rule, T6 to a reverse
   crease, T7 to a partial cut (cut-score) and T9 to a 3 pt cut. Leave
   everything else as imported. Don't move anything.
2. Export it as CF2 (the same tuning) and as the sample-table DXF (Artios DXF -
   Inch), as `dieline-import-fixture-artios.cf2` and `dieline-import-fixture-artios.dxf`.
3. In the app (Settings, import and cut test), click **Read back ArtiosCAD
   export…** and pick each file. It lists each item's codes, pointages and arc
   direction flags (CF2) or entity types, layers and colours (DXF), straight
   from ArtiosCAD's own files. A CF2 must say its units (UI or UM); any other
   unit marker is refused rather than guessed.

## 3. Cut the DXF on the sample table

1. Cut `dieline-import-fixture.dxf` (the app's) on scrap of a known board, then
   `dieline-import-fixture-artios.dxf`.
2. Check: T1-T4 and T9-T10 drop out cleanly with no nicks at the joins; T5's
   dashes cut through and its ties hold; T8 creases.
3. Ask the operator which colour or layer the table uses for a perforation, a
   partial cut and a reverse crease (if it can make one at all), and whether
   it creases from one side only.

## 4. Record the codes

In Settings, under **Confirmed codes**, enter each value with a note of where
it came from (CF2 perforation, reverse crease and partial cut codes; the 3 pt
cut's pointage; the CF2 arc flag for clockwise; the table's colours for a
perforation, reverse crease and partial cut) and click Save. Changed entries
are dated. Leave **confirmed** unticked until the sheet has both imported and
cut correctly. Recording a code doesn't unblock anything by itself: the
exporters are changed to use it in a reviewed change, and the capability table
is marked verified then.
