// Types for the engine's JSON-RPC protocol (engine/src/dieline_engine/rpc.py).
// Keep the two in sync.

import type { FoldScene } from "./fold";

/** A design's overall result: fail blocks export, warn needs a look. */
export type OverallStatus = "pass" | "warn" | "fail";
/** One check's result. stale counts as fail, unavailable as warn; info and not_applicable never change the overall. */
export type CheckStatus = OverallStatus | "info" | "not_applicable" | "unavailable" | "stale";

/** What a check is about: actionable (geometry, feature, fold, partition, artwork, fit) or a notice. */
export type CheckCategory =
  | "geometry"
  | "feature"
  | "fold"
  | "partition"
  | "artwork"
  | "fit"
  | "layout"
  | "machine"
  | "calibration"
  | "export";

export interface CheckResult {
  id: string;
  status: CheckStatus;
  message: string;
  category?: CheckCategory;
  part_id?: string;
  /** The feature it's about: the preview highlights it. */
  feature_id?: string;
  /** Where to zoom: [x0, y0, x1, y1] in the design's units on the flat blank. */
  region?: [number, number, number, number];
  /** Suspicious artwork: what the designer acknowledges it by, in the checks panel (never the agent). */
  ack?: string;
  acknowledged?: boolean;
}

/** A feature as stored on a part: parameters and a placement, never coordinates (engine features.py). */
export interface FeatureSpec {
  id?: string;
  kind: "handhole" | "hand_flap" | "vent" | "window" | "score" | "perforation" | "tear_strip" | "notch";
  label?: string;
  [key: string]: unknown;
}

/** Artwork as stored on a part (engine artwork.py): a source and a placement on one face. */
export interface ArtworkSpec {
  id?: string;
  kind: "shape" | "stencil_text" | "stroke_text" | "sketch" | "import";
  label?: string;
  [key: string]: unknown;
}

export type ArtworkProvenance = "library artwork" | "imported artwork" | "agent sketch";

/** A change to a standard, on one named face (engine overrides.py). Never lines or coordinates. */
export interface OverrideSpec {
  id?: string;
  kind: "flap_depth" | "flap_profile" | "remove_flap" | "cut_down";
  face: string;
  label?: string;
  depth?: number | string;
  profile?: "rounded" | "tapered";
  radius?: number | string;
  angle_deg?: number;
  cut_by?: number | string;
  remaining_height?: number | string;
  mode?: "straight" | "u_cut";
  shoulder?: number | string;
  corner_radius?: number | string;
}

/** An override as the engine applied it. stale: it can't be applied any more; it blocks export. */
export interface OverrideInfo {
  id: string;
  kind: OverrideSpec["kind"];
  label: string;
  face: string;
  status: "ok" | "stale";
  summary: string;
  reads: string[];
  writes: string[];
  removes?: string[];
  values_in?: Record<string, number>;
  reason?: string;
}

/** A feature (or a piece of artwork) as the engine resolved it on a part. stale: it no longer fits; it blocks export. */
export interface FeatureInfo {
  id: string;
  kind: FeatureSpec["kind"] | "artwork";
  label: string;
  status: "ok" | "stale";
  reason?: string;
  faces: string[];
  copies: number;
  /** In plain words: faces, size, and whether each distance runs to the edge or the centre. */
  summary: string;
  selector: unknown;
  region?: [number, number, number, number];
  copy_regions?: [number, number, number, number][];
  /** Artwork only: where it came from, whether the agent drew it, its islands and rules. */
  provenance?: ArtworkProvenance;
  agent_drawn?: boolean;
  artwork_kind?: ArtworkSpec["kind"];
  islands?: { id: string; status: string; fix: string | null; reason?: string }[];
  rules?: Record<string, number>;
}

/** One drawn segment, tagged for highlighting (design units, flat blank, y up). */
export interface SceneSegment {
  type: "cut" | "crease" | "perforation" | "score" | "annotation";
  op: string | null;
  kind: string | null;
  provenance: "structure" | "feature" | ArtworkProvenance;
  feature_id?: string;
  face_id?: string;
  /** A stale feature's ghost: drawn, never manufactured. */
  stale?: boolean;
  arc: boolean;
  start: [number, number];
  end: [number, number];
  center?: [number, number];
  clockwise?: boolean;
  full_circle?: boolean;
}

