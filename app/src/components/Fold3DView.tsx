/**
 * The 3D fold preview (lazy-loaded with three.js, so the 2D preview never pays for it). It shows the
 * engine's fold scene (`fold.scene`, engine/src/dieline_engine/fold3d.py) for the part on screen:
 * orbit and zoom, a fold slider that runs every hinge to its target angle in the folding order,
 * board thickness, outside kraft and inside light, cut and crease edges in the 2D preview's colours,
 * and features cut through. A partition piece can show its whole set, crossed at the slots.
 * No geometry is made here: every outline, hinge and angle comes from the engine.
 */
import { PauseIcon, PlayIcon, RotateCcwIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

import { EngineError, request } from "../lib/engine";
import {
  type AssemblyPiece,
  bounds,
  type FoldFace,
  type FoldScene,
  foldTransforms,
  type Mat,
  worldBasis,
  worldPoints,
} from "../lib/fold";
import { DESIGN_CHANGED, type Design, type BoxParams } from "../lib/protocol";
import { fmtIn } from "../lib/units";
import { cn } from "../lib/utils";
import { Button } from "./ui/button";
import { Spinner } from "./ui/spinner";

const KRAFT = 0xc49a62; // the outside surface
const INSIDE = 0xf0ece2; // the inside surface
const EDGE = 0xa77d4a; // the board's cut edge (its thickness)

interface Props {
  sessionId: string;
  /** The design on screen (its id and revision say which snapshot to fold). */
  design: Design;
  /** The part on screen. */
  part: Design & { part_id?: string };
}

type Load = { key: string; scene: FoldScene | null; error: string | null };

// Scenes by design snapshot and part, so flipping between 2D and 3D doesn't refetch.
const cache = new Map<string, FoldScene>();

export default function Fold3DView({ sessionId, design, part }: Props) {
  const key =
    design.design_id !== undefined && design.revision !== undefined
      ? `${sessionId}|${design.design_id}|${design.revision}|${part.part_id ?? ""}`
      : `params|${JSON.stringify(part.params)}`;
  const [load, setLoad] = useState<Load>(() => ({ key, scene: cache.get(key) ?? null, error: null }));
  useEffect(() => {
    if (cache.has(key)) {
      setLoad({ key, scene: cache.get(key)!, error: null });
      return;
    }
    let live = true;
    setLoad({ key, scene: null, error: null });
    const params =
      design.design_id !== undefined && design.revision !== undefined
        ? { session_id: sessionId, design_id: design.design_id, revision: design.revision, part_id: part.part_id }
        : { params: part.params as BoxParams };
    request("fold.scene", params).then(
      (scene) => {
        cache.set(key, scene);
        if (cache.size > 24) cache.delete(cache.keys().next().value!);
        if (live) setLoad({ key, scene, error: null });
      },
      (err: unknown) => {
        if (!live) return;
        const text =
          err instanceof EngineError && err.code === DESIGN_CHANGED
            ? "The design changed since this was shown; the preview will update."
            : err instanceof Error
              ? err.message
              : String(err);
        setLoad({ key, scene: null, error: text });
      },
    );
    return () => {
      live = false;
    };
  }, [key]);

  if (load.key === key && load.scene) return <FoldViewer key={key} scene={load.scene} />;
  return (
    <div className="absolute inset-0 flex items-center justify-center p-6 text-center text-muted-foreground text-sm">
      {load.key === key && load.error ? (
        <span className="text-destructive-foreground">Couldn't fold this part: {load.error}</span>
      ) : (
        <span className="flex items-center gap-2">
          <Spinner /> Folding…
        </span>
      )}
    </div>
  );
}

/** The app's theme colours, from the same CSS tokens the 2D preview draws with. */
function themeColours() {
  const css = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return {
    canvas: read("--canvas", "#ffffff"),
    cut: read("--ln-cut", "#1b1e23"),
    crease: read("--ln-crease", "#1f6fe0"),
  };
}

interface Built {
  /** Each face's group, positioned by its fold transform. */
  groups: Map<string, THREE.Group>;
  root: THREE.Group;
  lines: { cut: THREE.LineBasicMaterial; crease: THREE.LineDashedMaterial };
  dispose: () => void;
}

function shapeOf(outline: [number, number][], holes: [number, number][][] = []): THREE.Shape {
  const shape = new THREE.Shape(outline.map(([x, y]) => new THREE.Vector2(x, y)));
  for (const h of holes) shape.holes.push(new THREE.Path(h.map(([x, y]) => new THREE.Vector2(x, y))));
  return shape;
}

/** One sheet of board in its flat frame: two surfaces, the cut edge between them, and its rules. */
function boardMesh(
  outline: [number, number][],
  holes: [number, number][][],
  z0: number,
  z1: number,
  top: THREE.Material,
  bottom: THREE.Material,
  side: THREE.Material,
  hidden: THREE.Material,
  edges: { a: [number, number]; b: [number, number]; kind: "cut" | "crease" }[],
  lines: Built["lines"],
  track: (o: { dispose(): void }) => void,
): THREE.Group {
  const g = new THREE.Group();
  const shape = shapeOf(outline, holes);
  const caps = new THREE.ShapeGeometry(shape);
  track(caps);
  const upper = new THREE.Mesh(caps, top);
  upper.position.z = z1;
  const lower = new THREE.Mesh(caps, bottom);
  lower.position.z = z0;
  const wall = new THREE.ExtrudeGeometry(shape, { depth: z1 - z0, bevelEnabled: false, curveSegments: 1 });
  track(wall);
  const sides = new THREE.Mesh(wall, [hidden, side]); // groups: 0 the caps (drawn above), 1 the sides
  sides.position.z = z0;
  g.add(upper, lower, sides);
  // Rules: cut edges (and hole outlines) on both surfaces, creases dashed.
  const eps = Math.max((z1 - z0) * 0.02, 1e-4);
  const seg = (kind: "cut" | "crease") => {
    const pts: number[] = [];
    const push = (a: [number, number], b: [number, number]) => {
      for (const z of [z1 + eps, z0 - eps]) pts.push(a[0], a[1], z, b[0], b[1], z);
    };
    for (const e of edges) if (e.kind === kind) push(e.a, e.b);
    if (kind === "cut") {
      if (!edges.length) outline.forEach((p, i) => push(p, outline[(i + 1) % outline.length]));
      for (const h of holes) h.forEach((p, i) => push(p, h[(i + 1) % h.length]));
    }
    if (!pts.length) return;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    track(geo);
    const l = new THREE.LineSegments(geo, kind === "cut" ? lines.cut : lines.crease);
    if (kind === "crease") l.computeLineDistances();
    g.add(l);
  };
  seg("cut");
  seg("crease");
  return g;
}

function setMatrix(o: THREE.Object3D, m: Mat): void {
  o.matrixAutoUpdate = false;
  o.matrix.set(...(m as [number, number, number, number, number, number, number, number, number, number, number, number, number, number, number, number]));
  o.matrixWorldNeedsUpdate = true;
}

function build(scene: FoldScene, assembled: boolean): Built {
  const disposables: { dispose(): void }[] = [];
  const track = (o: { dispose(): void }) => disposables.push(o);
  const colours = themeColours();
  const mat = <T extends THREE.Material>(m: T): T => (track(m), m);
  const lines = {
    cut: mat(new THREE.LineBasicMaterial({ color: colours.cut })),
    crease: mat(new THREE.LineDashedMaterial({ color: colours.crease, dashSize: 0.35, gapSize: 0.2 })),
  };
  const lambert = (color: number) =>
    mat(new THREE.MeshLambertMaterial({ color, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }));
  const kraft = lambert(KRAFT);
  const light = lambert(INSIDE);
  const edge = mat(new THREE.MeshLambertMaterial({ color: EDGE }));
  const hidden = mat(new THREE.MeshBasicMaterial({ visible: false }));
  const root = new THREE.Group();
  const groups = new Map<string, THREE.Group>();

  if (assembled && scene.assembly) {
    setMatrix(root, worldBasis(scene.assembly.up, scene.assembly.front));
    const mine = lambert(0xe0c08c);
    for (const p of scene.assembly.pieces as AssemblyPiece[]) {
      for (const m of p.transforms) {
        const g = new THREE.Group();
        setMatrix(g, m);
        const look = p.this_part ? mine : kraft;
        g.add(boardMesh(p.outline, [], p.board_z[0], p.board_z[1], look, look, edge, hidden, [], lines, track));
        root.add(g);
      }
    }
  } else {
    setMatrix(root, worldBasis(scene.up, scene.front));
    // On an inside-up drawing the drawn surface (z = 0, the upper cap) is the inside.
    const insideUp = scene.drawing_side !== "outside_up";
    const [top, bottom] = scene.two_sided ? [kraft, kraft] : insideUp ? [light, kraft] : [kraft, light];
    for (const f of scene.faces as FoldFace[]) {
      const g = new THREE.Group();
      g.add(boardMesh(f.outline, f.holes, scene.board_z[0], scene.board_z[1], top, bottom, edge, hidden, f.edges, lines, track));
      groups.set(f.id, g);
      root.add(g);
    }
  }
  return {
    groups,
    root,
    lines,
    dispose: () => disposables.forEach((d) => d.dispose()),
  };
}

function FoldViewer({ scene }: { scene: FoldScene }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const partition = scene.kind === "partition";
  const [assembled, setAssembled] = useState(partition && !!scene.assembly);
  const [t, setT] = useState(1);
  const [playing, setPlaying] = useState(false);
  const tRef = useRef(t);
  tRef.current = t;
  const ctx = useRef<{
    renderer: THREE.WebGLRenderer;
    camera: THREE.PerspectiveCamera;
    controls: OrbitControls;
    world: THREE.Scene;
    built: Built | null;
    render: () => void;
  } | null>(null);
  const [glError, setGlError] = useState<string | null>(null);

  // The renderer, camera and controls: once per viewer.
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true });
    } catch (err) {
      setGlError(err instanceof Error ? err.message : String(err));
      return;
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    host.appendChild(renderer.domElement);
    renderer.domElement.className = "block size-full outline-none";
    const camera = new THREE.PerspectiveCamera(35, 1, 0.05, 5000);
    const controls = new OrbitControls(camera, renderer.domElement);
    const world = new THREE.Scene();
    world.add(new THREE.HemisphereLight(0xffffff, 0x8a8a8a, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(0.6, 1, 0.8);
    world.add(sun);
    const back = new THREE.DirectionalLight(0xffffff, 0.5);
    back.position.set(-0.7, -0.4, -0.9);
    world.add(back);
    let frame = 0;
    const render = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        renderer.render(world, camera);
      });
    };
    controls.addEventListener("change", render);
    const resize = () => {
      const w = Math.max(host.clientWidth, 1);
      const h = Math.max(host.clientHeight, 1);
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      render();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(host);
    // Light and dark follow the OS, as the CSS tokens do.
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const retheme = () => {
      const c = themeColours();
      world.background = new THREE.Color(c.canvas);
      const b = ctx.current?.built;
      if (b) {
        b.lines.cut.color.set(c.cut);
        b.lines.crease.color.set(c.crease);
      }
      render();
    };
    media.addEventListener("change", retheme);
    ctx.current = { renderer, camera, controls, world, built: null, render };
    retheme();
    resize();
    return () => {
      cancelAnimationFrame(frame);
      media.removeEventListener("change", retheme);
      ro.disconnect();
      controls.dispose();
      ctx.current?.built?.dispose();
      renderer.dispose();
      renderer.domElement.remove();
      ctx.current = null;
    };
  }, []);

  // The model: rebuilt for a new scene or the piece/set toggle; the camera fits the flat and folded poses.
  useEffect(() => {
    const c = ctx.current;
    if (!c) return;
    c.built?.dispose();
    if (c.built) c.world.remove(c.built.root);
    const built = build(scene, assembled);
    c.built = built;
    c.world.add(built.root);
    // Framed on the folded part (the flat blank runs off to the side as it unfolds: zoom out to see it).
    const { min, max } = bounds(worldPoints(scene, 1, assembled));
    const centre = new THREE.Vector3((min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2);
    const radius = Math.max(new THREE.Vector3(max[0] - min[0], max[1] - min[1], max[2] - min[2]).length() / 2, 1);
    const dist = (radius / Math.sin(THREE.MathUtils.degToRad(c.camera.fov / 2))) * 1.15;
    c.camera.position.copy(centre).add(new THREE.Vector3(0.75, 0.6, 1).normalize().multiplyScalar(dist));
    c.camera.near = dist / 100;
    c.camera.far = dist * 10;
    c.camera.updateProjectionMatrix();
    c.controls.target.copy(centre);
    c.controls.update();
    pose(built, scene, tRef.current);
    c.render();
  }, [scene, assembled]);

  // The fold.
  useEffect(() => {
    const c = ctx.current;
    if (!c?.built) return;
    pose(c.built, scene, t);
    c.render();
  }, [scene, t]);

  // Play: run the sequence from where it is (or from flat) to assembled.
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    let at = tRef.current >= 0.999 ? 0 : tRef.current;
    const seconds = Math.max(2, scene.steps.length * 0.9);
    const tick = (now: number) => {
      at = Math.min(1, at + (now - last) / 1000 / seconds);
      last = now;
      setT(at);
      if (at < 1) raf = requestAnimationFrame(tick);
      else setPlaying(false);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, scene.steps.length]);

  const readout = useMemo(() => describe(scene), [scene]);

  return (
    <div className="absolute inset-0">
      <div ref={hostRef} className="absolute inset-0" />
      {glError && (
        <div className="absolute inset-0 flex items-center justify-center p-6 text-center text-destructive-foreground text-sm">
          3D isn't available here (WebGL couldn't start): {glError}
        </div>
      )}
      <div className="absolute top-3 left-3 max-w-[calc(100%-6rem)] rounded-lg border bg-popover/90 px-2.5 py-1.5 text-xs shadow-sm backdrop-blur-sm">
        {readout.lines.map((l, i) => (
          <div key={i} className={cn(i === 0 ? "font-medium" : "text-muted-foreground", "tabular-nums")}>
            {l}
          </div>
        ))}
      </div>
      <div className="absolute bottom-3 left-3 flex max-w-[calc(100%-1.5rem)] flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-popover/90 py-1 pr-2 pl-1 text-xs shadow-sm backdrop-blur-sm">
        {!assembled && scene.steps.length > 0 && (
          <>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label={playing ? "Pause" : "Fold up"}
              title={playing ? "Pause" : "Fold up in order"}
              onClick={() => setPlaying((p) => !p)}
            >
              {playing ? <PauseIcon /> : <PlayIcon />}
            </Button>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Flat"
              title="Back to flat"
              onClick={() => {
                setPlaying(false);
                setT(0);
              }}
            >
              <RotateCcwIcon />
            </Button>
            <label className="flex items-center gap-2">
              <span className="text-muted-foreground">Fold</span>
              <input
                type="range"
                min={0}
                max={100}
                step={1}
                value={Math.round(t * 100)}
                onChange={(e) => {
                  setPlaying(false);
                  setT(Number(e.target.value) / 100);
                }}
                className="w-32 accent-[var(--ln-crease)]"
                aria-label="Fold, percent"
              />
              <span className="w-8 text-right tabular-nums">{Math.round(t * 100)}%</span>
            </label>
          </>
        )}
        {partition && scene.assembly && (
          <div role="group" aria-label="Show" className="flex gap-1 pl-1">
            {(["piece", "set"] as const).map((k) => (
              <Button
                key={k}
                size="xs"
                variant={(k === "set") === assembled ? "secondary" : "ghost"}
                aria-pressed={(k === "set") === assembled}
                onClick={() => setAssembled(k === "set")}
              >
                {k === "set" ? "Assembled set" : "This piece"}
              </Button>
            ))}
          </div>
        )}
        <span className="flex items-center gap-1.5 text-muted-foreground">
          <span className="inline-block size-2.5 rounded-sm" style={{ background: "#c49a62" }} />
          {scene.two_sided ? "board" : "outside"}
          {!scene.two_sided && (
            <>
              <span className="ml-1.5 inline-block size-2.5 rounded-sm border" style={{ background: "#f0ece2" }} />
              inside
            </>
          )}
        </span>
      </div>
    </div>
  );
}

