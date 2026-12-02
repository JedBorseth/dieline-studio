import {
  ChevronRightIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  CircleDashedIcon,
  CircleHelpIcon,
  CircleMinusIcon,
  CircleXIcon,
  CrosshairIcon,
  DownloadIcon,
  FolderOpenIcon,
  InfoIcon,
  LayoutGridIcon,
  RulerIcon,
  ScanIcon,
  SlidersHorizontalIcon,
  SquareDashedIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState } from "react";

import { type Cf2Doc, type LineKind, parseCf2 } from "../lib/cf2";
import { EngineError, request, subscribe } from "../lib/engine";
import {
  agentSketches,
  featurePaths,
  hasAgentDrawn,
  isActionable,
  type MmBox,
  onFocusFeature,
  plainStandard,
  regionToMm,
  replaceLoses,
} from "../lib/features";
import { loadString, saveString } from "../lib/prefs";
import {
  type BoxParams,
  type CheckResult,
  type CheckStatus,
  type Design,
  DESIGN_CHANGED,
  EXPORT_EXISTS,
  EXPORT_LOCK_STALE,
  type EngineInfo,
  type ExportFormat,
  type ExportPlan,
  type ExportResult,
  type FeatureInfo,
  isBuilderParams,
  isBuilderSummary,
  type OverrideInfo,
  isPartitionParams,
  isPartitionSummary,
  type JobPart,
  type SampleTable,
  type OptionValue,
  type PressInfo,
  type SheetLayout,
  type SheetLayoutCandidate,
  type StyleInfo,
} from "../lib/protocol";
import { convertLengthText, fmtExactIn, fmtIn, mmToIn, parseLength, snapInchNoise } from "../lib/units";
import type { PreviewSource } from "../lib/store";
import { cn } from "../lib/utils";
import { STATUS_BADGE } from "./ChatPanel";
import { DielineCanvas, KIND_LABELS } from "./DielineCanvas";
import { LayoutCanvas } from "./LayoutCanvas";
import { Tip } from "./Tip";
import { Alert, AlertDescription, AlertTitle } from "./ui/alert";
import { Badge } from "./ui/badge";
import { Button } from "./ui/button";
import { Checkbox } from "./ui/checkbox";
import { Collapsible, CollapsiblePanel, CollapsibleTrigger } from "./ui/collapsible";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Select, SelectItem, SelectPopup, SelectTrigger, SelectValue } from "./ui/select";
import { Spinner } from "./ui/spinner";

// The 3D fold preview and three.js load only when the designer first opens the 3D view.
const Fold3DView = lazy(() => import("./Fold3DView"));

interface Props {
  width: number;
  source: PreviewSource | null;
  info: EngineInfo | null;
  /** The chat session shown; a design made here becomes its current design too. */
  sessionId: string;
  /** The design the session on screen holds, even while the preview shows a raw file. */
  sessionDesign?: Design | null;
  /** Show a source in the preview of the session that asked (sessionId), even if another is now on screen. */
  onPreview: (source: PreviewSource, sessionId: string) => void;
}

interface Status {
  tone: "info" | "error";
  text: string;
  action?: { label: string; run: () => void };
}

const KINDS: LineKind[] = ["cut", "crease", "perforation", "score", "other"];

/** A design to show, plus a reopened job's parts (replacing the design with all of them) and a
 *  status to show with it. */
type ShowSource = Extract<PreviewSource, { kind: "design" }> & {
  job?: { parts: JobPart[]; groups: unknown[]; links: unknown[]; sheet_layouts?: unknown[] };
  status?: Status;
};

/** A sample-table set waiting beside the table's folder, for whichever job (the chat's too). */
interface Pickup {
  jobPath: string;
  txn: string;
  files: string[];
  reason?: string;
  error?: string;
  /** A failed move couldn't be undone: the designer resolves that first, so no pickup is offered. */
  blocked?: boolean;
  /** An abandoned lock in the way: the designer may break exactly this one. */
  lockId?: string;
  done?: string;
  busy?: boolean;
}

function lockId(err: unknown): string | undefined {
  const data = err instanceof EngineError ? (err.data as { lock_id?: unknown } | undefined) : undefined;
  return typeof data?.lock_id === "string" && data.lock_id ? data.lock_id : undefined;
}

interface ShowContext {
  sid: string;
  base: Design | null;
  /** Its place in the session's request order, taken when the designer acted: anything
   *  they did after it (opening a file, another Generate) wins. */
  seq: number;
}