/** Whether an export target can carry the design (an unverified rule blocks it, not the design). */
export interface TargetReadiness {
  ready: boolean;
  blocking: string[];
  target?: string;
}

export type OptionValue = string | number;
type BoardSource = "artioscad" | "derived" | "nominal";

export interface BoxParams {
  style: string;
  /** Inside dimensions: numbers, or fraction strings like "14 1/8" (the engine parses them). */
  length: number | string;
  width: number | string;
  depth: number | string;
  units: "in" | "mm";
  board: string;
  options?: Record<string, OptionValue>;
  /** Features on the part, each with a stable engine-made id. The form never sends these. */
  features?: FeatureSpec[];
  /** Changes to the standard (o1, o2, ...), applied before the features. */
  overrides?: OverrideSpec[];
  /** Artwork on the part (a1, a2, ...). */
  artwork?: ArtworkSpec[];
  /** Suspicious-artwork flags the designer acknowledged. */
  acknowledged?: string[];
}

/** One piece of a slotted partition set: the set's whole spec plus which piece it is (engine partitions.py). */
export interface PartitionParams {
  style: "partition-slotted";
  units: "in" | "mm";
  board: string;
  role: string;
  /** The set's grid, rules and the inputs it came from (inches). */
  set: Record<string, unknown>;
}

/** A panel-builder part (engine builder/): its structure, or the preset that makes it. */
export interface BuilderParams {
  style: "builder";
  units: "in" | "mm";
  board: string;
  /** Panels and how they join: parameters only, never coordinates. */
  structure: Record<string, unknown>;
  preset?: { id: string; params: Record<string, unknown> };
  features?: FeatureSpec[];
  artwork?: ArtworkSpec[];
  acknowledged?: string[];
}

/** A part's parameters: a standard box, a partition piece or a builder part. */
export type PartParams = BoxParams | PartitionParams | BuilderParams;

export function isPartitionParams(p: PartParams | null | undefined): p is PartitionParams {
  return !!p && p.style === "partition-slotted";
}

export function isBuilderParams(p: PartParams | null | undefined): p is BuilderParams {
  return !!p && p.style === "builder";
}

/** Facts about a builder part (summary of a part whose params are BuilderParams). Inches. */
export interface BuilderSummary {
  style: "builder";
  board: string;
  board_source: BoardSource;
  cal_in: number;
  il_in: number;
  calibrated: boolean;
  pattern: "pad" | "wrap" | "tray" | "folded" | string;
  flute_axis: "x" | "y";
  panels: {
    name: string;
    kind: string;
    dims: "inside" | "outside" | "score";
    parent?: string;
    edge?: string;
    score_in: { w?: number; h?: number; depth?: number };
    requested_in?: { w?: number; h?: number; depth?: number } | null;
  }[];
  folds: { panel: string; on: string; fold: string; angle: number }[];
  inside_in: { length: number; width: number; depth: number } | null;
  outside_in: { x: number; y: number; z: number };
  assembly: { status: "fits" | "interferes" | "flex" | "final" | "none"; message: string };
  /** Lock tabs and tucks: the engine-made opening in each mate face and how it goes in. */
  locks?: {
    tab: string;
    mate: string;
    near: string;
    kind: "into" | "through" | "tuck" | string;
    opening: "slot" | "slit" | "none" | string;
    status: "fits" | "flex" | "final" | "interferes" | string;
    width_in?: number;
    length_in?: number;
    from_edge_in?: number;
    splits_crease?: boolean;
    note?: string;
  }[];
  preset?: { id: string; params: Record<string, unknown> };
  blank_in: { width: number; height: number };
  blank_area_sqft?: number;
  rule_length_in?: { cut: number; crease: number };
}

export function isBuilderSummary(s: unknown): s is BuilderSummary {
  return typeof s === "object" && s !== null && (s as { style?: unknown }).style === "builder";
}