function pose(built: Built, scene: FoldScene, t: number): void {
  if (!built.groups.size) return;
  const mats = foldTransforms(scene, t);
  for (const [id, g] of built.groups) {
    const m = mats.get(id);
    if (m) setMatrix(g, m);
  }
}

/** The corner readout: the folded inside size the engine measured, against the request. */
function describe(scene: FoldScene): { lines: string[] } {
  const m = scene.measured;
  const board = `${scene.board} · CAL ${fmtIn(scene.caliper)} in`;
  if (scene.kind === "partition") {
    const o = m.set_outside_in;
    return {
      lines: [
        o ? `Set outside ${fmtIn(o.length)} × ${fmtIn(o.width)} × ${fmtIn(o.height)} in` : "Partition set",
        `${board} · not calibrated`,
      ],
    };
  }
  const ins = m.inside_in;
  const show = (v: number | null | undefined) => (v === null || v === undefined ? "?" : fmtIn(v));
  const lines = [`Folded inside ${show(ins?.length)} × ${show(ins?.width)} × ${show(ins?.depth)} in`];
  const req = m.requested_in;
  if (req) lines.push(`Requested ${show(req.length)} × ${show(req.width)} × ${show(req.depth)} in`);
  if (m.open?.length) lines.push(`Open ${m.open.includes("up") ? "top: depth to the open edge" : "side"}`);
  lines.push(`${board} · fold model, provisional`);
  return { lines };
}
