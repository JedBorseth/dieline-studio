import { CircleAlertIcon, FileSearchIcon, FileOutputIcon } from "lucide-react";
import { useRef, useState } from "react";

import { type CodeDraft, readBackRows, RULE_CODE_KEYS } from "../lib/fixture";
import { request } from "../lib/engine";
import type { FixtureReadBack } from "../lib/protocol";
import { Alert, AlertDescription } from "./ui/alert";
import { Button } from "./ui/button";
import { Checkbox } from "./ui/checkbox";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Spinner } from "./ui/spinner";

interface Props {
  drafts: Record<string, CodeDraft>;
  onDrafts: (d: Record<string, CodeDraft>) => void;
}

/** The import and cut fixture (docs/IMPORT-FIXTURE.md): write the test files, read back what
 *  ArtiosCAD exported, and record the confirmed codes. Recording a code doesn't unblock an export. */
export function FixturePanel({ drafts, onDrafts }: Props) {
  const [busy, setBusy] = useState<"write" | "read" | null>(null);
  const [written, setWritten] = useState<{ cf2: string; dxf: string; checklist: string } | null>(null);
  const [readBack, setReadBack] = useState<{ name: string; result: FixtureReadBack } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const write = async () => {
    setBusy("write");
    setError(null);
    try {
      setWritten((await request("fixture.write", {})).files);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const read = async (file: File) => {
    setBusy("read");
    setError(null);
    try {
      const text = await file.text();
      setReadBack({ name: file.name, result: await request("fixture.read_back", { text, name: file.name }) });
    } catch (err) {
      setError(`Couldn't read ${file.name}: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const set = (key: string, patch: Partial<CodeDraft>) => onDrafts({ ...drafts, [key]: { ...drafts[key], ...patch } });

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <span className="font-medium text-sm">Import and cut test</span>
        <p className="text-muted-foreground text-xs">
          Proves the codes for perforation, reverse crease, partial cut and mixed pointage in ArtiosCAD and on the
          sample table. Follow the checklist written with the files. Those exports stay blocked until the codes
          are confirmed and wired into the exporters.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" disabled={busy !== null} onClick={() => void write()}>
          {busy === "write" ? <Spinner /> : <FileOutputIcon />}
          Write import test files
        </Button>
        <Button variant="outline" size="sm" disabled={busy !== null} onClick={() => fileRef.current?.click()}>
          {busy === "read" ? <Spinner /> : <FileSearchIcon />}
          Read back ArtiosCAD export…
        </Button>
        <input
          ref={fileRef}
          type="file"
          accept=".cf2,.CF2,.dxf,.DXF"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void read(f);
            e.target.value = "";
          }}
        />
      </div>
      {written && (
        <div className="rounded-md border bg-muted/40 px-2.5 py-2 text-xs">
          <p className="mb-1 font-medium">Written:</p>
          <ul className="flex flex-col gap-0.5 text-muted-foreground">
            {[written.cf2, written.dxf, written.checklist].map((p) => (
              <li key={p} className="wrap-anywhere font-mono">
                {p}
              </li>
            ))}
          </ul>
        </div>
      )}
      {readBack && (
        <div className="rounded-md border bg-muted/40 px-2.5 py-2 text-xs">
          <p className="mb-1 font-medium wrap-anywhere">
            {readBack.name} ({readBack.result.format.toUpperCase()})
          </p>
          <ul className="flex flex-col gap-0.5">
            {readBackRows(readBack.result).map((r) => (
              <li key={r.item} className="flex gap-2">
                <span className="w-8 shrink-0 font-medium">{r.item}</span>
                <span className="min-w-0 wrap-anywhere text-muted-foreground">{r.text}</span>
              </li>
            ))}
          </ul>
          {(readBack.result.unmatched_records ?? readBack.result.unmatched_entities ?? 0) > 0 && (
            <p className="mt-1 text-muted-foreground">
              {readBack.result.unmatched_records ?? readBack.result.unmatched_entities} outside the test items (the
              sheet's outline, or a moved sheet).
            </p>
          )}
        </div>
      )}
      {error && (
        <Alert variant="error">
          <CircleAlertIcon />
          <AlertDescription className="wrap-anywhere">{error}</AlertDescription>
        </Alert>
      )}
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium">Confirmed codes</span>
        {RULE_CODE_KEYS.map(({ key, label, pointage }) => {
          const d = drafts[key];
          return (
            <div key={key} className="grid grid-cols-[minmax(0,9rem)_4rem_minmax(0,1fr)_auto] items-center gap-1.5">
              <Label htmlFor={`code-${key}`} className="text-xs font-normal">
                {label}
              </Label>
              <Input
                id={`code-${key}`}
                size="sm"
                inputMode="numeric"
                placeholder={pointage ? "pt" : "code"}
                aria-label={`${label} ${pointage ? "pointage" : "code"}`}
                value={pointage ? d.pointage : d.code}
                onChange={(e) => set(key, pointage ? { pointage: e.target.value } : { code: e.target.value })}
              />
              <Input
                size="sm"
                placeholder="where it came from"
                aria-label={`${label} note`}
                value={d.note}
                onChange={(e) => set(key, { note: e.target.value })}
              />
              <Label className="cursor-pointer gap-1 text-xs font-normal">
                <Checkbox checked={d.verified} onCheckedChange={(checked) => set(key, { verified: checked })} />
                confirmed
              </Label>
            </div>
          );
        })}
        <p className="text-muted-foreground text-xs">
          Tick confirmed only once the sheet has both imported and cut correctly. Saved with Settings.
        </p>
      </div>
    </div>
  );
}