export interface PartitionSlot {
  centre: number;
  width: number;
  depth: number;
  usable_depth: number;
  from: "top" | "bottom";
  bottom: "round" | "square";
  lead_in: number;
  mating_board: string;
}

/** Facts about a partition piece (summary of a part whose params are PartitionParams). Inches. */
export interface PartitionSummary {
  style: "partition-slotted";
  board: string;
  board_source: BoardSource;
  cal_in: number;
  calibrated: false;
  role: string;
  axis: "long" | "short";
  quantity_per_set: number;
  piece_in: { length: number; height: number };
  end_legs_in: [number, number];
  slots_in: PartitionSlot[];
  flute: "vertical" | "horizontal";
  blank_in: { width: number; height: number };
  set: {
    input_mode: string;
    cells: string;
    cells_long_in: number[];
    cells_short_in: number[];
    box_inside_in: { long: number; short: number };
    set_outside_in: { long: number; short: number; height: number };
    depth_in: number | null;
    pieces: { role: string; axis: string; quantity: number; board: string; length_in: number; height_in: number }[];
    play_in: number;
    slot_dir: "long_top" | "short_top";
  };
}

export function isPartitionSummary(s: unknown): s is PartitionSummary {
  return typeof s === "object" && s !== null && (s as { style?: unknown }).style === "partition-slotted";
}

/** A group of parts: a partition set, a stack of sets, a telescoping pair, an assembly. */
export interface DesignGroup {
  id: string;
  kind: "partition_set" | "telescoping" | "stack" | "assembly" | string;
  members: { ref: string; role: string; quantity: number }[];
  extra?: Record<string, unknown>;
}

/** The container's inside is checked against the contained's outside. */
export interface FitLinkInfo {
  id: string;
  container: string;
  contained: string;
}

/** A product-mode layout the designer can choose (create_partition with input_mode product). */
export interface LayoutCandidate {
  id: string;
  cells: string;
  cells_long: number;
  cells_short: number;
  spare_cells: number;
  /** Whether the set's own grid is 1 x n (plain dividers, no slots). */
  degenerate: boolean;
  /** The set's grid when an air-cell ring surrounds the item cells ("5 x 3" around "3 x 1"). */
  grid_cells?: string;
  item_along_long_in: number;
  cell_in: { long: number; short: number };
  set_outside_in: { long: number; short: number; height: number };
  box_inside_in: { long: number; short: number };
  pieces: { role: string; quantity: number; length_in: number; height_in: number; board: string }[];
  sheet_usage_sqft_estimate: number;
}

export interface PressInfo {
  name: string;
  max_size_in: [number, number];
  min_size_in: [number, number] | null;
  feed: boolean;
  skip_feed_along_in: number | null;
  process: string;
  die_cut: boolean | null;
  rotations: number[];
  feed_axis: string | null;
}

export interface SheetLayoutMargins {
  gripper_in: number;
  trim_top_in: number;
  trim_left_in: number;
  trim_right_in: number;
  gutter_in: number;
  min_web_in: number;
}

export interface SheetPlacement {
  index: number;
  part_id: string;
  x: number;
  y: number;
  rotation_deg: number;
  row: number;
  col: number;
  width_in: number;
  height_in: number;
}

/** A multi-up sheet layout candidate returned by layout_sheet / sheet_layout.compute. */
export interface SheetLayoutCandidate {
  id: string;
  part_ids: string[];
  press: string | null;
  sheet_in: { width: number; height: number };
  sheet_area_sqft: number;
  sheet_flute: "x" | "y";
  margins_in: SheetLayoutMargins;
  mode: string;
  common_line: boolean;
  allow_rotation: boolean;
  rows: number;
  cols: number;
  ups: number;
  yield_pct: number;
  gross_yield_pct: number;
  placements: SheetPlacement[];
  shared_cut_count: number;
  shared_cut_length_in: number;
  overall: OverallStatus;
  checks: CheckResult[];
}

