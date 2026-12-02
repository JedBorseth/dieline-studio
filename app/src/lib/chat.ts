// Pure helpers for chat tool labels, model pricing, and path inputs (shared by UI components and unit tests).

import type { OpenRouterModel } from "./protocol";

function formatUsdPerMtok(n: number): string {
  if (Number.isInteger(n)) return `$${n}`;
  const fixed = n.toFixed(4).replace(/0+$/, "");
  const [whole, frac = ""] = fixed.split(".");
  return `$${whole}.${frac.padEnd(2, "0")}`;
}

/** Format OpenRouter per-million-token pricing, handling free (0/0), dynamic (< 0), and missing values. */
export function formatModelPrice(
  inputPerMtok: number | null | undefined,
  outputPerMtok: number | null | undefined,
): string | null {
  if (
    typeof inputPerMtok !== "number" ||
    typeof outputPerMtok !== "number" ||
    !Number.isFinite(inputPerMtok) ||
    !Number.isFinite(outputPerMtok)
  ) {
    return null;
  }
  if (inputPerMtok < 0 || outputPerMtok < 0) return "Dynamic pricing";
  if (inputPerMtok === 0 && outputPerMtok === 0) return "Free";
  return `${formatUsdPerMtok(inputPerMtok)}/${formatUsdPerMtok(outputPerMtok)} per M tokens in/out`;
}

/** Format the helper line below the Settings model input. */
export function formatModelSummary(
  chosen: OpenRouterModel | undefined,
  liveLoaded: boolean,
  fallbackLabel?: string,
): string {
  if (chosen) {
    const parts = [chosen.label];
    const price = formatModelPrice(chosen.input_per_mtok, chosen.output_per_mtok);
    if (price) parts.push(price);
    if (chosen.reasoning === false) parts.push("no reasoning effort");
    return parts.join(" · ");
  }
  if (liveLoaded) return "Not in OpenRouter's list of models with tools and image input.";
  return fallbackLabel
    ? `${fallbackLabel} · Any OpenRouter model with tool calling and image input.`
    : "Any OpenRouter model with tool calling and image input.";
}