export function PreviewPane({ width, source, info, sessionId, sessionDesign, onPreview }: Props) {
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const [visible, setVisible] = useState<Record<LineKind, boolean>>({
    cut: true,
    crease: true,
    perforation: true,
    score: true,
    other: true,
  });
  const [fitToken, setFitToken] = useState(0);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [status, setStatus] = useState<Status | null>(null);
  const [notesDismissed, setNotesDismissed] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  // 2D dieline or 3D fold preview; remembered on this machine.
  const [view, setViewState] = useState<"2d" | "3d">(() => (loadString("preview.view", "2d") === "3d" ? "3d" : "2d"));
  const setView = (v: "2d" | "3d") => {
    setViewState(v);
    saveString("preview.view", v);
  };
  const [exportOpen, setExportOpen] = useState(false);
  const [viewMode, setViewMode] = useState<"flat" | "layout">("flat");
  const [exporting, setExporting] = useState(false);
  const exportingRef = useRef(false);
  // Each session orders its own requests (show, open, refresh): a reply only lands if nothing newer
  // started in that session. Status messages belong to the session on screen.
  const seqsRef = useRef(new Map<string, number>());
  const bump = (sid: string): number => {
    const n = (seqsRef.current.get(sid) ?? 0) + 1;
    seqsRef.current.set(sid, n);
    return n;
  };
  const latest = (sid: string, n: number): boolean => seqsRef.current.get(sid) === n;
  const here = (sid: string): boolean => sid === sessionIdRef.current;
  const fileRef = useRef<HTMLInputElement>(null);

  const design = source?.kind === "design" ? source.design : null;
  // Reset back to Flat when switching to another design (or raw file) that has no sheet layouts.
  const designKey = design ? (design.design_id ?? design.id) : null;
  const hasSheetLayouts = Boolean(design?.sheet_layouts?.length);
  const prevDesignKeyRef = useRef<string | null>(designKey);
  useEffect(() => {
    if (designKey !== prevDesignKeyRef.current) {
      prevDesignKeyRef.current = designKey;
      if (!hasSheetLayouts) setViewMode("flat");
    }
  }, [designKey, hasSheetLayouts]);
  // A design with several parts shows one at a time, chosen by the tabs.
  type PartView = Design & { part_id?: string; label?: string; quantity?: number };
  const parts: PartView[] = design?.parts?.length ? design.parts : design ? [design] : [];
  // The selected part is kept by id, so removing another part doesn't move the selection.
  const [partId, setPartId] = useState<string | null>(null);
  const shown: PartView | null = parts.find((p) => p.part_id === partId) ?? parts[0] ?? null;
  const several = parts.length > 1;
  // A job opened as exported shows its parts' CF2s one at a time, by index.
  const fileParts = source?.kind === "file" ? source.parts : undefined;
  const [filePart, setFilePart] = useState(0);
  const fileShown = fileParts?.[filePart] ?? fileParts?.[0];

  // Features: hovering one in the list (or a chat link, or a check) highlights it; clicking zooms to it.
  const [hoverFeature, setHoverFeature] = useState<string | null>(null);
  const [pickedFeature, setPickedFeature] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ box: MmBox; token: number } | null>(null);
  const zoomTo = (region: readonly number[] | undefined) => {
    const box = regionToMm(region, shown?.summary.units);
    if (box) setFocus((f) => ({ box, token: (f?.token ?? 0) + 1 }));
  };
  const lit = hoverFeature ?? pickedFeature;
  const highlight = useMemo(
    () => (shown && lit ? featurePaths(shown.scene, { featureId: lit }, shown.summary.units) : []),
    [shown, lit],
  );
  const ghosts = useMemo(
    () => (shown ? featurePaths(shown.scene, { stale: true }, shown.summary.units) : []),
    [shown],
  );
  // Agent-drawn artwork: an accent colour in a dashed frame labelled "Agent-drawn sketch".
  const sketches = useMemo(() => (shown ? agentSketches(shown.scene, shown.summary.units) : undefined), [shown]);
  const agentDrawn = hasAgentDrawn(design);
  /** The designer acknowledges a suspicious-artwork flag, on exactly the design on screen. */
  const acknowledge = async (c: CheckResult): Promise<void> => {
    if (!design || !shown || !c.ack || design.design_id === undefined || design.revision === undefined) return;
    const sid = sessionId;
    try {
      const next = await request("artwork.acknowledge", {
        session_id: sid,
        design_id: design.design_id,
        revision: design.revision,
        part_id: shown.part_id ?? "p1",
        keys: [c.ack],
      });
      onPreview({ kind: "design", design: next, origin: "form" }, sid);
    } catch (err) {
      if (err instanceof EngineError && err.code === DESIGN_CHANGED) {
        void refresh(sid, err.message);
        return;
      }
      if (here(sid)) setStatus({ tone: "error", text: err instanceof Error ? err.message : String(err) });
    }
  };
  // A feature link in the chat: switch to its part, highlight it and zoom to it.
  const partsRef = useRef(parts);
  partsRef.current = parts;
  useEffect(
    () =>
      onFocusFeature(({ partId: pid, featureId }) => {
        const part = partsRef.current.find((p) => p.part_id === pid) ?? (partsRef.current.length === 1 ? partsRef.current[0] : undefined);
        if (!part) return;
        setPartId(part.part_id ?? null);
        setPickedFeature(featureId);
        const f = part.features?.find((x) => x.id === featureId);
        const box = regionToMm(f?.region, part.summary.units);
        if (box) setFocus((old) => ({ box, token: (old?.token ?? 0) + 1 }));
      }),
    [],
  );
  const selectCheck = (c: CheckResult) => {
    if (c.part_id && c.part_id !== shown?.part_id) setPartId(c.part_id);
    if (c.feature_id) setPickedFeature(c.feature_id);
    const f = c.feature_id ? shown?.features?.find((x) => x.id === c.feature_id) : undefined;
    zoomTo(c.region ?? f?.region);
  };

  // A status message (and reopen-notes dismissal) belongs to the dieline it was about;
  // a message queued for the incoming dieline is shown with it.
  // A message queued for the next dieline shown in its own session (never another's).
  const pendingStatusRef = useRef<{ sid: string; status: Status | null } | null>(null);
  useEffect(() => {
    const pending = pendingStatusRef.current;
    setStatus(pending && pending.sid === sessionIdRef.current ? pending.status : null);
    pendingStatusRef.current = null;
    setNotesDismissed(false);
    setFilePart(0);
    setHoverFeature(null);
    setPickedFeature(null);
  }, [source]);

  const parsed = useMemo((): { doc: Cf2Doc | null; error: string | null } => {
    if (!source) return { doc: null, error: null };
    try {
      return {
        doc: parseCf2(source.kind === "design" ? (shown ?? source.design).cf2 : (fileShown?.text ?? source.text)),
        error: null,
      };
    } catch (err) {
      return { doc: null, error: err instanceof Error ? err.message : String(err) };
    }
  }, [source, shown, fileShown]);
  const doc = parsed.doc;

  const title = source
    ? source.kind === "design"
      ? (shown ?? source.design).name
      : (fileShown?.name ?? source.name)
    : "Preview";
  const present = new Set(doc?.primitives.map((p) => p.type));
  // 3D needs the engine's face map, so only a design (not a raw CF2 or an as-exported job) folds.
  const can3d = source?.kind === "design" && !!shown;
  const show3d = can3d && view === "3d";

  /** Show a design made outside the chat, and make it the chat's current design too. */
  /** Show a design made outside the chat. The chat's current design is switched
   *  first and the preview only after the engine accepts it, so a chat message sent
   *  meanwhile can never act on a design the preview no longer shows. */
  /** After the engine refused a stale request: show the session's design as it is now. */
  /** seq: the place in the session's request order of the action that hit the refusal (a Save),
   *  so anything the designer did after that action wins over this refresh. */
  const refresh = async (sid: string, text: string, seq: number = bump(sid)): Promise<void> => {
    if (!latest(sid, seq)) return;
    try {
      const current = await request("design.get", { session_id: sid });
      if (!latest(sid, seq)) return;
      if (here(sid)) pendingStatusRef.current = { sid, status: { tone: "error", text } };
      if (current) onPreview({ kind: "design", design: current, origin: "agent" }, sid);
      else if (here(sid)) setStatus({ tone: "error", text });
    } catch (err) {
      if (here(sid)) setStatus({ tone: "error", text: err instanceof Error ? err.message : String(err) });
    }
  };

  /** Where a request started: its session and the design that session held then (whatever
   *  the preview showed, a raw CF2 included). Captured when the designer acts. */
  const context = (): ShowContext => ({ sid: sessionId, base: sessionDesign ?? null, seq: bump(sessionId) });

  const showDesign = async (
    next: ShowSource,
    ctx: ShowContext,
    confirmed = false,
  ): Promise<void> => {
    // Replacing anything but one plain standard part (other parts, features) loses work: ask first, and
    // only in the session it started in. If the designer has moved to another chat meanwhile, the
    // replacement is dropped.
    if (!latest(ctx.sid, ctx.seq)) return; // the designer did something newer in that session
    const loses = replaceLoses(ctx.base);
    if (!confirmed && loses && next.origin === "form") {
      if (ctx.sid !== sessionIdRef.current) return;
      setStatus({
        tone: "error",
        text: loses,
        action: { label: "Replace", run: () => void showDesign(next, { ...ctx, seq: bump(ctx.sid) }, true) },
      });
      return;
    }
    const sid = ctx.sid; // the reply goes to this session even if another is on screen by then
    const seq = ctx.seq;
    // What the designer was looking at: the engine refuses the replacement if it changed meanwhile.
    const expected =
      ctx.base?.design_id !== undefined && ctx.base.revision !== undefined
        ? { design_id: ctx.base.design_id, revision: ctx.base.revision }
        : null;
    let committed: Design;
    try {
      // The engine holds the session's design; the form and a reopened job replace it there.
      committed = await request("design.replace", {
        session_id: sid,
        ...(next.job
          ? {
              parts: next.job.parts,
              groups: next.job.groups,
              links: next.job.links,
              ...(next.job.sheet_layouts?.length ? { sheet_layouts: next.job.sheet_layouts } : {}),
            }
          : { params: next.design.params as BoxParams }),
        expected,
      });
    } catch (err) {
      if (!latest(sid, seq)) return;
      if (err instanceof EngineError && err.code === DESIGN_CHANGED) {
        await refresh(sid, "The chat changed the design while you were editing. Here it is now; Generate again to replace it.");
        return;
      }
      // Nothing was replaced: keep showing the design the engine holds.
      if (here(sid)) setStatus({ tone: "error", text: `Not replaced: ${err instanceof Error ? err.message : String(err)}` });
      return;
    }
    if (!latest(sid, seq)) return; // a newer design was chosen meanwhile, in that session
    if (here(sid)) pendingStatusRef.current = next.status ? { sid, status: next.status } : null;
    const { job: _job, status: _status, ...shownSource } = next;
    onPreview({ ...shownSource, design: committed }, sid);
  };

  const openFile = async (file: File) => {
    const ctx = context();
    const seq = ctx.seq;
    setStatus(null);
    try {
      const text = await file.text();
      if (!latest(ctx.sid, seq)) return;
      if (!file.name.toLowerCase().endsWith(".json")) {
        onPreview({ kind: "file", name: file.name, text }, ctx.sid);
        return;
      }
      // A job record written next to an export. Version 2 opens as exported (its own snapshot);
      // regenerating with today's rules is the designer's choice. Version 1 can only regenerate.
      const record = JSON.parse(text) as unknown;
      const v2 = typeof record === "object" && record !== null && (record as { version?: unknown }).version === 2;
      if (!v2) {
        await regenerate(record, ctx);
        return;
      }
      const res = await request("job.open", { record, mode: "exported" });
      if (!latest(ctx.sid, seq) || res.mode !== "exported") return;
      const first = res.parts[0];
      onPreview(
        {
          kind: "file",
          name: first.name,
          text: first.cf2,
          parts: res.parts.map((p) => ({ label: p.label, quantity: p.quantity, name: p.name, text: p.cf2 })),
          job: { record, stem: res.stem, exportedAt: res.exported_at, setStatus: res.set_status, setNotes: res.set_notes },
        },
        ctx.sid,
      );
    } catch (err) {
      if (!latest(ctx.sid, seq) || !here(ctx.sid)) return;
      setStatus({ tone: "error", text: `Couldn't open ${file.name}: ${err instanceof Error ? err.message : String(err)}` });
    }
  };

  /** Rebuild a job with today's board values and rules: it becomes the session's design, every part kept. */
  const regenerate = async (record: unknown, ctx: ShowContext): Promise<void> => {
    try {
      const res = await request("job.open", { record, mode: "regenerate" });
      if (!latest(ctx.sid, ctx.seq) || res.mode !== "regenerate") return;
      const notes = [...res.changes, ...(res.set_status === "complete" ? [] : res.set_notes)];
      await showDesign(
        {
          kind: "design",
          design: res.design,
          origin: "job",
          stem: res.stem,
          notes: notes.length ? notes : undefined,
          job: {
            parts: res.parts,
            groups: res.groups,
            links: res.links,
            sheet_layouts: res.sheet_layouts,
          },
        },
        ctx,
      );
    } catch (err) {
      if (!latest(ctx.sid, ctx.seq) || !here(ctx.sid)) return;
      setStatus({ tone: "error", text: `Couldn't regenerate: ${err instanceof Error ? err.message : String(err)}` });
    }
  };

  /** Which session's design an export (or its plan) is for: the snapshot on screen. */
  const exportTarget = (target: Design, sid: string) =>
    target.design_id !== undefined && target.revision !== undefined
      ? { session_id: sid, design_id: target.design_id, revision: target.revision }
      : { params: target.params as BoxParams };

  /** Why the shown design can't be saved from its parameters alone: the engine restarted and no longer
   *  holds it, and it has more than one part (or quantity) or design checks those parameters would skip. */
  const cantSaveFromParams = (target: Design): string | null => {
    if (target.design_id !== undefined) return null;
    const parts = target.parts ?? [];
    if (!target.design_checks?.length && parts.length <= 1 && (parts[0]?.quantity ?? 1) <= 1) return null;
    return "The engine restarted and no longer holds this design, so saving it from the first part's parameters would lose the rest. Generate it again (or reopen its job) before saving.";
  };

  const planExport = async (filename: string, formats: ExportFormat[]): Promise<ExportPlan | null> => {
    if (!design) return null;
    const refused = cantSaveFromParams(design);
    if (refused) return { ready: false, blocking: [refused], files: [], job_path: null, replaces: [], pickup: false };
    return request("export.plan", { ...exportTarget(design, sessionId), filename: filename.trim() || undefined, formats });
  };

  // Sample-table sets waiting for the designer, by job: they outlive the preview they came from.
  const [pickups, setPickups] = useState<Pickup[]>([]);
  const pickupsRef = useRef(pickups);
  pickupsRef.current = pickups;
  const addPickup = (jobPath: string, table: SampleTable) => {
    if (!table.txn) return;
    const next: Pickup = {
      jobPath,
      txn: table.txn,
      files: table.files ?? [],
      reason: table.reason,
      error: table.error,
      blocked: table.status === "blocked",
    };
    // A newer export of the same job replaces its waiting set.
    setPickups((list) => [...list.filter((p) => p.jobPath !== jobPath), next]);
  };
  const updatePickup = (p: Pickup, patch: Partial<Pickup>) =>
    setPickups((list) => list.map((q) => (q.jobPath === p.jobPath && q.txn === p.txn ? { ...q, ...patch } : q)));

  const pickup = async (p: Pickup, breakLock?: string): Promise<void> => {
    if (pickupsRef.current.find((q) => q.jobPath === p.jobPath && q.txn === p.txn)?.busy) return;
    updatePickup(p, { busy: true, error: undefined, lockId: undefined });
    try {
      const res = await request("export.pickup", { job_path: p.jobPath, txn: p.txn, break_lock: breakLock });
      updatePickup(p, { busy: false, done: `Moved into the sample table: ${res.files.map(baseName).join(", ") || "old files removed"}` });
    } catch (err) {
      updatePickup(p, {
        busy: false,
        error: `Not moved: ${err instanceof Error ? err.message : String(err)}`,
        lockId: err instanceof EngineError && err.code === EXPORT_LOCK_STALE ? lockId(err) : undefined,
      });
    }
  };

  // A chat export can leave sample-table files waiting too: the designer confirms here, whoever exported.
  // At start (and after an engine restart), finish or undo exports a crash interrupted.
  useEffect(() => {
    const recover = () =>
      void request("export.recover", {})
        .then((res) => {
          if (res.notes.length) setStatus({ tone: "info", text: res.notes.join(" ") });
        })
        .catch(() => {});
    recover();
    return subscribe((event) => {
      if (event.type === "export.pending") addPickup(event.job_path, event);
      if (event.type === "engine.ready") recover();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A Replace or Break-the-lock offer was about the folders Settings named then: not after they change.
  const folders = `${info?.settings.output_dir_resolved ?? ""}|${info?.settings.dxf_dir ?? ""}`;
  const foldersRef = useRef(folders);
  foldersRef.current = folders;
  useEffect(() => {
    setStatus((s) => (s?.action ? null : s));
  }, [folders]);

  const exportFiles = async (
    filename: string,
    formats: ExportFormat[],
    overwrite = false,
    breakLock?: string,
  ): Promise<void> => {
    const target = design;
    if (!target || exportingRef.current) return;
    const refused = cantSaveFromParams(target);
    if (refused) {
      setStatus({ tone: "error", text: refused });
      return;
    }
    const sid = sessionId; // the session this export is for
    // Its place in that session's request order, read, not taken: saving doesn't change what's shown,
    // so a design reply already on its way still lands.
    const seq = seqsRef.current.get(sid) ?? bump(sid);
    const asked = foldersRef.current; // a confirmation offered from this reply is about these folders
    exportingRef.current = true;
    setExporting(true);
    let res: ExportResult;
    try {
      res = await request("box.export", {
        ...exportTarget(target, sid),
        filename: filename.trim() || undefined,
        formats,
        overwrite,
        break_lock: breakLock,
      });
    } catch (err) {
      exportingRef.current = false;
      setExporting(false);
      if (err instanceof EngineError && err.code === DESIGN_CHANGED) {
        // Even if the new design's event got here first: say so, and show it.
        if (here(sid)) setExportOpen(false);
        await refresh(sid, err.message, seq);
        return;
      }
      if (!here(sid)) return;
      if (foldersRef.current !== asked) {
        setStatus({ tone: "error", text: "The export folders changed in Settings while saving. Nothing was saved; save again." });
        return;
      }
      if (err instanceof EngineError && err.code === EXPORT_EXISTS) {
        setStatus({
          tone: "error",
          text: err.message,
          action: { label: "Replace", run: () => void exportFiles(filename, formats, true, breakLock) },
        });
        return;
      }
      const id = err instanceof EngineError && err.code === EXPORT_LOCK_STALE ? lockId(err) : undefined;
      if (id) {
        setStatus({
          tone: "error",
          text: err instanceof Error ? err.message : String(err),
          action: { label: "Break the lock", run: () => void exportFiles(filename, formats, overwrite, id) },
        });
        return;
      }
      setStatus({ tone: "error", text: err instanceof EngineError ? err.message : String(err) });
      return;
    }
    exportingRef.current = false;
    setExporting(false);
    if (res.sample_table.status === "pending" || res.sample_table.status === "blocked")
      addPickup(res.job_path, res.sample_table);
    // Anything still offered for this job is about a set this export replaced.
    else setPickups((list) => list.filter((p) => p.jobPath !== res.job_path));
    if (!here(sid)) return;
    setExportOpen(false);
    const main = res.files.filter((f) => f.destination === "main").map((f) => f.path);
    const recovered = res.recovered.length ? `${res.recovered.join(" ")} ` : "";
    const moved = res.superseded.length ? " (earlier files moved to superseded)" : "";
    const table =
      res.sample_table.status === "published"
        ? ` Sample table: ${(res.sample_table.files ?? []).join(", ")}.`
        : res.sample_table.status === "none"
          ? ""
          : " The sample-table files are waiting (see below).";
    const warning = res.sample_table.warning ? ` Note: ${res.sample_table.warning}.` : "";
    setStatus({ tone: "info", text: `${recovered}Saved ${[...main, res.job_path].join(", ")}${moved}.${table}${warning}` });
  };

  return (
    <section className="@container flex min-w-0 shrink-0 flex-col bg-card" style={{ width }}>
      <header className="flex h-12 shrink-0 items-center gap-1 border-b pr-2 pl-4">
        <h2 className="min-w-0 truncate font-medium text-sm" title={title}>
          {title}
        </h2>
        {source && (
          <Badge variant="outline" className="ml-1.5 font-normal text-muted-foreground">
            {source.kind === "file"
              ? source.job
                ? "as exported"
                : "file"
              : source.origin === "agent"
                ? "from chat"
                : source.origin === "job"
                  ? "from job"
                  : "from form"}
          </Badge>
        )}
        {source?.kind === "design" && agentDrawn && (
          <Badge
            variant="info"
            className="ml-1 shrink-0 font-normal"
            title="This design has artwork the agent sketched itself (not from the library or a file): verify its shape and size before cutting"
          >
            <InfoIcon aria-hidden />
            Agent-drawn artwork
          </Badge>
        )}
        <div className="min-w-2 flex-1" />
        {design && (
          <div
            role="tablist"
            aria-label="Preview view"
            className="mr-1 flex items-center rounded-md border bg-background/60 p-0.5 text-xs"
          >
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "flat"}
              onClick={() => setViewMode("flat")}
              className={cn(
                "rounded px-2 py-0.5 outline-none focus-visible:ring-2 focus-visible:ring-ring",
                viewMode === "flat" ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              Flat
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "layout"}
              onClick={() => setViewMode("layout")}
              className={cn(
                "flex items-center gap-1 rounded px-2 py-0.5 outline-none focus-visible:ring-2 focus-visible:ring-ring",
                viewMode === "layout" ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <LayoutGridIcon className="size-3" />
              Layout
              {design.sheet_layouts?.length ? (
                <span className="text-[10px] text-muted-foreground">
                  {design.sheet_layouts[0].ups}-up
                </span>
              ) : null}
            </button>
          </div>
        )}
        <ToolbarButton
          label="Parameters"
          icon={<SlidersHorizontalIcon />}
          onClick={() =>
            setFormOpen((o) => {
              if (!o) setExportOpen(false);
              return !o;
            })
          }
          aria-expanded={formOpen}
          data-pressed={formOpen ? "" : undefined}
        />
        <ToolbarButton wide label="Open…" icon={<FolderOpenIcon />} onClick={() => fileRef.current?.click()} />
        <ToolbarButton
          label="Export…"
          icon={<DownloadIcon />}
          onClick={() =>
            setExportOpen((o) => {
              if (!o) setFormOpen(false);
              return !o;
            })
          }
          aria-expanded={exportOpen}
          data-pressed={exportOpen && design ? "" : undefined}
          disabled={!design}
        />
        <input
          ref={fileRef}
          type="file"
          accept=".cf2,.CF2,.json,text/plain,application/json"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void openFile(f);
            e.target.value = "";
          }}
        />
      </header>

      {design?.design_checks && design.design_checks.length > 0 && (
        <DesignChecks checks={design.design_checks} />
      )}

      {several && (
        <div role="tablist" aria-label="Parts" className="flex shrink-0 gap-1 overflow-x-auto border-b px-2 py-1.5">
          {parts.map((p, i) => {
            const selected = p === shown;
            return (
              <button
                key={p.part_id ?? i}
                type="button"
                role="tab"
                aria-selected={selected}
                title={`${p.name} · ${p.params.board}`}
                onClick={() => setPartId(p.part_id ?? null)}
                className={cn(
                  "flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  selected ? "bg-accent font-medium" : "text-muted-foreground hover:bg-accent/50",
                )}
              >
                <span
                  aria-hidden
                  className={cn(
                    "size-1.5 rounded-full",
                    p.overall === "fail" ? "bg-destructive" : p.overall === "warn" ? "bg-warning" : "bg-success",
                  )}
                />
                {p.label ?? `Part ${i + 1}`}
                {(p.quantity ?? 1) > 1 && <span className="text-muted-foreground">× {p.quantity}</span>}
                <span className="text-muted-foreground">· {p.params.board}</span>
              </button>
            );
          })}
        </div>
      )}

      {fileParts && fileParts.length > 1 && (
        <div role="tablist" aria-label="Parts" className="flex shrink-0 gap-1 overflow-x-auto border-b px-2 py-1.5">
          {fileParts.map((p, i) => (
            <button
              key={`${i}-${p.name}`}
              type="button"
              role="tab"
              aria-selected={p === fileShown}
              title={p.name}
              onClick={() => setFilePart(i)}
              className={cn(
                "flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1 text-xs outline-none focus-visible:ring-2 focus-visible:ring-ring",
                p === fileShown ? "bg-accent font-medium" : "text-muted-foreground hover:bg-accent/50",
              )}
            >
              {p.label}
              {p.quantity > 1 && <span className="text-muted-foreground">× {p.quantity}</span>}
            </button>
          ))}
        </div>
      )}

      {source?.kind === "file" && source.job && (
        <div
          className={cn(
            "flex shrink-0 items-start gap-2 border-b px-3 py-1.5 text-xs",
            source.job.setStatus === "complete" ? "text-muted-foreground" : "text-warning-foreground",
          )}
        >
          <span className="min-w-0 flex-1">
            As exported{source.job.exportedAt ? ` on ${source.job.exportedAt.slice(0, 10)}` : ""}: exactly the files'
            geometry, not editable. {(source.job.setNotes ?? []).join(" ")}
          </span>
          <Button
            size="xs"
            variant="outline"
            className="shrink-0"
            onClick={() => void regenerate((source.job as { record: unknown }).record, context())}
          >
            Regenerate with current rules
          </Button>
        </div>
      )}

      {exportOpen && design && (
        <ExportBar
          key={`export-${design.id}`}
          defaultName={(source?.kind === "design" && source.stem) || design.name}
          busy={exporting}
          planKey={`${sessionId}|${design.design_id ?? ""}|${design.revision ?? ""}|${design.id}|${folders}`}
          plan={planExport}
          onExport={(name, formats) => exportFiles(name, formats)}
        />
      )}

      {formOpen && info && (
        <QuickBox
          key={`form-${design?.id ?? "new"}`}
          info={info}
          initial={isPartitionParams(design?.params) || isBuilderParams(design?.params) ? undefined : design?.params}
          context={context}
          onCreated={(d, ctx) => void showDesign({ kind: "design", design: d, origin: "form" }, ctx)}
        />
      )}

      <div className="relative min-h-0 flex-1 overflow-hidden bg-canvas">
        {design && viewMode === "layout" ? (
          <LayoutView
            design={design}
            shownPartId={shown?.part_id ?? "p1"}
            presses={info?.presses ?? []}
            sessionId={sessionId}
            fitToken={fitToken}
            onFit={() => setFitToken((n) => n + 1)}
            onUpdated={(next) => onPreview({ kind: "design", design: next, origin: "form" }, sessionId)}
          />
        ) : show3d && design && shown ? (
          <Suspense
            fallback={
              <div className="absolute inset-0 flex items-center justify-center gap-2 text-muted-foreground text-sm">
                <Spinner /> Loading 3D…
              </div>
            }
          >
            <Fold3DView sessionId={sessionId} design={design} part={shown} />
          </Suspense>
        ) : doc ? (
          <DielineCanvas
            doc={doc}
            visible={visible}
            fitToken={fitToken}
            onCursor={setCursor}
            onZoom={setZoom}
            highlight={source?.kind === "design" ? highlight : undefined}
            ghosts={source?.kind === "design" ? ghosts : undefined}
            sketches={source?.kind === "design" ? sketches : undefined}
            focus={source?.kind === "design" ? focus : null}
          />
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-6 text-center">
            {parsed.error ? (
              <Alert variant="error" className="max-w-sm text-left" controlAlignment="first-line">
                <CircleAlertIcon />
                <AlertTitle>Couldn't read this CF2</AlertTitle>
                <AlertDescription className="wrap-anywhere">{parsed.error}</AlertDescription>
              </Alert>
            ) : (
              <>
                <span className="flex size-11 items-center justify-center rounded-xl border border-dashed text-muted-foreground">
                  <SquareDashedIcon className="size-5" />
                </span>
                <div className="flex flex-col gap-1">
                  <p className="font-medium text-sm">No dieline yet</p>
                  <p className="text-muted-foreground text-sm">
                    Ask in the chat, use Parameters, or open a CF2 or saved job (.dieline.json).
                  </p>
                </div>
              </>
            )}
          </div>
        )}
        {can3d && viewMode === "flat" && (
          <div
            role="tablist"
            aria-label="View"
            className="absolute top-3 right-3 flex gap-0.5 rounded-lg border bg-popover/90 p-0.5 text-xs shadow-sm backdrop-blur-sm"
          >
            {(["2d", "3d"] as const).map((v) => (
              <button
                key={v}
                type="button"
                role="tab"
                aria-selected={(v === "3d") === show3d}
                title={v === "3d" ? "Fold it up in 3D" : "The flat dieline"}
                onClick={() => setView(v)}
                className={cn(
                  "rounded-md px-2 py-0.5 font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  (v === "3d") === show3d ? "bg-accent" : "text-muted-foreground hover:bg-accent/50",
                )}
              >
                {v.toUpperCase()}
              </button>
            ))}
          </div>
        )}
        {doc && viewMode === "flat" && !show3d && (
          <div className="absolute bottom-3 left-3 flex max-w-[calc(100%-1.5rem)] flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-popover/90 py-1 pr-1 pl-2.5 text-xs shadow-sm backdrop-blur-sm">
            {KINDS.filter((k) => present.has(k)).map((k) => (
              <Label key={k} className="h-6 cursor-pointer gap-1.5 font-normal text-xs sm:text-xs">
                <Checkbox
                  className="sm:size-3.5"
                  checked={visible[k]}
                  onCheckedChange={(checked) => setVisible({ ...visible, [k]: checked })}
                />
                <span className={`swatch ln-${k}`} />
                {KIND_LABELS[k]}
              </Label>
            ))}
            <Tip label="Fit to view (or double-click)">
              <Button variant="ghost" size="icon-xs" onClick={() => setFitToken((n) => n + 1)} aria-label="Fit">
                <ScanIcon />
              </Button>
            </Tip>
          </div>
        )}
      </div>

      {source?.kind === "design" && source.notes && !notesDismissed && (
        <Alert
          variant="warning"
          className="scroll-thin m-3 mb-0 max-h-36 w-auto shrink-0 overflow-y-auto"
          controlAlignment="first-line"
        >
          <TriangleAlertIcon />
          <AlertTitle className="flex items-start justify-between gap-2">
            <span>Reopened with today's values. Changed since this job was exported:</span>
            <button
              type="button"
              className="-mr-1 shrink-0 rounded px-1 text-warning-foreground hover:bg-warning/15"
              aria-label="Dismiss change notes"
              onClick={() => setNotesDismissed(true)}
            >
              ×
            </button>
          </AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4">
              {source.notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
            Compare with the exported files before re-issuing them.
          </AlertDescription>
        </Alert>
      )}
      {shown && <Summary design={shown} />}
      {shown?.overrides?.length ? <OverrideList overrides={shown.overrides} /> : null}
      {shown?.features?.length ? (
        <FeatureList
          features={shown.features}
          lit={lit}
          onHover={setHoverFeature}
          onPick={(f) => {
            setPickedFeature(f.id);
            zoomTo(f.region);
          }}
        />
      ) : null}
      {shown && (
        <Checks
          design={shown}
          designChecks={[]}
          onSelect={selectCheck}
          onAcknowledge={source?.kind === "design" ? acknowledge : undefined}
        />
      )}

      <footer className="flex h-7 shrink-0 items-center gap-4 overflow-hidden whitespace-nowrap border-t px-3 text-[11px] text-muted-foreground tabular-nums">
        {doc && (
          <>
            <span className="flex items-center gap-1.5">
              <RulerIcon className="size-3" />
              Blank {fmtIn(snapInchNoise(mmToIn(doc.bounds.xmax - doc.bounds.xmin)))} ×{" "}
              {fmtIn(snapInchNoise(mmToIn(doc.bounds.ymax - doc.bounds.ymin)))} in
            </span>
            <span>{doc.primitives.length} segments</span>
            <span>{Math.round(zoom * 25.4 * 10) / 10} px/in</span>
            {cursor && (
              <span className="flex items-center gap-1.5">
                <CrosshairIcon className="size-3" />x {mmToIn(cursor.x).toFixed(3)} · y {mmToIn(cursor.y).toFixed(3)} in
              </span>
            )}
            {doc.warnings.length > 0 && (
              <span className="text-warning-foreground">{doc.warnings.length} parse warnings</span>
            )}
            {present.has("other") && (
              <span className="text-warning-foreground" title={JSON.stringify(doc.codes)}>
                unmapped line codes present
              </span>
            )}
          </>
        )}
      </footer>
      {pickups.map((p) => (
        <div
          key={`${p.jobPath}|${p.txn}`}
          role={p.error ? "alert" : "status"}
          className={cn(
            "flex shrink-0 items-start gap-2 border-t px-3 py-1.5 text-xs wrap-anywhere",
            p.error ? "text-destructive-foreground" : "text-muted-foreground",
          )}
        >
          <span className="min-w-0 flex-1 select-text">
            {p.done ??
              `${baseName(p.jobPath)}: the sample-table files (${p.files.map(baseName).join(", ") || "removals"}) are waiting. ${
                p.error ?? `${p.reason ? `This export ${p.reason}. ` : ""}Confirm the table isn't picking up, then move them in.`
              }`}
          </span>
          {!p.done && !p.blocked && (
            <Button
              size="xs"
              variant="outline"
              className="shrink-0"
              disabled={p.busy}
              onClick={() => void pickup(p, p.lockId)}
            >
              {p.busy && <Spinner />}
              {p.lockId ? "Break the lock and move them in" : "Table is idle: move them in"}
            </Button>
          )}
          <button
            type="button"
            className="shrink-0 rounded px-1 hover:bg-accent"
            aria-label="Dismiss"
            title={p.done ? "Dismiss" : "Hide (the files keep waiting; export the job again to offer the pickup again)"}
            onClick={() => setPickups((list) => list.filter((q) => q !== p))}
          >
            ×
          </button>
        </div>
      ))}
      {status && (
        // Its own wrapping row, so long paths and errors are never squeezed out by the readouts.
        <div
          role={status.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex shrink-0 items-start gap-2 border-t px-3 py-1.5 text-xs wrap-anywhere",
            status.tone === "error" ? "text-destructive-foreground" : "text-muted-foreground",
          )}
        >
          <span className="min-w-0 flex-1 select-text">{status.text}</span>
          {status.action && (
            <Button size="xs" variant="outline" className="shrink-0" disabled={exporting} onClick={status.action.run}>
              {exporting && <Spinner />}
              {status.action.label}
            </Button>
          )}
          <button
            type="button"
            className="shrink-0 rounded px-1 hover:bg-accent"
            aria-label="Dismiss"
            onClick={() => setStatus(null)}
          >
            ×
          </button>
        </div>
      )}
    </section>
  );
}

/** Icon + label; collapses to icon-only (label in a tooltip) when the pane is narrow. `wide` collapses sooner. */
function baseName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

function ToolbarButton({
  label,
  icon,
  wide = false,
  ...props
}: { label: string; icon: React.ReactNode; wide?: boolean } & React.ComponentProps<typeof Button>) {
  return (
    <Tip label={label}>
      <Button
        variant="ghost"
        size="sm"
        aria-label={label}
        className={cn("px-2", wide ? "@[48rem]:px-2.5" : "@[34rem]:px-2.5")}
        {...props}
      >
        {icon}
        <span className={cn("hidden", wide ? "@[48rem]:inline" : "@[34rem]:inline")}>{label}</span>
      </Button>
    </Tip>
  );
}

function ExportBar({
  defaultName,
  busy,
  planKey,
  plan,
  onExport,
}: {
  defaultName: string;
  busy: boolean;
  /** Everything else the plan depends on: the session, the design snapshot and the folders. */
  planKey: string;
  /** What saving would write, and whether it can (null: no plan for this design). */
  plan: (filename: string, formats: ExportFormat[]) => Promise<ExportPlan | null>;
  onExport: (filename: string, formats: ExportFormat[]) => Promise<void>;
}) {
  const uid = useId();
  const [name, setName] = useState(defaultName);
  const [formats, setFormats] = useState<Record<ExportFormat, boolean>>(() => {
    const saved = loadString("export-formats", "cf2").split(",");
    const cf2 = saved.includes("cf2");
    const dxf = saved.includes("dxf");
    const pdf = saved.includes("pdf");
    return cf2 || dxf || pdf ? { cf2, dxf, pdf } : { cf2: true, dxf: false, pdf: false };
  });
  const chosen = (Object.keys(formats) as ExportFormat[]).filter((f) => formats[f]);
  const toggle = (f: ExportFormat) => (checked: boolean) => {
    const next = { ...formats, [f]: checked };
    setFormats(next);
    const list = (Object.keys(next) as ExportFormat[]).filter((k) => next[k]);
    if (list.length) saveString("export-formats", list.join(","));
  };
  // The files this would write, refreshed as the name and formats change (the latest answer wins).
  const [preview, setPreview] = useState<{ plan: ExportPlan | null; error: string | null } | null>(null);
  const key = `${planKey}|${name}|${chosen.join(",")}`;
  useEffect(() => {
    setPreview(null); // never show a plan for an earlier name, format or design
    if (!chosen.length) return;
    let live = true;
    const t = setTimeout(() => {
      plan(name, chosen)
        .then((p) => live && setPreview({ plan: p, error: null }))
        .catch((err: unknown) => live && setPreview({ plan: null, error: err instanceof Error ? err.message : String(err) }));
    }, 200);
    return () => {
      live = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, busy]);
  const p = preview?.plan;
  const blocked = Boolean(p && !p.ready);
  return (
    <form
      className="flex shrink-0 flex-col gap-2 border-b bg-background/50 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy || !chosen.length || blocked) return;
        void onExport(name, chosen);
      }}
    >
      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <div className="flex min-w-40 flex-1 flex-col gap-1.5">
          <Label htmlFor={`${uid}-name`} className="font-normal text-muted-foreground text-xs sm:text-xs">
            File name (e.g. RL26-0771)
          </Label>
          <Input size="sm" id={`${uid}-name`} value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" />
        </div>
        {(["cf2", "dxf", "pdf"] as const).map((f) => {
          const r = p?.formats?.[f];
          return (
            <Label key={f} className="h-8 cursor-pointer gap-1.5 font-normal text-xs sm:text-xs" title={r?.blocking.join("\n")}>
              <Checkbox checked={formats[f]} onCheckedChange={toggle(f)} />
              {f === "cf2" ? "CF2 (ArtiosCAD)" : f === "dxf" ? "DXF (sample table)" : "Spec sheet (PDF)"}
              {r && !r.ready && <CircleXIcon className="size-3.5 text-destructive" aria-label="blocked" />}
            </Label>
          );
        })}
        <Button type="submit" size="sm" disabled={busy || !chosen.length || blocked}>
          {busy && <Spinner />}
          {p?.replaces.length ? "Save and replace…" : "Save"}
        </Button>
      </div>
      {preview?.error && <p className="text-destructive-foreground text-xs">{preview.error}</p>}
      {p && (
        <div className="flex flex-col gap-1 text-xs" aria-live="polite">
          {p.blocking.map((b, i) => (
            <p key={i} className="flex items-start gap-1.5 text-destructive-foreground">
              <CircleXIcon className="mt-0.5 size-3.5 shrink-0" />
              {b}
            </p>
          ))}
          {(["cf2", "dxf", "pdf"] as const)
            .filter((f) => !formats[f] && p.formats?.[f] && !p.formats[f]!.ready)
            .map((f) => (
              <p key={f} className="text-muted-foreground">
                {f.toUpperCase()} isn't available for this design: {p.formats![f]!.blocking.join("; ")}
              </p>
            ))}
          {p.files.length > 0 && (
            <ul className="flex flex-col gap-0.5 text-muted-foreground">
              {p.files.map((f) => (
                <li key={f.path} className="flex min-w-0 items-center gap-1.5" title={f.path}>
                  <span className="min-w-0 truncate text-foreground">{baseName(f.path)}</span>
                  <span className="shrink-0">
                    {f.label}
                    {f.quantity > 1 ? ` × ${f.quantity}` : ""}
                    {f.destination === "sample_table" ? " · sample table" : ""}
                  </span>
                </li>
              ))}
              {p.job_path && (
                <li className="flex min-w-0 items-center gap-1.5" title={p.job_path}>
                  <span className="min-w-0 truncate text-foreground">{baseName(p.job_path)}</span>
                  <span className="shrink-0">job record</span>
                </li>
              )}
            </ul>
          )}
          {p.replaces.length > 0 && (
            <p className="text-warning-foreground">
              Replaces {p.replaces.join(", ")} (moved to superseded; you'll be asked first).
            </p>
          )}
          {p.pickup && (
            <p className="text-muted-foreground">
              The sample-table files will wait beside its folder until you confirm the table isn't picking up.
            </p>
          )}
        </div>
      )}
    </form>
  );
}

const BOARD_SOURCE_LABEL = { artioscad: "", derived: " (inferred)", nominal: " (nominal)" };

/** The design's own checks (partition sets, fit links, stacks), above the part tabs: they're about
 *  the parts together, and a failing one blocks the export whichever part is shown. */
function DesignChecks({ checks }: { checks: CheckResult[] }) {
  const statuses = new Set(checks.map((c) => c.status));
  const overall: Design["overall"] =
    statuses.has("fail") || statuses.has("stale")
      ? "fail"
      : statuses.has("warn") || statuses.has("unavailable")
        ? "warn"
        : "pass";
  const [open, setOpen] = useState(overall !== "pass");
  useEffect(() => {
    if (overall !== "pass") setOpen(true);
  }, [overall]);
  const counted = checks.filter((c) => c.status !== "info" && c.status !== "not_applicable");
  const passed = counted.filter((c) => c.status === "pass").length;
  return (
    <Collapsible className="shrink-0 border-b" open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="group flex h-8 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <Badge variant={STATUS_BADGE[overall]} className="uppercase tracking-wide">
          {overall}
        </Badge>
        <span className="font-medium">Design checks</span>
        <span className="text-muted-foreground">
          {passed}/{counted.length} pass · sets, fit and stacks
        </span>
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <ul className="scroll-thin flex max-h-40 flex-col gap-1.5 overflow-y-auto px-3 pt-0.5 pb-2.5">
          {checks.map((c) => (
            <li key={c.id} className="flex items-start gap-2 text-xs leading-snug">
              <span className="flex h-[1lh] items-center" aria-hidden>
                {CHECK_ICON[c.status]}
              </span>
              <span className="sr-only">{CHECK_LABEL[c.status]}: </span>
              <span className={cn("min-w-0 wrap-anywhere", QUIET.has(c.status) ? "text-muted-foreground" : "")}>
                {c.message}
              </span>
            </li>
          ))}
        </ul>
      </CollapsiblePanel>
    </Collapsible>
  );
}

function PartitionSummaryRows({ design }: { design: Design }) {
  const s = design.summary as unknown;
  if (!isPartitionSummary(s)) return null;
  const set = s.set;
  const cells = (cs: number[]) =>
    cs.every((c) => Math.abs(c - cs[0]) < 1e-6) ? `${cs.length} × ${fmtIn(cs[0])}` : cs.map(fmtIn).join(" · ");
  const rows: [string, string][] = [
    ["Piece", `${s.role} · ${fmtIn(s.piece_in.length)} × ${fmtIn(s.piece_in.height)} · × ${s.quantity_per_set} per set`],
    ["Board", `${s.board} · CAL ${fmtIn(s.cal_in)}${BOARD_SOURCE_LABEL[s.board_source] ?? ""} · flute ${s.flute}`],
    [
      "Slots",
      s.slots_in.length
        ? s.slots_in
            .map((x) => `${fmtIn(x.centre)} (${fmtIn(x.width)} × ${fmtIn(x.depth)}${x.bottom === "round" ? ", round" : ""})`)
            .join(" · ") + ` from the ${s.slots_in[0].from}`
        : "none",
    ],
    ["End legs", s.end_legs_in.map(fmtIn).join(" · ")],
    ["Layout", `${set.cells.replace(" x ", " × ")} cells (${set.input_mode})`],
    ["Cells long", cells(set.cells_long_in)],
    ["Cells short", cells(set.cells_short_in)],
    ["Box inside", `${fmtIn(set.box_inside_in.long)} × ${fmtIn(set.box_inside_in.short)}`],
    [
      "Set outside",
      `${fmtIn(set.set_outside_in.long)} × ${fmtIn(set.set_outside_in.short)} × ${fmtIn(set.set_outside_in.height)}`,
    ],
    ["Pieces", set.pieces.map((p) => `${p.quantity} × ${p.role} ${fmtIn(p.length_in)}`).join(" · ")],
  ];
  return (
    <Collapsible className="shrink-0 border-t">
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <span className="font-medium">Sizes</span>
        <span className="min-w-0 truncate text-muted-foreground">
          Partition {s.role} · {fmtIn(s.piece_in.length)} × {fmtIn(s.piece_in.height)} in · not calibrated
        </span>
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <div className="scroll-thin max-h-52 overflow-y-auto">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 px-3 pt-0.5 pb-3 text-xs tabular-nums">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-muted-foreground">{k}</dt>
                <dd className="min-w-0 wrap-anywhere">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="px-3 pb-3 text-[11px] text-muted-foreground">
            Slot positions from the piece's start end; installed clear cells; inches. Allowances are industry
            defaults, not calibrated.
          </p>
        </div>
      </CollapsiblePanel>
    </Collapsible>
  );
}

function BuilderSummaryRows({ design }: { design: Design }) {
  const s = design.summary as unknown;
  if (!isBuilderSummary(s)) return null;
  const size = (v: { w?: number; h?: number; depth?: number } | null | undefined) =>
    !v ? "" : v.depth !== undefined ? fmtIn(v.depth) : `${fmtIn(v.w ?? 0)} × ${fmtIn(v.h ?? 0)}`;
  const rows: [string, string][] = [];
  if (s.preset) rows.push(["Preset", s.preset.id]);
  if (s.inside_in)
    rows.push([
      "Inside (measured)",
      `${fmtIn(s.inside_in.length)} × ${fmtIn(s.inside_in.width)} × ${fmtIn(s.inside_in.depth)}`,
    ]);
  rows.push(["Board", `${s.board} · CAL ${fmtIn(s.cal_in)} · IL ${fmtIn(s.il_in)}${BOARD_SOURCE_LABEL[s.board_source] ?? ""}`]);
  rows.push(["Flute", `along flat ${s.flute_axis}`]);
  for (const p of s.panels) {
    const asked = p.requested_in && p.dims !== "score" ? ` (${size(p.requested_in)} ${p.dims})` : "";
    const where = p.parent ? ` on ${p.parent}.${p.edge}` : "";
    rows.push([p.name, `${size(p.score_in)} score${asked}${where}`]);
  }
  if (s.folds.length) rows.push(["Folds", s.folds.map((f) => `${f.panel} ${f.angle}°`).join(" · ")]);
  rows.push(["Assembly", s.assembly.message]);
  for (const lk of s.locks ?? []) {
    const how = { fits: "seats", flex: "needs flex", final: "final pose only" }[lk.status as string] ?? lk.status;
    const what =
      lk.opening === "slot"
        ? `slot ${fmtIn(lk.width_in ?? 0)} × ${fmtIn(lk.length_in ?? 0)} in ${lk.mate}, ${fmtIn(lk.from_edge_in ?? 0)} from its ${lk.near} edge`
        : lk.opening === "slit"
          ? `slit ${fmtIn(lk.length_in ?? 0)} in ${lk.mate}`
          : `tucks against ${lk.mate || "nothing"}`;
    rows.push([lk.tab, `${what} · ${how}`]);
  }
  rows.push(["Blank", `${fmtIn(s.blank_in.width)} × ${fmtIn(s.blank_in.height)}`]);
  if (s.rule_length_in)
    rows.push(["Rule", `cut ${s.rule_length_in.cut.toFixed(1)} in · crease ${s.rule_length_in.crease.toFixed(1)} in`]);
  return (
    <Collapsible className="shrink-0 border-t">
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <span className="font-medium">Sizes</span>
        <span className="min-w-0 truncate text-muted-foreground">
          Builder {s.pattern} · blank {fmtIn(s.blank_in.width)} × {fmtIn(s.blank_in.height)} in · provisional
        </span>
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <div className="scroll-thin max-h-52 overflow-y-auto">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 px-3 pt-0.5 pb-3 text-xs tabular-nums">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-muted-foreground">{k}</dt>
                <dd className="min-w-0 wrap-anywhere">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="px-3 pb-3 text-[11px] text-muted-foreground">
            Panel builder: score-to-score sizes from the board's allowances, measured inside by the fold model;
            inches. Allowances are generic rules, not calibrated.
          </p>
        </div>
      </CollapsiblePanel>
    </Collapsible>
  );
}

function Summary({ design }: { design: Design }) {
  if (isPartitionSummary(design.summary as unknown)) return <PartitionSummaryRows design={design} />;
  if (isBuilderSummary(design.summary as unknown)) return <BuilderSummaryRows design={design} />;
  const s = design.summary;
  if (!s.panels_in && !s.center_panel_in) return null;
  const rows: [string, string][] = [
    ["Inside", `${fmtIn(s.inside_in.length)} × ${fmtIn(s.inside_in.width)} × ${fmtIn(s.inside_in.depth)}`],
    ["Board", `${s.board} · CAL ${fmtIn(s.cal_in)} · IL ${fmtIn(s.il_in)}${BOARD_SOURCE_LABEL[s.board_source] ?? ""}`],
  ];
  if (s.panels_in) {
    rows.push(["Panels", s.panels_in.map(fmtIn).join(" · ")]);
    if (s.glue_lug_in !== undefined) {
      rows.push(s.glue_lug_in > 0 ? ["Glue lug", fmtIn(s.glue_lug_in)] : ["Joint", "Taped (no glue lug)"]);
    }
    if (s.body_height_in !== undefined) rows.push(["Body", fmtIn(s.body_height_in)]);
    if (s.pieces_per_box && s.pieces_per_box > 1) rows.push(["Pieces", `${s.pieces_per_box} identical halves per box`]);
  } else if (s.center_panel_in) {
    const isLid = s.style === "tel-lid-side-sl";
    rows.push([
      isLid ? "Top panel" : "Base panel",
      `${fmtIn(s.center_panel_in.length)} × ${fmtIn(s.center_panel_in.width)}`,
    ]);
    if (s.wall_depth_in !== undefined) rows.push(["Wall depth", fmtIn(s.wall_depth_in)]);
  }
  // An HSC tray's one flap row is the bottom of the folded box (the drawing has it at the top).
  const tray = s.options?.use === "tray";
  if (s.options?.use !== undefined) rows.push(["Use", tray ? "Tray (flaps down)" : "Lid (flaps up)"]);
  // Per panel once an override changed the row; a removed flap shows as a dash.
  const flaps = (row: (number | null)[]) => row.map((v) => (v === null ? "—" : fmtIn(v))).join(" / ");
  if (s.top_flaps_in) rows.push([tray ? "Bottom flaps" : "Top flaps", flaps(s.top_flaps_in)]);
  if (s.bottom_flaps_in) rows.push(["Bottom flaps", flaps(s.bottom_flaps_in)]);
  if (s.modified_from) rows.push(["Modified from", s.modified_from]);
  rows.push(["Blank", `${fmtIn(s.blank_in.width)} × ${fmtIn(s.blank_in.height)}`]);
  if (s.blank_area_sqft !== undefined) rows.push(["Area", `${s.blank_area_sqft.toFixed(2)} sq ft`]);
  if (s.rule_length_in)
    rows.push([
      "Rule",
      `cut ${s.rule_length_in.cut.toFixed(1)} in · crease ${s.rule_length_in.crease.toFixed(1)} in`,
    ]);
  const footnote = s.panels_in
    ? s.panels_in.length === 2
      ? "Panels listed 1 → 2 (half-blank, 2 per box); inches."
      : "Panels listed 1 → 4 (panel 1 at the free edge); inches."
    : "Side-slotted telescope blank (centre panel, 4 walls, 4 corner flaps); inches.";
  return (
    <Collapsible className="shrink-0 border-t">
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <span className="font-medium">Sizes</span>
        <span className="min-w-0 truncate text-muted-foreground">
          {s.standard} · blank {fmtIn(s.blank_in.width)} × {fmtIn(s.blank_in.height)} in
        </span>
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <div className="scroll-thin max-h-52 overflow-y-auto">
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 px-3 pt-0.5 pb-3 text-xs tabular-nums">
            {rows.map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-muted-foreground">{k}</dt>
                <dd className="min-w-0 wrap-anywhere">{v}</dd>
              </div>
            ))}
          </dl>
          <p className="px-3 pb-3 text-[11px] text-muted-foreground">{footnote}</p>
        </div>
      </CollapsiblePanel>
    </Collapsible>
  );
}

/** The part's changes to its standard, listed with its features: what each does and what it removed. */
function OverrideList({ overrides }: { overrides: OverrideInfo[] }) {
  const stale = overrides.filter((o) => o.status === "stale").length;
  return (
    <Collapsible className="shrink-0 border-t" defaultOpen>
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <span className="font-medium">Overrides</span>
        <span className="text-muted-foreground">{overrides.length}</span>
        {stale > 0 && <span className="text-destructive-foreground">· {stale} stale (blocks export)</span>}
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <ul className="scroll-thin flex max-h-32 flex-col gap-0.5 overflow-y-auto px-1.5 pb-2">
          {overrides.map((o) => (
            <li
              key={o.id}
              className="flex items-start gap-2 rounded-md px-1.5 py-1 text-xs"
              title={o.status === "stale" ? o.reason : `writes ${o.writes.join(", ")}`}
            >
              <span className="flex h-[1lh] items-center" aria-hidden>
                {o.status === "stale" ? CHECK_ICON.stale : <span className="size-3.5 shrink-0" />}
              </span>
              <span className="min-w-0 wrap-anywhere">
                <span className="font-medium">{o.id}</span>{" "}
                <span className="text-muted-foreground">
                  {o.status === "stale"
                    ? `stale: ${o.reason ?? ""}`
                    : o.summary + (o.removes?.length ? ` (removes ${o.removes.join(", ")})` : "")}
                </span>
              </span>
            </li>
          ))}
        </ul>
      </CollapsiblePanel>
    </Collapsible>
  );
}

function FeatureList({
  features,
  lit,
  onHover,
  onPick,
}: {
  features: FeatureInfo[];
  lit: string | null;
  onHover: (id: string | null) => void;
  onPick: (f: FeatureInfo) => void;
}) {
  const stale = features.filter((f) => f.status === "stale").length;
  return (
    <Collapsible className="shrink-0 border-t" defaultOpen>
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <span className="font-medium">Features</span>
        <span className="text-muted-foreground">{features.length}</span>
        {stale > 0 && <span className="text-destructive-foreground">· {stale} stale (blocks export)</span>}
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <ul className="scroll-thin flex max-h-40 flex-col gap-0.5 overflow-y-auto px-1.5 pb-2" onMouseLeave={() => onHover(null)}>
          {features.map((f) => (
            <li key={f.id}>
              <button
                type="button"
                className={cn(
                  "flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-xs outline-none hover:bg-accent/50 focus-visible:ring-2 focus-visible:ring-ring",
                  lit === f.id && "bg-accent",
                )}
                onMouseEnter={() => onHover(f.id)}
                onFocus={() => onHover(f.id)}
                onBlur={() => onHover(null)}
                onClick={() => onPick(f)}
                title={f.status === "stale" ? f.reason : "Click to zoom to it"}
              >
                <span className="flex h-[1lh] items-center" aria-hidden>
                  {f.status === "stale" ? CHECK_ICON.stale : <CrosshairIcon className="size-3.5 shrink-0 text-muted-foreground" />}
                </span>
                <span className="min-w-0 wrap-anywhere">
                  <span className="font-medium">
                    {f.label} {f.id}
                  </span>{" "}
                  {f.agent_drawn && (
                    <Badge variant="warning" size="sm" className="mr-1 align-baseline">
                      agent-drawn
                    </Badge>
                  )}
                  <span className="text-muted-foreground">
                    {f.status === "stale" ? `stale: ${f.reason ?? ""}` : f.summary}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </CollapsiblePanel>
    </Collapsible>
  );
}

const CHECK_ICON: Record<CheckStatus, React.ReactNode> = {
  pass: <CircleCheckIcon className="size-3.5 shrink-0 text-success" />,
  warn: <TriangleAlertIcon className="size-3.5 shrink-0 text-warning" />,
  fail: <CircleXIcon className="size-3.5 shrink-0 text-destructive" />,
  stale: <CircleDashedIcon className="size-3.5 shrink-0 text-destructive" />,
  unavailable: <CircleHelpIcon className="size-3.5 shrink-0 text-warning" />,
  info: <InfoIcon className="size-3.5 shrink-0 text-muted-foreground" />,
  not_applicable: <CircleMinusIcon className="size-3.5 shrink-0 text-muted-foreground" />,
};

const CHECK_LABEL: Record<CheckStatus, string> = {
  pass: "Pass",
  warn: "Warning",
  fail: "Fail",
  stale: "Stale",
  unavailable: "Couldn't check",
  info: "Note",
  not_applicable: "Not applicable",
};

/** Statuses whose meaning the icon alone doesn't carry: their label is shown, not only read out. */
const SHOWN_LABEL: ReadonlySet<CheckStatus> = new Set(["stale", "unavailable", "not_applicable"]);

/** Statuses that need no attention: they don't count against "n/m pass". */
const QUIET: ReadonlySet<CheckStatus> = new Set(["pass", "info", "not_applicable"]);

function Checks({
  design,
  designChecks,
  onSelect,
  onAcknowledge,
}: {
  design: Design;
  designChecks: CheckResult[];
  /** A check about a feature or a region: switch to it, highlight it and zoom. */
  onSelect?: (c: CheckResult) => void;
  /** Suspicious artwork: the designer acknowledges it here (the agent never can). */
  onAcknowledge?: (c: CheckResult) => Promise<void>;
}) {
  const [acking, setAcking] = useState<string | null>(null);
  // The part's checks, then the design's own (fit links, groups), which block export too. Actionable ones
  // (geometry, features, ...) come first, apart from calibration, board and machine notices.
  const all = [...designChecks, ...design.checks];
  const actionable = all.filter(isActionable);
  const checks = [...actionable, ...all.filter((c) => !isActionable(c))];
  const overall: Design["overall"] = designChecks.some((c) => c.status === "fail" || c.status === "stale")
    ? "fail"
    : design.overall;
  const [open, setOpen] = useState(overall === "fail" || actionable.length > 0);
  useEffect(() => {
    if (overall === "fail" || actionable.length > 0) setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [design.id, overall, actionable.length]);
  // info and not_applicable don't take part; everything else either passed or needs a look.
  const counted = checks.filter((c) => c.status !== "info" && c.status !== "not_applicable");
  const passed = counted.filter((c) => c.status === "pass").length;
  return (
    <Collapsible className="shrink-0 border-t" open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2 px-3 text-left text-xs outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        <Badge variant={STATUS_BADGE[overall]} className="uppercase tracking-wide">
          {overall}
        </Badge>
        <span className="font-medium">Checks</span>
        <span className="text-muted-foreground">
          {passed}/{counted.length} pass
        </span>
        {actionable.length > 0 && (
          <span className="text-warning-foreground">
            · {actionable.length} need{actionable.length === 1 ? "s" : ""} a look
          </span>
        )}
        <span className="flex-1" />
        <ChevronRightIcon className="size-3.5 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      <CollapsiblePanel>
        <ul className="scroll-thin flex max-h-56 flex-col gap-1.5 overflow-y-auto px-3 pt-0.5 pb-3">
          {checks.map((c, i) => (
            <li
              key={c.id}
              className={cn(
                "flex items-start gap-2 text-xs leading-snug",
                i === actionable.length && actionable.length > 0 && "mt-1 border-t pt-2",
                onSelect && (c.feature_id || c.region) && "cursor-pointer rounded hover:bg-accent/40",
              )}
              title={c.feature_id || c.region ? "Show it on the dieline" : undefined}
              onClick={onSelect && (c.feature_id || c.region) ? () => onSelect(c) : undefined}
            >
              <span className="flex h-[1lh] items-center" aria-hidden>
                {CHECK_ICON[c.status]}
              </span>
              {SHOWN_LABEL.has(c.status) ? null : <span className="sr-only">{CHECK_LABEL[c.status]}: </span>}
              <span
                className={cn(
                  "min-w-0 wrap-anywhere",
                  QUIET.has(c.status) ? "text-muted-foreground" : "text-foreground",
                )}
              >
                {SHOWN_LABEL.has(c.status) ? <span className="font-medium">{CHECK_LABEL[c.status]}: </span> : null}
                {c.message}
                {c.ack && !c.acknowledged && c.status === "fail" && onAcknowledge && (
                  <Button
                    size="xs"
                    variant="outline"
                    className="ml-2 align-baseline"
                    disabled={acking !== null}
                    title="I've looked at this artwork and it isn't structure: allow the export"
                    onClick={(e) => {
                      e.stopPropagation();
                      setAcking(c.id);
                      void onAcknowledge(c).finally(() => setAcking(null));
                    }}
                  >
                    {acking === c.id ? <Spinner /> : null}
                    Acknowledge
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      </CollapsiblePanel>
    </Collapsible>
  );
}

function Field({
  label,
  id,
  className,
  children,
}: {
  label: string;
  id: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <Label htmlFor={id} className="font-normal text-muted-foreground text-xs sm:text-xs">
        {label}
      </Label>
      {children}
    </div>
  );
}

function defaultOptions(style: StyleInfo | undefined): Record<string, OptionValue> {
  return Object.fromEntries((style?.options ?? []).map((o) => [o.id, o.default]));
}

function QuickBox(props: {
  info: EngineInfo;
  initial?: BoxParams;
  /** Where the form was submitted from: captured when the designer presses Generate. */
  context: () => ShowContext;
  onCreated: (d: Awaited<ReturnType<typeof request<"box.create">>>, ctx: ShowContext) => void;
}) {
  const uid = useId();
  const fid = (name: string) => `${uid}-${name}`;
  const [error, setError] = useState<string | null>(null);
  const { info } = props;
  const [p, setP] = useState<BoxParams>(() => {
    // A clean standard part: the design's features, artwork and acknowledgements never carry over.
    if (props.initial) return plainStandard(props.initial, info.boards.map((b) => b.id));
    const style = info.styles[0];
    return {
      style: style?.id ?? "",
      length: 14,
      width: 8,
      depth: 6,
      units: "in",
      board: info.boards.find((b) => b.id === info.default_board)?.id ?? info.boards[0]?.id ?? "",
      options: defaultOptions(style),
    };
  });
  const style = info.styles.find((s) => s.id === p.style);
  const options = { ...defaultOptions(style), ...(p.options ?? {}) };
  const [busy, setBusy] = useState(false);
  // Dimensions are edited as text so fractions ("14 1/8") and partly typed values stay representable.
  const show = (v: number | string) => (typeof v === "number" && p.units === "in" ? fmtExactIn(v) : String(v));
  const [dims, setDims] = useState({ length: show(p.length), width: show(p.width), depth: show(p.depth) });
  // Number options (the gap/lap values) are edited as text too.
  const [numText, setNumText] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(options)
        .filter(([, v]) => typeof v === "number")
        .map(([k, v]) => [k, fmtExactIn(v as number)]),
    ),
  );
  const num = (k: keyof typeof dims) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setDims({ ...dims, [k]: e.target.value });
  // A number option is shown only while it applies: top_lap with Gap/Lap top flaps, etc.
  const numberShown = (id: string) => {
    if (id === "top_lap") return options.top_flaps === "gap_lap";
    if (id === "bottom_lap") return options.bottom_flaps === "gap_lap";
    return true;
  };
  const switchUnits = (units: "in" | "mm") => {
    if (units === p.units) return;
    // Convert what's typed, so switching units never silently reinterprets a size.
    setDims({
      length: convertLengthText(dims.length, units),
      width: convertLengthText(dims.width, units),
      depth: convertLengthText(dims.depth, units),
    });
    setP({ ...p, units });
  };

  const parsed = (): BoxParams | string => {
    const out: BoxParams = { ...plainStandard(p), options: { ...options } };
    for (const k of ["length", "width", "depth"] as const) {
      const v = parseLength(dims[k]);
      if (!Number.isFinite(v) || v <= 0)
        return `${k[0].toUpperCase()}${k.slice(1)} must be a number above 0, e.g. 14, 14.125 or 14 1/8.`;
      out[k] = v;
    }
    for (const o of style?.options ?? []) {
      if (o.choices) continue;
      if (!numberShown(o.id)) {
        delete out.options![o.id]; // not in use: the standard's default applies
        continue;
      }
      const v = parseLength(numText[o.id] ?? String(o.default));
      if (!Number.isFinite(v)) return `${o.label} must be a number of inches.`;
      out.options![o.id] = v;
    }
    // Only send options the chosen style has.
    out.options = Object.fromEntries(
      Object.entries(out.options!).filter(([id]) => style?.options.some((o) => o.id === id)),
    );
    return out;
  };

  const styleItems = info.styles.map((s) => ({ value: s.id, label: s.name }));
  const boardItems = info.boards.map((b) => ({
    value: b.id,
    label: `${b.id} · CAL ${fmtIn(b.cal_in)}${BOARD_SOURCE_LABEL[b.source]}`,
  }));
  const unitItems = [
    { value: "in", label: "in" },
    { value: "mm", label: "mm" },
  ];
  return (
    <form
      noValidate
      className="scroll-thin grid max-h-[40%] shrink-0 grid-cols-12 gap-x-2 gap-y-3 overflow-y-auto border-b bg-background/50 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy) return;
        const params = parsed();
        if (typeof params === "string") return setError(params);
        setError(null);
        setP(params);
        setBusy(true);
        const ctx = props.context(); // the session and design the designer is looking at now
        request("box.create", params)
          .then((d) => props.onCreated(d, ctx))
          .catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)))
          .finally(() => setBusy(false));
      }}
    >
      <Field label="Style" id={fid("style")} className="col-span-12 @[30rem]:col-span-6">
        <Select
          items={styleItems}
          value={p.style}
          onValueChange={(v) => {
            if (v === null) return;
            const next = info.styles.find((s) => s.id === v);
            const nextOpts = { ...defaultOptions(next), ...pick(options, next) };
            setP({ ...p, style: v, options: nextOpts });
            setNumText((prev) =>
              Object.fromEntries(
                (next?.options ?? [])
                  .filter((o) => !o.choices)
                  .map((o) => [o.id, prev[o.id] ?? fmtExactIn(Number(nextOpts[o.id] ?? o.default))]),
              ),
            );
            setError(null);
          }}
        >
          <SelectTrigger size="sm" className="min-w-0" id={fid("style")}>
            <SelectValue />
          </SelectTrigger>
          <SelectPopup>
            {styleItems.map((s) => (
              <SelectItem key={s.value} value={s.value}>
                {s.label}
              </SelectItem>
            ))}
          </SelectPopup>
        </Select>
      </Field>
      <Field label="Board" id={fid("board")} className="col-span-12 @[30rem]:col-span-6">
        <Select items={boardItems} value={p.board} onValueChange={(v) => v !== null && setP({ ...p, board: v })}>
          <SelectTrigger size="sm" className="min-w-0" id={fid("board")}>
            <SelectValue />
          </SelectTrigger>
          <SelectPopup>
            {boardItems.map((b) => (
              <SelectItem key={b.value} value={b.value}>
                {b.label}
              </SelectItem>
            ))}
          </SelectPopup>
        </Select>
      </Field>
      <Field label="Inside length" id={fid("length")} className="col-span-6 @[30rem]:col-span-2">
        <Input size="sm" id={fid("length")} type="text" autoComplete="off" value={dims.length} onChange={num("length")} />
      </Field>
      <Field label="Inside width" id={fid("width")} className="col-span-6 @[30rem]:col-span-2">
        <Input size="sm" id={fid("width")} type="text" autoComplete="off" value={dims.width} onChange={num("width")} />
      </Field>
      <Field label="Inside depth" id={fid("depth")} className="col-span-6 @[30rem]:col-span-2">
        <Input size="sm" id={fid("depth")} type="text" autoComplete="off" value={dims.depth} onChange={num("depth")} />
      </Field>
      <Field label="Units" id={fid("units")} className="col-span-6 @[30rem]:col-span-2">
        <Select
          items={unitItems}
          value={p.units}
          onValueChange={(v) => v !== null && switchUnits(v as "mm" | "in")}
        >
          <SelectTrigger size="sm" className="min-w-0" id={fid("units")}>
            <SelectValue />
          </SelectTrigger>
          <SelectPopup>
            {unitItems.map((u) => (
              <SelectItem key={u.value} value={u.value}>
                {u.label}
              </SelectItem>
            ))}
          </SelectPopup>
        </Select>
      </Field>
      <div className="col-span-12 flex items-end justify-end @[30rem]:col-span-4">
        <Button type="submit" size="sm" disabled={busy} className="w-full @[30rem]:w-auto">
          {busy && <Spinner />}
          Generate
        </Button>
      </div>
      {style?.options
        .filter((o) => o.choices)
        .map((o) => {
          const items = o.choices!.map((c) => ({ value: c.value, label: c.label }));
          return (
            <Field key={o.id} label={o.label} id={fid(o.id)} className="col-span-6 @[30rem]:col-span-3">
              <Select
                items={items}
                value={String(options[o.id])}
                onValueChange={(v) => v !== null && setP({ ...p, options: { ...options, [o.id]: v } })}
              >
                <SelectTrigger size="sm" className="min-w-0" id={fid(o.id)} title={o.description}>
                  <SelectValue />
                </SelectTrigger>
                <SelectPopup>
                  {items.map((c) => (
                    <SelectItem key={c.value} value={c.value}>
                      {c.label}
                    </SelectItem>
                  ))}
                </SelectPopup>
              </Select>
            </Field>
          );
        })}
      {style?.options
        .filter((o) => !o.choices && numberShown(o.id))
        .map((o) => (
          <Field key={o.id} label={`${o.label} (in)`} id={fid(o.id)} className="col-span-6 @[30rem]:col-span-3">
            <Input
              size="sm"
              id={fid(o.id)}
              type="text"
              autoComplete="off"
              title={o.description}
              value={numText[o.id] ?? fmtIn(Number(o.default))}
              onChange={(e) => setNumText({ ...numText, [o.id]: e.target.value })}
            />
          </Field>
        ))}
      {error && (
        <p role="alert" className="col-span-12 text-destructive-foreground text-xs wrap-anywhere">
          {error}
        </p>
      )}
    </form>
  );
}

/** The current option values the next style also has. */
function pick(options: Record<string, OptionValue>, style: StyleInfo | undefined): Record<string, OptionValue> {
  return Object.fromEntries(Object.entries(options).filter(([id]) => style?.options.some((o) => o.id === id)));
}

/** Multi-up sheet layout view inside the preview pane: shows the committed sheet layout
 *  (sheet, ups, margins, yield) and lets the designer compute/pick layouts directly. */
function LayoutView({
  design,
  shownPartId,
  presses,
  sessionId,
  fitToken,
  onFit,
  onUpdated,
}: {
  design: Design;
  shownPartId: string;
  presses: PressInfo[];
  sessionId: string;
  fitToken: number;
  onFit: () => void;
  onUpdated: (design: Design) => void;
}) {
  const layouts: SheetLayout[] = design.sheet_layouts ?? [];
  const active: SheetLayout | null = layouts.find((l) => l.part_ids.includes(shownPartId)) ?? layouts[0] ?? null;

  const [press, setPress] = useState(presses[1]?.name ?? presses[0]?.name ?? "Flatbed 60 x 46");
  const [allowRot, setAllowRot] = useState(true);
  const [commonLine, setCommonLine] = useState(true);
  const [pickerOpen, setPickerOpen] = useState(!active);
  const [busy, setBusy] = useState(false);
  const [candidates, setCandidates] = useState<SheetLayoutCandidate[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setCandidates(null);
    setError(null);
    if (active) setPickerOpen(false);
  }, [design.design_id, design.revision, active?.id]);

  const compute = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await request("sheet_layout.compute", {
        session_id: sessionId,
        part: shownPartId,
        press,
        max_ups: 48,
        allow_rotation: allowRot,
        common_line: commonLine,
      });
      setCandidates(res.candidates);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const commit = async (cid: string) => {
    setBusy(true);
    setError(null);
    try {
      const next = await request("sheet_layout.choose", { session_id: sessionId, candidate_id: cid });
      setCandidates(null);
      setPickerOpen(false);
      onUpdated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (lid: string) => {
    setBusy(true);
    setError(null);
    try {
      const next = await request("sheet_layout.remove", { session_id: sessionId, layout_id: lid });
      setPickerOpen(true);
      onUpdated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const pressItems = (presses.length
    ? presses.map((p) => ({ value: p.name, label: p.name }))
    : [
        { value: "Flatbed 60 x 46", label: "Flatbed 60 x 46" },
        { value: "Bausse 44 x 33", label: "Bausse 44 x 33" },
        { value: "Pioneer 120 x 100", label: "Pioneer 120 x 100" },
        { value: "Jumbo 66 x 190", label: "Jumbo 66 x 190" },
      ]);

  return (
    <div className="flex h-full flex-col">
      {/* Compact metrics / controls header */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-card/90 px-3 py-2 text-xs">
        {active ? (
          <>
            <Badge variant={STATUS_BADGE[active.overall]} className="uppercase">
              {active.ups}-up
            </Badge>
            <span className="font-medium">
              {fmtIn(active.sheet_in.width)} × {fmtIn(active.sheet_in.height)} in
            </span>
            <span className="text-muted-foreground">
              · {active.yield_pct.toFixed(1)}% yield · {active.press ?? "Custom sheet"}
              {active.common_line ? ` · ${active.shared_cut_count} shared cuts` : ""}
            </span>
            <span className="flex-1" />
            <Button size="xs" variant="outline" onClick={() => setPickerOpen((o) => !o)} disabled={busy}>
              {pickerOpen ? "Hide options" : "Recompute…"}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => void remove(active.id)} disabled={busy}>
              Remove
            </Button>
          </>
        ) : (
          <span className="text-muted-foreground">
            No multi-up layout committed yet. Compute one below or ask in chat (<code className="font-mono">layout_sheet</code>).
          </span>
        )}
      </div>

      {/* Interactive compute bar */}
      {(pickerOpen || !active) && (
        <div className="flex shrink-0 flex-col gap-2 border-b bg-background/60 px-3 py-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <Select items={pressItems} value={press} onValueChange={(v) => v && setPress(v)}>
              <SelectTrigger className="h-7 min-w-44 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectPopup>
                {pressItems.map((p) => (
                  <SelectItem key={p.value} value={p.value}>
                    {p.label}
                  </SelectItem>
                ))}
              </SelectPopup>
            </Select>
            <Label className="h-7 cursor-pointer gap-1.5 font-normal text-xs">
              <Checkbox className="sm:size-3.5" checked={allowRot} onCheckedChange={setAllowRot} />
              180° nesting
            </Label>
            <Label className="h-7 cursor-pointer gap-1.5 font-normal text-xs">
              <Checkbox className="sm:size-3.5" checked={commonLine} onCheckedChange={setCommonLine} />
              Common-line
            </Label>
            <Button size="xs" variant="secondary" disabled={busy} onClick={() => void compute()}>
              {busy && <Spinner size="sm" />}
              Compute layout
            </Button>
          </div>
          {error && <p className="text-destructive-foreground wrap-anywhere">{error}</p>}
          {candidates && candidates.length > 0 && (
            <div className="scroll-thin grid max-h-44 gap-1.5 overflow-y-auto sm:grid-cols-2">
              {candidates.map((c) => (
                <div key={c.id} className="flex items-center justify-between gap-2 rounded-md border bg-card p-2">
                  <div className="min-w-0">
                    <div className="font-medium">
                      {c.ups}-up ({c.cols} × {c.rows}) · {c.yield_pct.toFixed(1)}%
                    </div>
                    <div className="truncate text-[11px] text-muted-foreground">
                      {fmtIn(c.sheet_in.width)} × {fmtIn(c.sheet_in.height)} in · {c.mode.replaceAll("_", " ")}
                    </div>
                  </div>
                  <Button size="xs" variant="outline" disabled={busy} onClick={() => void commit(c.id)}>
                    Use
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Sheet canvas or placeholder */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        {active && active.cf2 ? (
          <>
            <LayoutCanvas layout={active} fitToken={fitToken} />
            <div className="absolute bottom-3 left-3 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-popover/90 py-1 pr-1 pl-2.5 text-xs shadow-sm backdrop-blur-sm">
              <span>Gripper {fmtIn(active.margins_in.gripper_in)}"</span>
              <span>Trim {fmtIn(active.margins_in.trim_left_in)}"</span>
              <span>Gutter {fmtIn(active.margins_in.gutter_in)}"</span>
              <span className="text-muted-foreground">(provisional)</span>
              <Tip label="Fit sheet to view">
                <Button variant="ghost" size="icon-xs" onClick={onFit} aria-label="Fit layout">
                  <ScanIcon />
                </Button>
              </Tip>
            </div>
          </>
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-muted-foreground text-xs">
            <LayoutGridIcon className="size-7 opacity-40" />
            <p>Choose a press above and click Compute layout to step-and-repeat this part on a die board.</p>
          </div>
        )}
      </div>
    </div>
  );
}