/** A committed multi-up sheet layout stored on the design. */
export interface SheetLayout extends SheetLayoutCandidate {
  cf2?: string;
  shared_cuts?: [[number, number], [number, number]][];
  stale?: boolean;
}

/** Facts about a generated design. All lengths in inches. */
export interface DesignSummary {
  style: string;
  standard: string;
  units: "in";
  inside_in: { length: number; width: number; depth: number };
  board: string;
  board_verified: boolean;
  board_source: BoardSource;
  cal_in: number;
  il_in: number;
  og_in?: number;
  corrugated?: boolean;
  options: Record<string, OptionValue>;
  calibrated: boolean;
  lug_extension_in?: number;
  panels_in?: number[];
  glue_lug_in?: number;
  body_height_in?: number;
  top_depth_in?: number;
  bottom_depth_in?: number;
  /** The standard's pair (panels 1/3, 2/4), or per panel P1..P4 once an override changed the row (null: removed). */
  bottom_flaps_in?: (number | null)[] | null;
  top_flaps_in?: (number | null)[] | null;
  /** Set when overrides changed the standard. */
  modified_from?: string;
  center_panel_in?: { length: number; width: number };
  wall_depth_in?: number;
  pieces_per_box?: number;
  slot_in: number;
  blank_in: { width: number; height: number };
  rounded_in?: Record<string, number>;
  pointage?: number;
  blank_area_sqft?: number;
  rule_length_in?: { cut: number; crease: number };
  [key: string]: unknown;
}

export interface Design {
  id: string;
  name: string;
  params: PartParams;
  cf2: string;
  checks: CheckResult[];
  overall: OverallStatus;
  summary: DesignSummary;
  /** Set on designs the engine holds for a session (every design except a stateless box.create). */
  design_id?: string;
  revision?: number;
  /** The session's commit order: a design with a lower seq is older, whatever its id. */
  seq?: number;
  /** Every part; the top-level fields above are the first part's. */
  parts?: DesignPart[];
  /** Checks of the design as a whole (fit links, groups). */
  design_checks?: CheckResult[];
  /** Every segment tagged with its operation, provenance, feature and face. */
  scene?: SceneSegment[];
  /** The part's features as resolved. */
  features?: FeatureInfo[];
  /** The part's overrides as applied. */
  overrides?: OverrideInfo[];
  /** Each export target's readiness; a block here isn't in overall. */
  targets?: Partial<Record<ExportFormat, TargetReadiness>>;
  groups?: DesignGroup[];
  links?: FitLinkInfo[];
  /** Committed multi-up die-board sheet layouts stored on the design. */
  sheet_layouts?: SheetLayout[];
}

/** One part of a design: a box with its own id, label and quantity. */
export interface DesignPart extends Omit<Design, "parts" | "design_checks"> {
  part_id: string;
  label: string;
  quantity: number;
}

export interface StyleOptionInfo {
  id: string;
  label: string;
  description: string;
  default: OptionValue;
  /** Present for a choice; absent for a number in inches. */
  choices?: { value: string; label: string }[];
  min?: number | null;
  max?: number | null;
}

export interface StyleInfo {
  id: string;
  name: string;
  standard: string;
  description: string;
  calibrated: boolean;
  default_quantity?: number;
  options: StyleOptionInfo[];
}

export interface BoardInfo {
  id: string;
  name: string;
  flute: string;
  cal_in: number;
  il_in: number;
  og_in: number;
  caliper_mm: number;
  verified: boolean;
  source: BoardSource;
  evidence: string;
  corrugated: boolean;
}

export interface ModelInfo {
  id: string;
  label: string;
}

/** OpenRouter with the user's API key, or the user's own Claude Code CLI (their Claude sign-in). */
export type ChatProvider = "openrouter" | "claude_cli";