/** Format a one-line description for a chat tool call card. */
export function formatToolLabel(
  name: string,
  input: Record<string, unknown> | null | undefined,
  result: unknown,
): string {
  const args = input ?? {};
  const str = (v: unknown) => (typeof v === "string" ? v : v === undefined || v === null ? "" : JSON.stringify(v));
  const file = (p: unknown) => {
    const s = str(p).trim();
    return s ? (s.split(/[\\/]/).pop() ?? "") : "";
  };
  const region = Array.isArray(args.region) && args.region.length === 4 ? ` · zoom ${args.region.join(", ")}` : "";

  switch (name) {
    case "create_box": {
      const { style, length, width, depth, units, board } = args as Record<string, string | number | undefined>;
      if (style !== undefined && length !== undefined && width !== undefined && depth !== undefined) {
        const dims = `${length} × ${width} × ${depth}${units ? ` ${units}` : ""}`;
        return `create_box · ${style} · ${dims}${board ? ` · ${board}` : ""}`;
      }
      return "create_box";
    }
    case "create_telescope": {
      const { length, width, depth, lid_depth, units, board, variant } = args as Record<
        string,
        string | number | undefined
      >;
      if (length !== undefined && width !== undefined && depth !== undefined) {
        const dims = `${length} × ${width} × ${depth}${units ? ` ${units}` : ""}`;
        const lidPart = lid_depth !== undefined ? ` · lid ${lid_depth}` : "";
        const kind = variant === "hsc" ? "hsc" : "side-slotted";
        return `create_telescope · ${kind} · ${dims}${lidPart}${board ? ` · ${board}` : ""}`;
      }
      return "create_telescope";
    }
    case "export_files": {
      const paths = (result as { paths?: string[] } | undefined)?.paths;
      return paths?.length ? `export_files → ${paths.join(", ")}` : "export_files";
    }
    case "build_part": {
      const preset = str(args.preset);
      const action = str(args.action);
      const structure = args.structure as { root?: { name?: string } } | undefined;
      const what = preset ? `preset ${preset}` : structure?.root?.name ? `structure from ${structure.root.name}` : "";
      return `build_part${what ? ` · ${what}` : ""}${action && action !== "replace_design" ? ` · ${action}` : ""}`;
    }
    case "list_faces":
      return `list_faces${str(args.part) ? ` · ${str(args.part)}` : ""} · panels, flaps and their edges`;
    case "create_partition": {
      const mode = str(args.input_mode);
      const cands = (result as { candidates?: unknown[] } | undefined)?.candidates;
      const cells =
        typeof args.cells_long === "number" && typeof args.cells_short === "number"
          ? ` · ${args.cells_long} × ${args.cells_short} cells`
          : "";
      const count = typeof args.count === "number" ? ` · ${args.count} items` : "";
      const tail = Array.isArray(cands) ? ` · ${cands.length} layout${cands.length === 1 ? "" : "s"} to choose from` : "";
      return `create_partition${mode ? ` · ${mode}` : ""}${cells}${count}${tail}`;
    }
    case "set_artwork": {
      const items = Array.isArray(args.items) ? (args.items as Record<string, unknown>[]) : [];
      const kinds = items.map((i) => str(i.kind) || str(i.id)).filter(Boolean);
      const removed = Array.isArray(args.remove) ? ` · remove ${args.remove.length}` : "";
      const pending = (result as { import?: unknown } | undefined)?.import ? " · waiting for your approval" : "";
      return `set_artwork${kinds.length ? ` · ${kinds.join(", ")}` : ""}${removed}${pending}`;
    }
    case "choose_layout":
      return `choose_layout${str(args.candidate_id) ? ` · ${str(args.candidate_id)}` : ""}${
        str(args.message_id) ? ` (named in ${str(args.message_id)})` : ""
      }`;
    case "layout_sheet": {
      const press = str(args.press);
      const cands = (result as { candidates?: unknown[] } | undefined)?.candidates;
      const tail = Array.isArray(cands) ? ` · ${cands.length} option${cands.length === 1 ? "" : "s"}` : "";
      return `layout_sheet${press ? ` · ${press}` : ""}${tail}`;
    }
    case "choose_sheet_layout":
      return `choose_sheet_layout${str(args.candidate_id) ? ` · ${str(args.candidate_id)}` : ""}${
        str(args.message_id) ? ` (named in ${str(args.message_id)})` : ""
      }`;
    case "remove_sheet_layout":
      return `remove_sheet_layout${str(args.layout_id) ? ` · ${str(args.layout_id)}` : ""}`;
    case "link_fit":
      return `link_fit · ${str(args.contained)} in ${str(args.container)}`;
    case "unlink_fit":
      return `unlink_fit · ${str(args.link)}`;
    case "create_stack":
      return `create_stack${Array.isArray(args.tiers) ? ` · ${args.tiers.length} tiers` : ""}${
        typeof args.pads === "number" ? ` · ${args.pads} pads` : ""
      }`;
    case "update_part":
      return `update_part${str(args.part) ? ` · ${str(args.part)}` : ""}`;
    case "remove_part":
      return `remove_part${str(args.part) ? ` · ${str(args.part)}` : ""}`;
    case "view_design": {
      const f = file(args.path);
      return `view_design${f ? ` · ${f}` : ""}${region}`;
    }
    case "get_geometry": {
      const f = file(args.path);
      const lt = str(args.line_type);
      return `get_geometry${f ? ` · ${f}` : ""}${lt ? ` · ${lt}` : ""}${region}`;
    }
    case "search_files": {
      const q = str(args.query);
      const total = (result as { total_matches?: number } | undefined)?.total_matches;
      return `search_files${q ? ` · "${q}"` : ""}${total !== undefined ? ` · ${total} found` : ""}`;
    }
    case "read_file": {
      const f = file(args.path);
      const page =
        typeof args.page === "number" && args.page > 1
          ? args.page
          : (result as { page?: number } | undefined)?.page;
      const pageSuffix = typeof page === "number" && page > 1 ? ` · p. ${page}` : "";
      return `read_file${f ? ` · ${f}` : ""}${pageSuffix}`;
    }
    case "web_search": {
      const q = str(args.query);
      const results = (result as { results?: unknown[] } | undefined)?.results;
      const count = Array.isArray(results) ? ` · ${results.length} ${results.length === 1 ? "result" : "results"}` : "";
      return `web_search${q ? ` · "${q}"` : ""}${count}`;
    }
    case "web_fetch": {
      const url = str(args.url) || str((result as { url?: unknown } | undefined)?.url);
      return `web_fetch${url ? ` · ${url}` : ""}`;
    }
    default:
      return name;
  }
}

/** Trim whitespace and strip matching surrounding double quotes (Windows Explorer "Copy as path"). */
export function cleanPathInput(raw: string): string {
  const s = raw.trim();
  if (s.length >= 2 && s.startsWith('"') && s.endsWith('"')) {
    return s.slice(1, -1).trim();
  }
  return s;
}

/** Parse a newline-separated list of folder paths. */
export function parsePathList(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map(cleanPathInput)
    .filter(Boolean);
}
