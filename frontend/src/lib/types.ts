export type Modality = "image" | "video" | "audio";
export type AssetKind = "image" | "video" | "audio";

export interface KeyInfo {
  id: string;
  label: string;
  masked: string;
  enabled: boolean;
  status: "ok" | "error" | "untested";
  cooldown_until: string | null;
  fail_count: number;
  ok_count: number;
  last_used_at: string | null;
  last_error: string | null;
  created_at: string;
}

export interface Channel {
  id: string;
  name: string;
  protocol: string;
  protocol_label: string;
  base_url: string;
  headers: Record<string, string>;
  note: string;
  enabled: boolean;
  max_concurrency?: number | null;
  created_at: string;
  updated_at: string;
  key_count: number;
  healthy_keys: number;
  keys: KeyInfo[];
  models_count: number;
}

export interface Caps {
  max_refs: number;
  max_count: number;
  features: string[];
  sizes: string[];
  aspects: string[];
}

export interface Price {
  mode: "unconfigured" | "per_image" | "per_request" | "per_second" | "per_1k_chars";
  amount: number;
  currency: string;
}

export interface Model {
  id: string;
  name: string;
  modality: Modality;
  channel_id: string;
  channel_name: string;
  protocol: string;
  upstream_model: string;
  description: string;
  enabled: boolean;
  caps: Caps;
  params: Record<string, string[]>;
  price: Price;
  overrides: Record<string, unknown>;
  available: boolean;
  reason: string;
  created_at: string;
  updated_at: string;
}

export interface JobAsset {
  id: string;
  kind: AssetKind;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  bytes: number | null;
  favorite: number | boolean;
  adopted?: boolean;
  locked?: boolean;
  locked_at?: string | null;
  locked_by?: string;
  tags: string;
  prompt?: string;
  negative?: string;
  model_name?: string;
  params?: Record<string, unknown>;
  created_at?: string;
  parent_id?: string | null;
  root_id?: string | null;
  tool?: string;
  version?: number;
  project_id?: string | null;
  folder_id?: string | null;
  url: string;
  thumb_url: string;
  poster_url?: string;
  download_url?: string;
  meta?: Record<string, unknown>;
}

export interface Attempt {
  at: string;
  phase: string;
  route?: string;
  channel?: string;
  message?: string;
  kind?: string;
  model?: string;
  key?: string;
  assets?: number;
}

export interface Job {
  id: string;
  model_id: string;
  model_name: string;
  channel_id?: string;
  channel_name?: string;
  modality: Modality;
  project_id?: string | null;
  folder_id?: string | null;
  status: "queued" | "submitting" | "running" | "succeeded" | "failed" | "canceled" | "uncertain";
  stage: string;
  progress: number;
  error: string | null;
  price: number;
  currency: string;
  external_url: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  prompt: string;
  canceled: boolean;
  can_resume?: boolean;
  assets: JobAsset[];
  asset_count: number;
  request?: GenerateRequest & { model_name?: string; modality?: Modality };
  attempts?: Attempt[];
}

export interface Asset {
  id: string;
  kind: AssetKind;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  bytes: number | null;
  prompt: string;
  negative: string;
  model_id: string | null;
  model_name: string;
  channel_name?: string;
  params: Record<string, unknown>;
  favorite: boolean;
  adopted?: boolean;
  locked?: boolean;
  locked_at?: string | null;
  locked_by?: string;
  tags: string;
  origin: AssetOrigin;
  job_id: string | null;
  parent_id: string | null;
  root_id: string | null;
  tool: string;
  version: number;
  project_id?: string | null;
  folder_id?: string | null;
  created_at: string;
  meta: Record<string, unknown>;
  url: string;
  thumb_url: string;
  poster_url: string;
  download_url: string;
}

export type AssetOrigin =
  | "generated"
  | "upload"
  | "url"
  | "upscaled"
  | "split"
  | "trimmed"
  | "frame"
  | "audio"
  | "rendered";