export interface Settings {
  provider: ChatProvider;
  providers: ChatProvider[];
  /** The OpenRouter model. */
  model: string;
  /** The Claude Code CLI model: a name or alias `claude --model` accepts. */
  claude_model: string;
  /** Suggested Claude Code CLI models. */
  claude_models: ModelInfo[];
  /** The claude executable set in Settings; empty: found on PATH or at the installer's default. */
  claude_path: string;
  /** The claude executable a turn would run, or null when none is found. */
  claude_cli_resolved: string | null;
  effort: string;
  output_dir: string;
  output_dir_resolved: string;
  /** DXF exports go here when set (the designer's sample-table folder). */
  dxf_dir: string;
  /** Web search provider for the chat (client-side, as in OpenCode); "off" also disables fetching pages. */
  search_provider: SearchProvider;
  search_providers: SearchProvider[];
  /** Whether the user stored their own key for a provider (else it runs keyless, rate-limited). */
  has_search_key: Partial<Record<SearchProvider, boolean>>;
  /** Folders the chat may search and read, read-only. Empty: the work OneDrive synced on this PC. */
  reference_dirs: string[];
  reference_dirs_resolved: string[];
  /** Rule codes confirmed with the import and cut fixture; recorded only, exports stay blocked. */
  rule_codes?: Record<string, RuleCode>;
  /** An OpenRouter API key is stored. */
  has_api_key: boolean;
  /** Suggested OpenRouter models; any OpenRouter model id with tools and image input works. */
  models: ModelInfo[];
  efforts: string[];
  /** Provisional multi-up sheet layout defaults (inches). */
  layout_gripper_in?: number;
  layout_trim_in?: number;
  layout_gutter_in?: number;
}

export type SearchProvider = "exa" | "tavily" | "off";

/** A usable model from OpenRouter's live list (tools and image input). */
export interface OpenRouterModel {
  id: string;
  label: string;
  context: number | null;
  input_per_mtok: number | null;
  output_per_mtok: number | null;
  reasoning: boolean;
}

export interface EngineInfo {
  version: string;
  styles: StyleInfo[];
  boards: BoardInfo[];
  presses?: PressInfo[];
  default_board: string;
  settings: Settings;
}

export type ExportFormat = "cf2" | "dxf" | "pdf";

/** Engine error code for an export whose name is already taken; retry with overwrite. */
export const EXPORT_EXISTS = -32001;
/** The design changed since the UI showed it; the UI fetches the current one. */
export const DESIGN_CHANGED = -32002;
/** Another export holds a destination folder; try again in a moment. */
export const EXPORT_LOCKED = -32003;
/** A destination's lock looks abandoned: the designer may break it. */
export const EXPORT_LOCK_STALE = -32004;

/** A part as a job record keeps it: enough to rebuild it with its id. */
export interface JobPart {
  part_id: string;
  label: string;
  quantity: number;
  piece_no: string | null;
  params: PartParams;
  /** What regenerating with today's rules changed for this part. */
  changes: string[];
}

/** Whether the files a record lists are still the set it exported. */
export type SetStatus = "complete" | "pending" | "incomplete" | "unverified";

interface JobOpenCommon {
  stem: string | null;
  exported_at?: string | null;
  engine?: string | null;
  version: 1 | 2;
  set_status: SetStatus;
  set_notes: string[];
}

export type JobOpenResult =
  | (JobOpenCommon & {
      mode: "regenerate";
      /** The first part, rebuilt with today's rules (the others are in parts). */
      design: Design;
      /** What differs from the export: board values corrected since, regenerated sizes. */
      changes: string[];
      parts: JobPart[];
      /** The design's groups and fit links, as exported, so a reopened design keeps its fit checks. */
      groups: unknown[];
      links: unknown[];
      sheet_layouts?: unknown[];
    })
  | (JobOpenCommon & {
      mode: "exported";
      /** Exactly what was exported, from the record's own snapshot. */
      parts: { part_id: string; label: string; quantity: number; name: string; cf2: string }[];
    });

export interface ExportFile {
  part_id: string;
  label: string;
  quantity: number;
  format: ExportFormat;
  path: string;
  destination: "main" | "sample_table";
}

export interface SampleTable {
  /** published: in the folder; pending: waiting beside it for the designer to confirm the pickup;
   *  blocked: a failed move couldn't be undone (its journal is kept for the designer). */
  status: "none" | "published" | "pending" | "blocked";
  folder?: string;
  txn?: string;
  files?: string[];
  replaces?: string[];
  reason?: string;
  error?: string;
  warning?: string;
}

