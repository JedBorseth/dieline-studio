import {
  ArrowUpIcon,
  BrainIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  CircleCheckIcon,
  CircleXIcon,
  CpuIcon,
  DiamondIcon,
  InfoIcon,
  KeyRoundIcon,
  Maximize2Icon,
  SquareIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "lucide-react";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import Markdown, { type Components, defaultUrlTransform } from "react-markdown";

import { formatToolLabel } from "../lib/chat";
import { focusFeature, keepFeatureLinks, parseFeatureHref } from "../lib/features";
import type { LayoutCandidate, OverallStatus, Settings, SheetLayoutCandidate } from "../lib/protocol";
import { fmtIn } from "../lib/units";
import type { ChatItem, Session } from "../lib/store";
import { cn } from "../lib/utils";
import { Tip } from "./Tip";
import { Alert, AlertDescription, AlertTitle } from "./ui/alert";
import { Badge } from "./ui/badge";
import { Button, InlineButton } from "./ui/button";
import { Collapsible, CollapsiblePanel, CollapsibleTrigger } from "./ui/collapsible";
import { Dialog, DialogHeader, DialogPanel, DialogPopup, DialogTitle } from "./ui/dialog";
import { Spinner } from "./ui/spinner";
import { Textarea } from "./ui/textarea";

interface Props {
  session: Session;
  settings: Settings | null;
  engineError: string | null;
  onSend: (text: string) => void;
  onStop: () => void;
  onOpenSettings: () => void;
  /** The designer clicked a layout candidate's card; rejects with the engine's reason (e.g. expired). */
  onChooseLayout?: (candidateId: string) => Promise<void>;
  /** The designer clicked a multi-up sheet-layout candidate card. */
  onChooseSheetLayout?: (candidateId: string) => Promise<void>;
  /** The designer approved an artwork import on its card; rejects with the engine's reason. */
  onApproveImport?: (importId: string, withoutUnsupported: boolean) => Promise<void>;
}

const SUGGESTIONS = [
  "RSC shipping box, inside 300 × 200 × 150 mm, C-flute 32 ECT",
  "12 × 10 × 8 in regular slotted box in B-flute",
  "What styles and boards can you make?",
];

export const STATUS_BADGE: Record<OverallStatus, "success" | "warning" | "error"> = {
  pass: "success",
  warn: "warning",
  fail: "error",
};

export function ChatPanel({
  session,
  settings,
  engineError,
  onSend,
  onStop,
  onOpenSettings,
  onChooseLayout,
  onChooseSheetLayout,
  onApproveImport,
}: Props) {
  const listRef = useRef<HTMLDivElement>(null);
  const pinnedToBottomRef = useRef(true);
  const [lightbox, setLightbox] = useState<{ src: string; title: string } | null>(null);

  useEffect(() => {
    const el = listRef.current;
    if (el && pinnedToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [session.items]);

  const handleScroll = () => {
    const el = listRef.current;
    if (!el) return;
    pinnedToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 64;
  };

  const handleSend = (text: string) => {
    pinnedToBottomRef.current = true;
    onSend(text);
  };

  const cli = settings?.provider === "claude_cli";
  const modelLabel = cli
    ? `${settings?.claude_models?.find((m) => m.id === settings.claude_model)?.label ?? settings?.claude_model} · Claude Code`
    : (settings?.models.find((m) => m.id === settings.model)?.label ?? settings?.model);
  const needsSetup = settings && (cli ? !settings.claude_cli_resolved : !settings.has_api_key);

  return (
    <section className="flex min-w-0 flex-1 flex-col bg-background">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b px-5">
        <h1 className="truncate font-medium text-sm">{session.title}</h1>
        {session.busy && <Spinner size="sm" tone="muted" />}
      </header>

      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto" ref={listRef} onScroll={handleScroll}>
        <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col gap-4 px-5 py-6">
          {engineError && (
            <Alert variant="error" controlAlignment="first-line">
              <CircleAlertIcon />
              <AlertTitle>Can't reach the engine</AlertTitle>
              <AlertDescription>
                <span className="wrap-anywhere">{engineError}</span>
                <span className="text-xs">
                  Desktop app: the sidecar failed to start. Browser dev: run the Vite dev server.
                </span>
              </AlertDescription>
            </Alert>
          )}
          {needsSetup && (
            <Alert variant="info" controlAlignment="first-line">
              <KeyRoundIcon />
              <AlertDescription className="block">
                {cli
                  ? "Chat needs Claude Code installed and signed in on this PC (run claude once in a terminal)."
                  : "Chat needs an OpenRouter API key."}{" "}
                <InlineButton className="text-primary [--inline-button-text-align:start] [--inline-button-white-space:normal]" onClick={onOpenSettings}>
                  {cli ? "Check Settings" : "Add one in Settings"}
                </InlineButton>
                . The parameter form in the preview pane works without one.
              </AlertDescription>
            </Alert>
          )}
          {session.items.length === 0 ? (
            <EmptyState busy={session.busy} onSend={handleSend} />
          ) : (
            session.items.map((item) => (
              <Item
                key={item.id}
                item={item}
                onInspectImage={setLightbox}
                onChooseLayout={onChooseLayout}
                onChooseSheetLayout={onChooseSheetLayout}
                onApproveImport={onApproveImport}
              />
            ))
          )}
          {session.busy && (
            <div className="flex items-center gap-2 text-muted-foreground text-sm">
              <Spinner size="sm" />
              Working…
            </div>
          )}
        </div>
      </div>

      <Composer
        busy={session.busy}
        onSend={handleSend}
        onStop={onStop}
        modelLabel={modelLabel ?? "…"}
        effort={modelLabel ? settings?.effort : undefined}
        onModelClick={onOpenSettings}
      />
      {lightbox && <ImageLightbox src={lightbox.src} title={lightbox.title} onClose={() => setLightbox(null)} />}
    </section>
  );
}

function EmptyState({ busy, onSend }: { busy: boolean; onSend: (text: string) => void }) {
  return (
    <div className="my-auto flex flex-col items-center gap-5 py-10 text-center">
      <span className="flex size-11 items-center justify-center rounded-xl border bg-card text-primary shadow-xs">
        <DiamondIcon className="size-5" />
      </span>
      <div className="flex flex-col gap-1.5">
        <h2 className="font-semibold text-lg tracking-tight">Describe the box</h2>
        <p className="max-w-md text-muted-foreground text-sm">
          The engine draws the dieline; the model only picks the parameters.
        </p>
      </div>
      <div className="flex max-w-xl flex-wrap justify-center gap-2">
        {SUGGESTIONS.map((s) => (
          <Button
            key={s}
            variant="outline"
            size="sm-multiline"
            className="max-w-full rounded-[1.25rem] font-normal before:rounded-[calc(1.25rem-1px)]"
            onClick={() => onSend(s)}
            disabled={busy}
          >
            {s}
          </Button>
        ))}
      </div>
    </div>
  );
}

const Item = memo(function Item({
  item,
  onInspectImage,
  onChooseLayout,
  onChooseSheetLayout,
  onApproveImport,
}: {
  item: ChatItem;
  onInspectImage: (img: { src: string; title: string }) => void;
  onChooseLayout?: (candidateId: string) => Promise<void>;
  onChooseSheetLayout?: (candidateId: string) => Promise<void>;
  onApproveImport?: (importId: string, withoutUnsupported: boolean) => Promise<void>;
}) {
  switch (item.kind) {
    case "user":
      return (
        <div className="max-w-[80%] self-end whitespace-pre-wrap rounded-2xl rounded-br-md bg-secondary px-3.5 py-2 wrap-anywhere">
          {item.text}
        </div>
      );
    case "assistant":
      return (
        <div className="flex max-w-full flex-col gap-2">
          {item.thinking && (
            <Collapsible>
              <CollapsibleTrigger className="group flex items-center gap-1.5 rounded-md text-muted-foreground text-xs outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                <BrainIcon className="size-3.5" />
                Reasoning
                <ChevronRightIcon className="size-3.5 transition-transform group-data-panel-open:rotate-90" />
              </CollapsibleTrigger>
              <CollapsiblePanel>
                <div className="mt-2 whitespace-pre-wrap border-l-2 pl-3 text-muted-foreground text-xs leading-relaxed">
                  {item.thinking}
                </div>
              </CollapsiblePanel>
            </Collapsible>
          )}
          {item.text && (
            <div className="markdown">
              <Markdown components={MARKDOWN} urlTransform={(url) => keepFeatureLinks(url, defaultUrlTransform)}>
                {item.text}
              </Markdown>
            </div>
          )}
        </div>
      );
    case "tool":
      return (
        <>
          <ToolCard item={item} onInspectImage={onInspectImage} />
          {item.name === "create_partition" && item.status === "done" && onChooseLayout && (
            <LayoutCards result={item.result} onChoose={onChooseLayout} />
          )}
          {item.name === "layout_sheet" && item.status === "done" && onChooseSheetLayout && (
            <SheetLayoutCards result={item.result} onChoose={onChooseSheetLayout} />
          )}
          {item.name === "set_artwork" && item.status === "done" && onApproveImport && (
            <ImportCard result={item.result} onApprove={onApproveImport} />
          )}
        </>
      );
    case "notice":
      return (
        <Alert variant={item.tone === "error" ? "error" : "info"} controlAlignment="first-line">
          {item.tone === "error" ? <CircleAlertIcon /> : <InfoIcon />}
          <AlertDescription className="block wrap-anywhere">{item.text}</AlertDescription>
        </Alert>
      );
  }
});

/** An artwork import waiting for the designer: what will be cut (the picture above), what the file
 *  has that wasn't read, and the approval only the designer can give. */
export interface PendingImport {
  id: string;
  file: string;
  format: string;
  outlines: number;
  units: string;
  unsupported: string[];
  notes: string[];
}

export function pendingImport(result: unknown): PendingImport | null {
  const imp = (result as { import?: PendingImport } | undefined)?.import;
  return imp && typeof imp.id === "string" && Array.isArray(imp.unsupported) ? imp : null;
}

function ImportCard({
  result,
  onApprove,
}: {
  result: unknown;
  onApprove: (importId: string, withoutUnsupported: boolean) => Promise<void>;
}) {
  const imp = pendingImport(result);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!imp) return null;
  const without = imp.unsupported.length > 0;
  const approve = async () => {
    setBusy(true);
    setError(null);
    try {
      await onApprove(imp.id, without);
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className={cn("flex flex-col gap-2 rounded-lg border bg-card p-3 text-xs shadow-xs/5", done && "border-success/60")}>
      <div className="flex items-baseline gap-2">
        <span className="font-medium text-sm">Import {imp.file}?</span>
        <span className="text-muted-foreground">
          {imp.format.toUpperCase()}, {imp.outlines} outline{imp.outlines === 1 ? "" : "s"}, units {imp.units}
        </span>
      </div>
      <p className="text-muted-foreground">
        The picture above shows what would be cut: shaded areas drop out, white stays board. Nothing is added until you
        approve it.
      </p>
      {imp.notes.length > 0 && (
        <ul className="list-disc pl-4 text-warning-foreground">
          {imp.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      {without && (
        <div>
          <p className="font-medium">Not imported (this importer can't read it):</p>
          <ul className="list-disc pl-4">
            {imp.unsupported.map((u) => (
              <li key={u}>{u}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="flex items-center gap-2">
        <Button size="xs" variant={done ? "outline" : "secondary"} disabled={busy || done} onClick={() => void approve()}>
          {busy ? <Spinner size="sm" /> : null}
          {done ? "Imported" : without ? "Import without the unsupported content" : "Import it"}
        </Button>
      </div>
      {error && <p className="text-destructive-foreground wrap-anywhere">{error}</p>}
    </div>
  );
}

/** Product-mode layout candidates as cards: the designer's click is the normal way to choose one. */
function LayoutCards({ result, onChoose }: { result: unknown; onChoose: (candidateId: string) => Promise<void> }) {
  const candidates = (result as { candidates?: LayoutCandidate[] } | undefined)?.candidates;
  const [busy, setBusy] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!Array.isArray(candidates) || candidates.length === 0) return null;
  const choose = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await onChoose(id);
      setChosen(id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="flex flex-col gap-2" role="group" aria-label="Layout candidates">
      <div className="grid gap-2 sm:grid-cols-2">
        {candidates.map((c) => (
          <div
            key={c.id}
            className={cn(
              "flex flex-col gap-1.5 rounded-lg border bg-card p-3 text-xs shadow-xs/5",
              chosen === c.id && "border-success/60",
            )}
          >
            <div className="flex items-baseline gap-2">
              <span className="font-mono text-muted-foreground">{c.id}</span>
              <span className="font-medium text-sm">{c.cells.replace(" x ", " × ")} cells</span>
              {c.spare_cells > 0 && (
                <span className="text-muted-foreground">
                  {c.spare_cells} spare
                </span>
              )}
              {c.grid_cells && (
                <span className="text-muted-foreground">in a {c.grid_cells.replace(" x ", " × ")} grid with air cells</span>
              )}
              {c.degenerate && <Badge variant="warning">no slots</Badge>}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 tabular-nums">
              <dt className="text-muted-foreground">Cell</dt>
              <dd>
                {fmtIn(c.cell_in.long)} × {fmtIn(c.cell_in.short)} in
              </dd>
              <dt className="text-muted-foreground">Box inside</dt>
              <dd>
                {fmtIn(c.box_inside_in.long)} × {fmtIn(c.box_inside_in.short)} in
              </dd>
              <dt className="text-muted-foreground">Pieces</dt>
              <dd>
                {c.pieces.map((p) => `${p.quantity} × ${fmtIn(p.length_in)}`).join(", ")} in
              </dd>
              <dt className="text-muted-foreground">Sheet</dt>
              <dd>≈ {c.sheet_usage_sqft_estimate.toFixed(2)} sq ft (estimate)</dd>
            </dl>
            <Button
              size="xs"
              variant={chosen === c.id ? "outline" : "secondary"}
              disabled={busy !== null || chosen !== null}
              onClick={() => void choose(c.id)}
            >
              {busy === c.id ? <Spinner size="sm" /> : null}
              {chosen === c.id ? "Chosen" : "Use this layout"}
            </Button>
          </div>
        ))}
      </div>
      {error && <p className="text-destructive-foreground text-xs wrap-anywhere">{error}</p>}
      <p className="text-muted-foreground text-[11px]">
        Not calibrated: partition allowances are industry defaults. Cards expire when the design changes.
      </p>
    </div>
  );
}

/** Multi-up sheet layout candidates as cards: the designer picks one to commit onto the design. */
function SheetLayoutCards({
  result,
  onChoose,
}: {
  result: unknown;
  onChoose: (candidateId: string) => Promise<void>;
}) {
  const candidates = (result as { candidates?: SheetLayoutCandidate[] } | undefined)?.candidates;
  const [busy, setBusy] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (!Array.isArray(candidates) || candidates.length === 0) return null;
  const isDry = candidates.every((c) => c.id.startsWith("dry_"));
  const choose = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await onChoose(id);
      setChosen(id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="flex flex-col gap-2" role="group" aria-label="Sheet layout candidates">
      <div className="grid gap-2 sm:grid-cols-2">
        {candidates.map((c) => (
          <div
            key={c.id}
            className={cn(
              "flex flex-col gap-1.5 rounded-lg border bg-card p-3 text-xs shadow-xs/5",
              chosen === c.id && "border-success/60",
            )}
          >
            <div className="flex flex-wrap items-baseline gap-1.5">
              <span className="font-mono text-muted-foreground">{c.id}</span>
              <span className="font-medium text-sm">{c.ups}-up</span>
              <span className="text-muted-foreground">
                ({c.cols} × {c.rows})
              </span>
              <Badge variant="success" size="sm">
                {c.yield_pct.toFixed(1)}% yield
              </Badge>
              {c.common_line && (
                <Badge variant="info" size="sm">
                  shared cut
                </Badge>
              )}
            </div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 tabular-nums">
              <dt className="text-muted-foreground">Sheet</dt>
              <dd>
                {fmtIn(c.sheet_in.width)} × {fmtIn(c.sheet_in.height)} in
              </dd>
              <dt className="text-muted-foreground">Press</dt>
              <dd>{c.press ?? "Custom sheet"}</dd>
              <dt className="text-muted-foreground">Mode</dt>
              <dd>
                {c.mode.replaceAll("_", " ")} · flute {c.sheet_flute.toUpperCase()}
              </dd>
              {c.shared_cut_count > 0 && (
                <>
                  <dt className="text-muted-foreground">Shared cuts</dt>
                  <dd>
                    {c.shared_cut_count} ({fmtIn(c.shared_cut_length_in)} in saved)
                  </dd>
                </>
              )}
            </dl>
            {!isDry && (
              <Button
                size="xs"
                variant={chosen === c.id ? "outline" : "secondary"}
                disabled={busy !== null || chosen !== null}
                onClick={() => void choose(c.id)}
              >
                {busy === c.id ? <Spinner size="sm" /> : null}
                {chosen === c.id ? "Committed" : "Use this layout"}
              </Button>
            )}
          </div>
        ))}
      </div>
      {error && <p className="text-destructive-foreground text-xs wrap-anywhere">{error}</p>}
      <p className="text-muted-foreground text-[11px]">
        Provisional trim, gripper and gutter margins. Cards expire when the design changes.
      </p>
    </div>
  );
}

function ToolCard({
  item,
  onInspectImage,
}: {
  item: Extract<ChatItem, { kind: "tool" }>;
  onInspectImage: (img: { src: string; title: string }) => void;
}) {
  const [open, setOpen] = useState(false);
  const label = formatToolLabel(item.name, item.input, item.result);
  const overall = (item.result as { overall?: OverallStatus } | undefined)?.overall;
  const error = item.status === "error" ? (item.result as { error?: string } | undefined)?.error : undefined;
  // Format JSON lazily only when the collapsible panel is open so large read_file/get_geometry
  // payloads never re-serialize during streaming.
  const formattedResult = useMemo(
    () => (open && item.result !== undefined ? JSON.stringify(item.result, null, 2) : null),
    [open, item.result],
  );
  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className={cn(
        "rounded-lg border bg-card text-sm shadow-xs/5",
        item.status === "error" && "border-destructive/30",
      )}
    >
      <CollapsibleTrigger className="group flex h-9 w-full items-center gap-2.5 rounded-lg px-3 text-left outline-none hover:bg-accent/40 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset">
        {item.status === "running" ? (
          <Spinner size="sm" className="text-primary" />
        ) : item.status === "error" ? (
          <CircleXIcon className="size-3.5 shrink-0 text-destructive" />
        ) : (
          <CircleCheckIcon className="size-3.5 shrink-0 text-success" />
        )}
        <span className="min-w-0 flex-1 truncate font-mono text-xs" title={label}>
          {label}
        </span>
        {overall ? (
          <Badge variant={STATUS_BADGE[overall]} className="shrink-0 uppercase tracking-wide">
            {overall}
          </Badge>
        ) : item.status === "error" ? (
          <Badge variant="error" className="shrink-0 uppercase tracking-wide">
            error
          </Badge>
        ) : null}
        <ChevronRightIcon className="size-3.5 shrink-0 text-muted-foreground transition-transform group-data-panel-open:rotate-90" />
      </CollapsibleTrigger>
      {item.image && (
        // What the model looked at, so the designer can see what it checked.
        // Uses an in-app lightbox instead of <a href="data:..."> (blocked by Chromium/WebView2).
        <div className="border-t p-2">
          <button
            type="button"
            onClick={() => onInspectImage({ src: item.image!, title: label })}
            aria-label={`Inspect image full size: ${label}`}
            className="group/img relative block w-full cursor-zoom-in rounded border bg-white outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <img
              src={item.image}
              alt={`What the model saw: ${label}`}
              loading="lazy"
              decoding="async"
              className="mx-auto max-h-56 max-w-full w-auto rounded object-contain"
            />
            <span className="pointer-events-none absolute right-1.5 bottom-1.5 inline-flex items-center gap-1 rounded bg-black/65 px-1.5 py-0.5 text-[10px] text-white opacity-0 transition-opacity group-hover/img:opacity-100 group-focus-visible/img:opacity-100">
              <Maximize2Icon className="size-2.5" />
              Inspect
            </span>
          </button>
        </div>
      )}
      {!item.image && item.imageCleared && (
        <div className="border-t px-3 py-1.5 text-muted-foreground text-xs">
          Earlier preview cleared to save memory.
        </div>
      )}
      <CollapsiblePanel>
        {error && <div className="border-t px-3 py-2 text-destructive-foreground text-xs wrap-anywhere">{error}</div>}
        {formattedResult !== null && (
          <pre className="scroll-thin m-0 max-h-60 overflow-auto border-t px-3 py-2 font-mono text-[11px] leading-relaxed text-muted-foreground">
            {formattedResult}
          </pre>
        )}
      </CollapsiblePanel>
    </Collapsible>
  );
}

function ImageLightbox({ src, title, onClose }: { src: string; title: string; onClose: () => void }) {
  const [actualSize, setActualSize] = useState(false);
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogPopup className="max-w-[92vw] sm:max-w-[90vw]">
        <DialogHeader className="flex-row items-center justify-between gap-3 pr-12">
          <DialogTitle className="truncate font-mono text-sm" title={title}>
            {title}
          </DialogTitle>
          <Button
            variant="outline"
            size="xs"
            onClick={() => setActualSize((v) => !v)}
            aria-pressed={actualSize}
          >
            {actualSize ? <ZoomOutIcon /> : <ZoomInIcon />}
            {actualSize ? "Fit to window" : "100% size"}
          </Button>
        </DialogHeader>
        <DialogPanel className="p-3 pt-0">
          <div className="scroll-thin max-h-[78vh] overflow-auto rounded-lg border bg-white p-2">
            <img
              src={src}
              alt={`What the model saw: ${title}`}
              className={cn(
                "mx-auto block",
                actualSize ? "max-w-none" : "max-h-[74vh] max-w-full object-contain",
              )}
            />
          </div>
        </DialogPanel>
      </DialogPopup>
    </Dialog>
  );
}

function Composer(props: {
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  modelLabel: string;
  effort?: string;
  onModelClick: () => void;
}) {
  const [text, setText] = useState("");

  const submit = () => {
    const t = text.trim();
    if (!t || props.busy) return;
    props.onSend(t);
    setText("");
  };

  return (
    <div className="mx-auto w-full max-w-3xl shrink-0 px-5 pb-5">
      <div className="@container rounded-2xl border bg-card shadow-sm transition-[border-color,box-shadow] focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/15 dark:shadow-black/30">
        {/* field-sizing: content grows the textarea with its text, up to max-h-64. */}
        <Textarea
          unstyled
          className="block px-1.5 pt-2 [&_textarea]:resize-none [&_textarea]:placeholder:text-placeholder"
          value={text}
          placeholder="Describe a box, or ask for a change…"
          rows={1}
          aria-label="Message"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
        />
        <div className="flex items-center gap-2 px-2 pt-1 pb-2">
          <Tip label="Model and effort">
            <Button
              variant="ghost-muted"
              size="xs"
              className="min-w-0 shrink rounded-full before:rounded-full"
              onClick={props.onModelClick}
            >
              <CpuIcon />
              <span className="truncate">{props.modelLabel}</span>
              {props.effort && <span className="shrink-0 opacity-80">· {props.effort}</span>}
              <ChevronDownIcon className="opacity-60" />
            </Button>
          </Tip>
          <span className="hidden min-w-0 flex-1 truncate text-right text-muted-foreground text-xs @md:inline">
            Enter to send · Shift+Enter for a new line
          </span>
          <span className="flex-1 @md:hidden" />
          {/* One button that changes role, so keyboard focus survives Send -> Stop -> Send. */}
          <Tip label={props.busy ? "Stop" : "Send"}>
            <Button
              variant={props.busy ? "destructive" : "default"}
              size="icon-sm-pill"
              onClick={props.busy ? props.onStop : submit}
              disabled={!props.busy && !text.trim()}
              aria-label={props.busy ? "Stop" : "Send"}
            >
              {props.busy ? <SquareIcon className="size-3 fill-current" /> : <ArrowUpIcon />}
            </Button>
          </Tip>
        </div>
      </div>
    </div>
  );
}

/** `[handhole 1](feature:p1/f1)` in a reply: a chip that highlights and zooms to that feature in the preview. */
const MARKDOWN: Components = {
  a: ({ href, children, node: _node, ...rest }) => {
    const target = parseFeatureHref(href);
    if (!target) return <a href={href} {...rest}>{children}</a>;
    return (
      <button
        type="button"
        className="inline-flex items-center gap-1 rounded-md border border-dashed px-1.5 align-baseline text-[0.92em] hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        title={`Show ${target.featureId} on part ${target.partId} in the preview`}
        onClick={() => focusFeature(target)}
      >
        <DiamondIcon className="size-3" />
        {children}
      </button>
    );
  },
};