export interface SubtitleSegment {
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface SubtitleTrack {
  id: string;
  asset_id: string;
  language: string;
  label: string;
  source: "manual" | "import" | "transcribe";
  segments: SubtitleSegment[];
  segment_count: number;
  vtt_url: string;
  srt_url: string;
  created_at: string;
  updated_at: string;
}

export interface AssetRef {
  role: string;
  name: string;
  source: "asset" | "library";
  id: string;
  variant: "base" | "depth";
  url: string;
  thumb_url: string;
  missing: boolean;
}

export interface PromptItem {
  id: string;
  title: string;
  category: "quality" | "camera" | "lighting" | "style" | "custom";
  text: string;
  negative: string;
  tags: string;
  favorite: boolean;
  builtin: boolean;
  created_at: string;
  updated_at: string;
}

export interface PromptEnhanceResult {
  prompt: string;
  negative: string;
  notes: string[];
  style: string;
  source: "llm" | "rules";
  model: string;
  fallback_reason?: string;
}

export interface LibraryItem {
  id: string;
  source: string;
  external_id: string | null;
  kind: string;
  title: string;
  subtitle: string;
  category: string;
  category_path: string;
  tags: string;
  gender?: string;
  image_path: string;
  thumb_path: string | null;
  depth_url: string | null;
  depth_thumb_url: string | null;
  has_depth: number | boolean;
  group_key: string;
  variant_label: string;
  width: number | null;
  height: number | null;
  favorite: number;
  nsfw: number;
  meta: Record<string, unknown>;
  facets: Record<string, string[]>;
  variants?: LibraryItem[];
  created_at: string;
  url: string;
  thumb_url: string;
}

export interface FacetValue {
  value: string;
  count: number;
}

export interface LibraryTreeNode {
  value: string;
  count: number;
  children: FacetValue[];
}

export interface LibraryTree {
  kind: string;
  label: string;
  count: number;
  fields: { level1: string; level2: string };
  children: LibraryTreeNode[];
}

export interface LibraryDim {
  field: string;
  values: FacetValue[];
}

export interface LibraryFacets {
  kinds: { kind: string; label: string; count: number }[];
  tree: LibraryTree[];
  dims: LibraryDim[];
  total: number;
  grand_total: number;
  visible_total: number;
  favorite: number;
  nsfw_hidden: number;
  depth_total: number;
  roots: string[];
}

export interface LibraryPack {
  id: string;
  mode: string;
  name: string;
  summary: string;
  repo_slug: string;
  repo_url: string;
  author: string;
  original_credit: string;
  license_label: string;
  license_notice: string;
  estimated_size_mb: number;
  estimated_items: number;
  highlights: string[];
  sparse: boolean;
  status: "indexed" | "downloaded" | "not_installed";
  indexed_count: number;
  local_path: string | null;
  has_git_dir: boolean;
}

export interface LibraryPackTaskItem {
  id: string;
  name: string;
  repo_slug: string;
  status: "pending" | "downloading" | "updating" | "indexing" | "done" | "failed" | "canceled";
  progress: number;
  detail: string;
  local_path: string | null;
  report: {
    added?: number;
    updated?: number;
    scanned?: number;
    depth_added?: number;
    skipped_remote?: number;
    skipped_missing?: number;
  } | null;
  error: string | null;
}

export interface LibraryPackTask {
  id: string;
  status: "running" | "succeeded" | "failed" | "canceled";
  stage: string;
  progress: number;
  message: string;
  log_line: string;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  packs: LibraryPackTaskItem[];
}

export interface LibraryPacksData {
  git_available: boolean;
  default_dir: string;
  packs: LibraryPack[];
  task: LibraryPackTask | null;
}

export interface ProtocolDoc {
  id: string;
  label: string;
  modalities: string[];
  supports_reference: boolean;
  supports_video: boolean;
  supports_audio?: boolean;
  supports_mask?: boolean;
  params: string[];
  about: string;
  base_url?: string;
  key_hint?: string;
  docs?: string;
  template?: Record<string, unknown>;
}

export interface CameraMovePreset {
  id: string;
  name: string;
  category: string;
  zh: string;
  en: string;
}

export interface VoicePreset {
  id: string;
  name: string;
  gender: string;
  style: string;
}

export type ProjectEntityKind = "character" | "scene" | "prop";

export interface ProjectEntity {
  id: string;
  project_id: string;
  kind: ProjectEntityKind;
  name: string;
  summary: string;
  appearance: string;
  voice_id: string;
  voice_name: string;
  voice_speed: number;
  primary_asset_id: string | null;
  primary_asset: AssetLineageBrief | null;
  sheet_asset_id: string | null;
  sheet_asset: AssetLineageBrief | null;
  meta: Record<string, unknown>;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface StylePreset {
  id: string;
  name: string;
  zh: string;
  en: string;
}

export interface VendorPresetModel {
  key: string;
  name: string;
  modality: Modality;
  upstream_model: string;
  description: string;
  default_selected: boolean;
  caps: Caps;
  params: Record<string, string[]>;
  price: Price;
  overrides: Record<string, unknown>;
}

export interface VendorPreset {
  id: string;
  name: string;
  badge: string;
  summary: string;
  protocol: string;
  base_url: string;
  headers: Record<string, string>;
  key_hint: string;
  docs: string;
  needs_key: boolean;
  max_concurrency?: number | null;
  models: VendorPresetModel[];
}

export interface AssetLineageBrief {
  id: string;
  kind: AssetKind;
  prompt: string;
  model_name: string;
  origin: string;
  tool: string;
  version: number;
  adopted: boolean;
  locked?: boolean;
  favorite: boolean;
  url: string;
  thumb_url: string;
  created_at: string;
  role?: string;
  variant?: string;
}

export interface AssetLineageUse {
  source: "asset" | "library";
  id: string;
  role: string;
  variant: string;
  name: string;
  url: string;
  thumb_url: string;
  missing: boolean;
  kind: AssetKind;
  adopted: boolean;
}

export interface AssetLineage {
  asset_id: string;
  adopted: boolean;
  library_item_id: string | null;
  parent: AssetLineageBrief | null;
  uses: AssetLineageUse[];
  used_by: AssetLineageBrief[];
  children: AssetLineageBrief[];
  used_by_count: number;
}

export interface Catalog {
  protocols: ProtocolDoc[];
  presets?: VendorPreset[];
  styles: StylePreset[];
  sizes: string[];
  aspects: string[];
  image_resolutions: string[];
  durations: number[];
  resolutions: string[];
  roles: { id: string; name: string; hint: string }[];
  features: Record<string, string>;
  defaults: { negative: string; image_model: string; video_model: string };
}

export interface RefInput {
  asset_id?: string;
  library_id?: string;
  role: string;
  name?: string;
  variant?: "base" | "depth";
}

export interface GenerateRequest {
  model_id: string;
  prompt: string;
  negative: string;
  count: number;
  params: Record<string, string | number>;
  refs: RefInput[];
  style?: string;
  source?: string;
  tool?: "" | "extract_costume" | "refine" | "inpaint" | "character";
  options?: Record<string, unknown>;
  mask?: string;
  matrix_id?: string;
  project_id?: string | null;
  folder_id?: string | null;
}

export interface ProjectFolder {
  id: string;
  project_id: string;
  name: string;
  parent_id: string | null;
  cover_asset_id: string | null;
  cover_url: string;
  sort_order: number;
  asset_count: number;
  created_at: string;
  updated_at: string;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  cover_asset_id: string | null;
  cover_url: string;
  status: "active" | "archived";
  sort_order: number;
  meta: Record<string, unknown>;
  asset_count: number;
  adopted_count: number;
  job_count: number;
  folder_count: number;
  folders?: ProjectFolder[];
  created_at: string;
  updated_at: string;
}

export interface ProjectList {
  items: Project[];
  unassigned_assets: number;
}

export type UserRole = "admin" | "editor" | "viewer";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  role: UserRole;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface AuthStatus {
  auth_enabled: boolean;
  has_admin: boolean;
  user: AuthUser | null;
}

export interface StoryCharacter {
  id: string;
  project_id: string;
  name: string;
  appearance: string;
  voice_preset: string;
  voice_ref_asset_id: string | null;
  voice_ref_asset: AssetLineageBrief | null;
  ref_asset_id: string | null;
  ref_asset: AssetLineageBrief | null;
  created_at: string;
  updated_at: string;
}

export interface StoryboardShotCandidate extends AssetLineageBrief {
  role: "keyframe" | "video" | "candidate" | "audio" | "last_frame";
}

export interface StoryboardShot {
  id: string;
  project_id: string;
  scene_id: string;
  shot_no: number;
  title: string;
  shot_size: string;
  camera_angle: string;
  camera_move: string;
  duration_ms: number;
  prompt: string;
  video_prompt: string;
  speaker: string;
  dialogue: string;
  notes: string;
  ref_asset_ids: string[];
  ref_assets: AssetLineageBrief[];
  entity_ids: string[];
  entities: ProjectEntity[];
  hero_asset_id: string | null;
  hero_asset: AssetLineageBrief | null;
  audio_asset_id: string | null;
  audio_asset: AssetLineageBrief | null;
  last_frame_asset_id: string | null;
  last_frame_asset: AssetLineageBrief | null;
  candidates: StoryboardShotCandidate[];
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface StoryScene {
  id: string;
  project_id: string;
  chapter: string;
  scene_no: number;
  heading: string;
  location: string;
  time_of_day: string;
  summary: string;
  body: string;
  sort_order: number;
  shots: StoryboardShot[];
  shot_count: number;
  duration_ms: number;
  created_at: string;
  updated_at: string;
}

export interface StoryboardData {
  project_id: string;
  project_name: string;
  characters: StoryCharacter[];
  character_count: number;
  scenes: StoryScene[];
  entities?: ProjectEntity[];
  scene_count: number;
  shot_count: number;
  total_duration_ms: number;
  grammar: {
    shot_sizes: string[];
    camera_angles: string[];
    camera_moves: string[];
  };
}

export interface TimelineClip {
  id: string;
  asset_id: string | null;
  shot_id: string | null;
  label: string;
  start_ms: number;
  duration_ms: number;
  trim_start_ms: number;
  volume: number;
  text: string;
}

export interface TimelineTrack {
  id: string;
  kind: "video" | "audio" | "subtitle";
  name: string;
  muted: boolean;
  clips: TimelineClip[];
}

export interface TimelineSnapshot {
  id: string;
  label: string;
  created_at: string;
}

export interface Timeline {
  id: string;
  project_id: string;
  name: string;
  width: number;
  height: number;
  fps: number;
  tracks: TimelineTrack[];
  clip_count: number;
  duration_ms: number;
  asset_map?: Record<string, AssetLineageBrief>;
  snapshots?: TimelineSnapshot[];
  created_at: string;
  updated_at: string;
}

export type CanvasNodeType = "note" | "prompt" | "asset" | "generate";

export interface CanvasNode {
  id: string;
  type: CanvasNodeType;
  title: string;
  x: number;
  y: number;
  data: Record<string, unknown>;
}

export interface CanvasEdge {
  id: string;
  source: string;
  target: string;
  label?: string;
}

export interface CanvasBoard {
  id: string;
  project_id: string;
  name: string;
  nodes: CanvasNode[];
  edges: CanvasEdge[];
  viewport: { x?: number; y?: number; zoom?: number };
  node_count: number;
  edge_count: number;
  asset_map?: Record<string, AssetLineageBrief>;
  created_at: string;
  updated_at: string;
}

export interface McpInfo {
  name: string;
  version: string;
  protocol_version: string;
  endpoint: string;
  tools: { name: string; description: string }[];
  client_config: Record<string, unknown>;
}

export interface GenerateResult {
  job_id: string;
  estimate: { known: boolean; amount: number; min: number; max: number; currency: string; channel: string };
  modality: Modality;
  target: {
    model_id: string;
    model_name: string;
    modality: Modality;
    channel_id: string;
    channel_name: string;
    protocol: string;
    upstream_model: string;
  };
}

export interface Stats {
  assets: { total: number; by_kind: Record<string, number>; favorite: number };
  jobs: { total: number; today: number; succeeded: number; failed: number; success_rate: number };
  spend: { total: number; last_30d: number };
  series: { day: string; jobs: number; ok: number; spend: number }[];
  top_models: { model_name: string; count: number }[];
  channels: {
    id: string;
    name: string;
    protocol: string;
    keys: number;
    ok_keys: number;
    jobs: number;
    spend: number;
  }[];
  disk: { total: number; media: number };
}

export interface SystemInfo {
  name: string;
  version: string;
  data_dir: string;
  db_path: string;
  media_dir: string;
  free_bytes: number;
  total_bytes: number;
  data_bytes: number;
  media_bytes: number;
  ffmpeg: string;
  host?: string;
  port?: number;
  library_roots: string[];
  workers: { image: number; video: number };
}

export interface JobList {
  items: Job[];
  total: number;
}

export interface AssetList {
  items: Asset[];
  total: number;
}