export interface ExportResult {
  path: string;
  paths: string[];
  /** The .dieline.json job record written next to the files; open it to reopen the design. */
  job_path: string;
  /** Files of an earlier export under this name, moved to the superseded folder. */
  superseded: string[];
  overall: OverallStatus;
  name: string;
  files: ExportFile[];
  sample_table: SampleTable;
  /** Interrupted exports of this name that were finished or undone first. */
  recovered: string[];
}

/** What an export would write, before the designer saves. */
export interface ExportPlan {
  ready: boolean;
  blocking: string[];
  files: ExportFile[];
  job_path: string | null;
  stem?: string;
  /** Existing files of this name that saving would move to superseded. */
  replaces: string[];
  /** The sample-table files would wait for the designer to confirm the pickup. */
  pickup: boolean;
  /** Each format's own readiness, so a format blocked by an unverified rule can be unticked. */
  formats?: Partial<Record<ExportFormat, { ready: boolean; blocking: string[] }>>;
}

/** A rule code the designer confirmed with the import and cut fixture (engine fixture.py). */
export interface RuleCode {
  code: number | null;
  pointage?: number | null;
  note?: string;
  date?: string;
  verified: boolean;
}

/** Each fixture item's codes as read back from a file ArtiosCAD exported. */
export interface FixtureReadBack {
  format: "cf2" | "dxf";
  items: Record<string, Record<string, unknown>>;
  unmatched_records?: number;
  unmatched_entities?: number;
}

export interface SettingsUpdate {
  rule_codes?: Record<string, Partial<RuleCode>>;
  provider?: ChatProvider;
  model?: string;
  claude_model?: string;
  /** "" finds claude on PATH or at the installer's default location. */
  claude_path?: string;
  effort?: string;
  output_dir?: string;
  dxf_dir?: string;
  search_provider?: SearchProvider;
  /** Own search keys; null or "" clears the stored key. */
  exa_api_key?: string | null;
  tavily_api_key?: string | null;
  reference_dirs?: string[];
  /** null or "" clears the stored key */
  api_key?: string | null;
  layout_gripper_in?: number;
  layout_trim_in?: number;
  layout_gutter_in?: number;
}

export interface Methods {
  "engine.info": [Record<string, never>, EngineInfo];
  "box.create": [BoxParams, Design];
  /** The form's Generate and a reopened job: a new design for the session. */
  "design.replace": [
    {
      session_id: string;
      /** The parts of a reopened job, in place of params. */
      parts?: Pick<JobPart, "part_id" | "label" | "quantity" | "piece_no" | "params">[];
      groups?: unknown[];
      links?: unknown[];
      sheet_layouts?: unknown[];
      params?: BoxParams;
      /** The design the designer was looking at when they asked (null: none). Refused if it changed. */
      expected?: { design_id: string; revision: number } | null;
    },
    Design,
  ];
  "design.get": [{ session_id: string }, Design | null];
  "box.export": [
    (
      | { session_id: string; design_id: string; revision: number }
      | { params: BoxParams }
    ) & {
      filename?: string;
      formats?: ExportFormat[];
      overwrite?: boolean;
      confirm_pickup?: boolean;
      /** The id of the one abandoned lock the designer agreed to break (from the error's data). */
      break_lock?: string;
      /** Perforations as dashed cuts in the sample-table DXF (unverified, so blocked for now). */
      dxf_expand_perfs?: boolean;
    },
    ExportResult,
  ];
  "export.plan": [
    (
      | { session_id: string; design_id: string; revision: number }
      | { params: BoxParams }
    ) & { filename?: string; formats?: ExportFormat[]; dxf_expand_perfs?: boolean },
    ExportPlan,
  ];
  "export.pickup": [
    { job_path: string; txn: string; break_lock?: string },
    { status: "published"; files: string[]; superseded: string[] },
  ];
  /** At start: finish or undo exports a crash interrupted. */
  "export.recover": [Record<string, never>, { notes: string[] }];
  "job.open": [{ record: unknown; mode?: "exported" | "regenerate" }, JobOpenResult];
  "chat.set_design": [{ session_id: string; params: BoxParams }, { ok: true }];
  /** The designer clicked a layout candidate's card: commit it (refused once it has expired). */
  "layout.choose": [
    { session_id: string; candidate_id: string; action?: "add" | "replace_design" | "replace_set"; set_id?: string },
    Design,
  ];
  /** The designer clicked a multi-up sheet-layout card: commit it onto the design. */
  "sheet_layout.choose": [{ session_id: string; candidate_id: string }, Design];
  /** Compute multi-up sheet-layout candidates from the Layout preview view. */
  "sheet_layout.compute": [
    {
      session_id: string;
      part?: string | string[];
      press?: string;
      sheet?: { w: number | string; h: number | string };
      max_ups?: number;
      allow_rotation?: boolean;
      common_line?: boolean;
      sheet_flute?: "x" | "y";
    },
    { candidates: SheetLayoutCandidate[] },
  ];
  /** Remove a committed multi-up sheet layout from the design. */
  "sheet_layout.remove": [{ session_id: string; layout_id: string }, Design];
  /** The designer approved an artwork import on its chat card (the agent can't). */
  "artwork.approve_import": [{ session_id: string; import_id: string; without_unsupported?: boolean }, Design];
  /** The designer acknowledged suspicious artwork in the checks panel, on the design shown. */
  "artwork.acknowledge": [
    { session_id: string; design_id: string; revision: number; part_id: string; keys: string[] },
    Design,
  ];
  /** The 3D preview's fold scene for one part: of the session's design at the id and revision shown, or of params. */
  "fold.scene": [
    { session_id: string; design_id: string; revision: number; part_id?: string } | { params: BoxParams },
    FoldScene,
  ];
  "settings.get": [Record<string, never>, Settings];
  "models.list": [{ refresh?: boolean }, { models: OpenRouterModel[] }];
  "settings.update": [SettingsUpdate, Settings];
  /** Write the import and cut fixture (CF2, DXF, checklist) into the export folder's import-fixture folder. */
  "fixture.write": [{ output_dir?: string }, { files: { cf2: string; dxf: string; checklist: string }; items: string[] }];
  /** Read back a CF2 or DXF the designer exported from ArtiosCAD after retyping the fixture's lines:
   *  its text and name (the file picker), or a full path. */
  "fixture.read_back": [{ text: string; name: string } | { path: string }, FixtureReadBack];
  "chat.send": [{ session_id: string; text: string }, { accepted: true }];
  "chat.cancel": [{ session_id: string }, { ok: true }];
  "chat.reset": [{ session_id: string }, { ok: true }];
}

export type Method = keyof Methods;
export type ParamsOf<M extends Method> = Methods[M][0];
export type ResultOf<M extends Method> = Methods[M][1];

export type EngineEvent =
  | { type: "engine.ready"; version: string }
  | { type: "engine.exit"; code: number | null }
  | { type: "chat.text"; session_id: string; text: string }
  | { type: "chat.thinking"; session_id: string; text: string }
  | { type: "chat.tool_start"; session_id: string; tool_use_id: string; name: string }
  | {
      type: "chat.tool_result";
      session_id: string;
      tool_use_id: string;
      name: string;
      input: Record<string, unknown> | null;
      result: unknown;
      is_error: boolean;
      /** PNG data URL of the picture the model was shown (create_box, view_design, read_file). */
      image?: string;
    }
  | { type: "chat.turn_end"; session_id: string; stop_reason: string }
  | { type: "chat.error"; session_id: string; message: string }
  /** origin: "chat" for the agent's changes; "form" for the designer's own, whose replies the UI shows. */
  | { type: "design"; session_id: string | null; design: Design; origin?: "chat" | "form" }
  /** Sample-table files waiting for the designer to confirm the pickup (whoever exported them). */
  | ({ type: "export.pending"; job_path: string } & SampleTable);
