import type {
  Asset,
  AssetLineage,
  AssetList,
  AssetRef,
  AuthStatus,
  AuthUser,
  CameraMovePreset,
  CanvasBoard,
  CanvasEdge,
  CanvasNode,
  Caps,
  Catalog,
  Channel,
  GenerateRequest,
  GenerateResult,
  Job,
  JobList,
  LibraryFacets,
  LibraryItem,
  LibraryPacksData,
  LibraryPackTask,
  McpInfo,
  Model,
  Modality,
  Price,
  Project,
  ProjectEntity,
  ProjectEntityKind,
  ProjectFolder,
  ProjectList,
  PromptEnhanceResult,
  PromptItem,
  Stats,
  StoryCharacter,
  StoryScene,
  StoryboardData,
  StoryboardShot,
  SubtitleSegment,
  SubtitleTrack,
  SystemInfo,
  Timeline,
  TimelineTrack,
  UserRole,
  VoicePreset,
} from "./types";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status = 0, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

let unauthorizedHandler: (() => void) | null = null;

export function setOnUnauthorized(handler: (() => void) | null) {
  unauthorizedHandler = handler;
}

function normalizeErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object" && "msg" in item) {
          return String((item as { msg?: unknown }).msg || "").replace(/^Value error,\s*/i, "");
        }
        return "";
      })
      .filter(Boolean);
    if (parts.length) return parts.join("；");
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    const msg = String((detail as { message?: unknown }).message || "").trim();
    if (msg) return msg;
  }
  return fallback;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError("无法连接本地服务，请确认后端已启动", 0, "network");
  }
  if (!response.ok) {
    let message = `请求失败（HTTP ${response.status}）`;
    let code = "http_error";
    try {
      const payload = await response.json();
      message = normalizeErrorDetail(payload?.detail, message);
      code = payload?.code || code;
    } catch {
      /* ignore */
    }
    if (response.status === 401 && !path.startsWith("/api/auth/login")) {
      unauthorizedHandler?.();
    }
    throw new ApiError(message, response.status, code);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError("服务端返回了非预期的响应格式", response.status, "invalid_json");
  }
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const put = (body: unknown): RequestInit => ({ ...json(body), method: "PUT" });
const patch = (body: unknown): RequestInit => ({ ...json(body), method: "PATCH" });

export const api = {
  catalog: () => request<Catalog>("/api/catalog"),

  auth: {
    status: () => request<AuthStatus>("/api/auth/status"),
    setup: (body: { username: string; display_name?: string; password: string }) =>
      request<AuthStatus & { token: string }>("/api/auth/setup", json(body)),
    login: (body: { username: string; password: string }) =>
      request<{ user: AuthUser; token: string }>("/api/auth/login", json(body)),
    logout: () => request<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
    setMode: (enabled: boolean) =>
      request<{ auth_enabled: boolean; has_admin: boolean }>("/api/auth/mode", put({ enabled })),
    listUsers: () => request<{ items: AuthUser[] }>("/api/auth/users"),
    createUser: (body: { username: string; display_name?: string; role: UserRole; password: string }) =>
      request<AuthUser>("/api/auth/users", json(body)),
    patchUser: (
      id: string,
      body: { display_name?: string; role?: UserRole; password?: string; enabled?: boolean },
    ) => request<AuthUser>(`/api/auth/users/${id}`, patch(body)),
    deleteUser: (id: string) => request<{ ok: boolean }>(`/api/auth/users/${id}`, { method: "DELETE" }),
  },

  channels: {
    list: () => request<Channel[]>("/api/channels"),
    create: (body: {
      name: string;
      protocol: string;
      base_url: string;
      note?: string;
      enabled?: boolean;
      max_concurrency?: number | null;
      headers?: Record<string, string>;
      keys?: { label: string; secret: string; enabled?: boolean }[];
    }) => request<Channel>("/api/channels", json(body)),
    createFromPreset: (body: {
      preset_id: string;
      name?: string;
      base_url?: string;
      headers?: Record<string, string>;
      note?: string;
      enabled?: boolean;
      max_concurrency?: number | null;
      keys?: { label: string; secret: string; enabled?: boolean }[];
      model_keys?: string[];
    }) =>
      request<{ channel: Channel; models: Model[]; created_models: number }>(
        "/api/channels/preset",
        json(body),
      ),
    update: (id: string, body: Record<string, unknown>) =>
      request<Channel>(`/api/channels/${id}`, put(body)),
    remove: (id: string) => request<{ ok: boolean }>(`/api/channels/${id}`, { method: "DELETE" }),
    addKey: (id: string, body: { label: string; secret: string; enabled?: boolean }) =>
      request(`/api/channels/${id}/keys`, json(body)),
    updateKey: (id: string, keyId: string, body: Record<string, unknown>) =>
      request(`/api/channels/${id}/keys/${keyId}`, put(body)),
    removeKey: (id: string, keyId: string) =>
      request(`/api/channels/${id}/keys/${keyId}`, { method: "DELETE" }),
    resetKey: (id: string, keyId: string) =>
      request(`/api/channels/${id}/keys/${keyId}/reset`, { method: "POST" }),
    test: (id: string) =>
      request<{ ok: boolean; message: string; models: string[] }>(`/api/channels/${id}/test`, {
        method: "POST",
      }),
    discover: (id: string) =>
      request<{ ok: boolean; message: string; models: string[] }>(`/api/channels/${id}/discover`, {
        method: "POST",
      }),
  },

  models: {
    list: () => request<Model[]>("/api/models"),
    create: (body: ModelPayload) => request<Model>("/api/models", json(body)),
    update: (id: string, body: ModelPayload) => request<Model>(`/api/models/${id}`, put(body)),
    remove: (id: string) => request<{ ok: boolean }>(`/api/models/${id}`, { method: "DELETE" }),
  },

  projects: {
    list: (params: { status?: string; include_folders?: boolean } = {}) => {
      const query = new URLSearchParams();
      if (params.status) query.set("status", params.status);
      if (params.include_folders) query.set("include_folders", "true");
      const suffix = query.toString() ? `?${query.toString()}` : "";
      return request<ProjectList>(`/api/projects${suffix}`);
    },
    get: (id: string) => request<Project>(`/api/projects/${id}`),
    create: (body: { name: string; description?: string; cover_asset_id?: string | null }) =>
      request<Project>("/api/projects", json(body)),
    patch: (
      id: string,
      body: {
        name?: string;
        description?: string;
        cover_asset_id?: string | null;
        status?: "active" | "archived";
        sort_order?: number;
      },
    ) => request<Project>(`/api/projects/${id}`, patch(body)),
    remove: (id: string) => request<{ ok: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),
    createFolder: (projectId: string, body: { name: string; parent_id?: string | null }) =>
      request<ProjectFolder>(`/api/projects/${projectId}/folders`, json(body)),
    patchFolder: (
      projectId: string,
      folderId: string,
      body: { name?: string; cover_asset_id?: string | null; sort_order?: number },
    ) => request<ProjectFolder>(`/api/projects/${projectId}/folders/${folderId}`, patch(body)),
    removeFolder: (projectId: string, folderId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/folders/${folderId}`, { method: "DELETE" }),
    exportBundleUrl: (projectId: string) => `/api/projects/${projectId}/export.zip`,
  },

  canvases: {
    list: (projectId: string) =>
      request<{ items: CanvasBoard[] }>(`/api/projects/${projectId}/canvases`),
    create: (projectId: string, body: { name?: string } = {}) =>
      request<CanvasBoard>(`/api/projects/${projectId}/canvases`, json(body)),
    get: (projectId: string, canvasId: string) =>
      request<CanvasBoard>(`/api/projects/${projectId}/canvases/${canvasId}`),
    update: (
      projectId: string,
      canvasId: string,
      body: { name?: string; nodes?: CanvasNode[]; edges?: CanvasEdge[]; viewport?: Record<string, unknown> },
    ) => request<CanvasBoard>(`/api/projects/${projectId}/canvases/${canvasId}`, put(body)),
    remove: (projectId: string, canvasId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/canvases/${canvasId}`, { method: "DELETE" }),
    runNode: (
      projectId: string,
      canvasId: string,
      nodeId: string,
      body: { model_id?: string; aspect_ratio?: string; resolution?: string; camera_preset?: string } = {},
    ) =>
      request<{ job_id: string; node_id: string; prompt: string; ref_count: number }>(
        `/api/projects/${projectId}/canvases/${canvasId}/nodes/${nodeId}/run`,
        json(body),
      ),
    extractLastFrame: (projectId: string, canvasId: string, nodeId: string) =>
      request<{ asset: Asset; node: CanvasNode; canvas: CanvasBoard }>(
        `/api/projects/${projectId}/canvases/${canvasId}/nodes/${nodeId}/extract-last-frame`,
        { method: "POST" },
      ),
  },

  entities: {
    list: (projectId: string, kind = "") => {
      const q = kind ? `?kind=${encodeURIComponent(kind)}` : "";
      return request<{ items: ProjectEntity[] }>(`/api/projects/${projectId}/entities${q}`);
    },
    create: (
      projectId: string,
      body: {
        kind: ProjectEntityKind;
        name: string;
        summary?: string;
        appearance?: string;
        voice_id?: string;
        voice_name?: string;
        voice_speed?: number;
        primary_asset_id?: string | null;
        sheet_asset_id?: string | null;
      },
    ) => request<ProjectEntity>(`/api/projects/${projectId}/entities`, json(body)),
    patch: (
      projectId: string,
      entityId: string,
      body: {
        name?: string;
        summary?: string;
        appearance?: string;
        voice_id?: string;
        voice_name?: string;
        voice_speed?: number;
        primary_asset_id?: string | null;
        sheet_asset_id?: string | null;
      },
    ) => request<ProjectEntity>(`/api/projects/${projectId}/entities/${entityId}`, patch(body)),
    remove: (projectId: string, entityId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/entities/${entityId}`, { method: "DELETE" }),
    extract: (projectId: string, body: { text?: string; use_llm?: boolean } = {}) =>
      request<{ source: string; note: string | null; created: number; updated: number; items: ProjectEntity[] }>(
        `/api/projects/${projectId}/entities/extract`,
        json(body),
      ),
    generate: (
      projectId: string,
      entityId: string,
      body: { model_id: string; mode?: "primary" | "sheet"; style?: string; aspect_ratio?: string; extra_prompt?: string },
    ) =>
      request<GenerateResult & { entity_id: string; slot: string }>(
        `/api/projects/${projectId}/entities/${entityId}/generate`,
        json(body),
      ),
  },

  mcp: {
    info: () => request<McpInfo>("/api/mcp/info"),
  },

  storyboard: {
    get: (projectId: string) => request<StoryboardData>(`/api/projects/${projectId}/storyboard`),
    importScript: (
      projectId: string,
      body: { mode: "fountain" | "novel"; text: string; auto_shots?: boolean; replace_existing?: boolean },
    ) =>
      request<{ imported_scenes: number; imported_shots: number; storyboard: StoryboardData }>(
        `/api/projects/${projectId}/storyboard/import`,
        json(body),
      ),
    aiBreakdown: (
      projectId: string,
      body: {
        text: string;
        style?: string;
        target_shot_duration_s?: number;
        replace_existing?: boolean;
        max_scenes?: number;
      },
    ) =>
      request<{
        imported_characters: number;
        imported_scenes: number;
        imported_shots: number;
        model: string;
        storyboard: StoryboardData;
      }>(`/api/projects/${projectId}/storyboard/ai-breakdown`, json(body)),
    batchGenerate: (
      projectId: string,
      body: {
        mode: "keyframes" | "videos";
        model_id: string;
        scene_id?: string | null;
        aspect_ratio?: string;
        resolution?: string;
        duration?: number | null;
        style?: string;
        negative?: string;
        skip_existing?: boolean;
        entity_ref_mode?: "primary" | "sheet";
        inject_entity_appearance?: boolean;
      },
    ) =>
      request<{
        mode: "keyframes" | "videos";
        queued: number;
        skipped: number;
        job_ids: string[];
        items: { shot_id: string; shot_no: number; scene_id: string; job_id: string }[];
        skipped_items: { shot_id: string; shot_no: number; reason: string }[];
      }>(`/api/projects/${projectId}/storyboard/batch-generate`, json(body)),
    relayPrevTail: (projectId: string, shotId: string) =>
      request<{ asset: Asset | null; shot: StoryboardShot; prev_shot_id: string }>(
        `/api/projects/${projectId}/shots/${shotId}/relay-prev-tail`,
        { method: "POST" },
      ),
    generateShotTts: (
      projectId: string,
      shotId: string,
      body: {
        text?: string;
        voice?: string;
        prompt_text?: string;
        speed?: number;
        response_format?: "wav" | "mp3" | "flac" | "ogg" | "opus";
        sync_duration?: boolean;
      } = {},
    ) =>
      request<{
        asset: Asset | null;
        shot: StoryboardShot;
        duration_ms: number;
        synced_shot_duration_ms: number;
      }>(`/api/projects/${projectId}/shots/${shotId}/tts`, json(body)),
    batchTts: (
      projectId: string,
      body: {
        scene_id?: string | null;
        voice?: string;
        speed?: number;
        response_format?: "wav" | "mp3" | "flac" | "ogg" | "opus";
        skip_existing?: boolean;
        sync_duration?: boolean;
      } = {},
    ) =>
      request<{
        generated: number;
        skipped: number;
        failed: number;
        items: {
          shot_id: string;
          shot_no: number;
          asset_id: string | null;
          duration_ms: number;
          synced_shot_duration_ms: number;
        }[];
        skipped_items: { shot_id: string; shot_no: number; reason: string }[];
        errors: { shot_id: string; shot_no: number; error: string }[];
        storyboard: StoryboardData;
      }>(`/api/projects/${projectId}/storyboard/batch-tts`, json(body)),
    listCharacters: (projectId: string) =>
      request<{ items: StoryCharacter[]; total: number }>(`/api/projects/${projectId}/characters`),
    createCharacter: (
      projectId: string,
      body: {
        name: string;
        appearance?: string;
        voice_preset?: string;
        voice_ref_asset_id?: string | null;
        ref_asset_id?: string | null;
      },
    ) => request<StoryCharacter>(`/api/projects/${projectId}/characters`, json(body)),
    patchCharacter: (
      projectId: string,
      charId: string,
      body: {
        name?: string;
        appearance?: string;
        voice_preset?: string;
        voice_ref_asset_id?: string | null;
        ref_asset_id?: string | null;
      },
    ) => request<StoryCharacter>(`/api/projects/${projectId}/characters/${charId}`, patch(body)),
    deleteCharacter: (projectId: string, charId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/characters/${charId}`, { method: "DELETE" }),
    exportFountainUrl: (projectId: string) => `/api/projects/${projectId}/storyboard/export.fountain`,
    createScene: (
      projectId: string,
      body: { chapter?: string; heading: string; location?: string; time_of_day?: string; summary?: string; body?: string },
    ) => request<StoryScene>(`/api/projects/${projectId}/scenes`, json(body)),
    patchScene: (
      projectId: string,
      sceneId: string,
      body: { chapter?: string; heading?: string; location?: string; time_of_day?: string; summary?: string; body?: string; sort_order?: number },
    ) => request<StoryScene>(`/api/projects/${projectId}/scenes/${sceneId}`, patch(body)),
    deleteScene: (projectId: string, sceneId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/scenes/${sceneId}`, { method: "DELETE" }),
    createShot: (
      projectId: string,
      sceneId: string,
      body: {
        title?: string;
        shot_size?: string;
        camera_angle?: string;
        camera_move?: string;
        duration_ms?: number;
        prompt?: string;
        video_prompt?: string;
        speaker?: string;
        dialogue?: string;
        audio_asset_id?: string | null;
        notes?: string;
        ref_asset_ids?: string[];
        hero_asset_id?: string | null;
      } = {},
    ) => request<StoryboardShot>(`/api/projects/${projectId}/scenes/${sceneId}/shots`, json(body)),
    patchShot: (
      projectId: string,
      shotId: string,
      body: {
        title?: string;
        shot_size?: string;
        camera_angle?: string;
        camera_move?: string;
        duration_ms?: number;
        prompt?: string;
        video_prompt?: string;
        speaker?: string;
        dialogue?: string;
        notes?: string;
        ref_asset_ids?: string[];
        entity_ids?: string[];
        hero_asset_id?: string | null;
        audio_asset_id?: string | null;
        last_frame_asset_id?: string | null;
        sort_order?: number;
      },
    ) => request<StoryboardShot>(`/api/projects/${projectId}/shots/${shotId}`, patch(body)),
    deleteShot: (projectId: string, shotId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/shots/${shotId}`, { method: "DELETE" }),
    reorderShots: (projectId: string, sceneId: string, shotIds: string[]) =>
      request<StoryScene>(`/api/projects/${projectId}/shots/reorder`, json({ scene_id: sceneId, shot_ids: shotIds })),
    bindAsset: (
      projectId: string,
      shotId: string,
      body: { asset_id: string; role?: "keyframe" | "video" | "candidate" | "audio" | "last_frame"; set_hero?: boolean },
    ) => request<StoryboardShot>(`/api/projects/${projectId}/shots/${shotId}/assets`, json(body)),
    unbindAsset: (projectId: string, shotId: string, assetId: string) =>
      request<StoryboardShot>(`/api/projects/${projectId}/shots/${shotId}/assets/${assetId}`, {
        method: "DELETE",
      }),
    generateShot: (
      projectId: string,
      shotId: string,
      body: {
        model_id: string;
        prompt?: string;
        negative?: string;
        aspect_ratio?: string;
        resolution?: string;
        duration?: number;
        use_hero_as_first_frame?: boolean;
        use_last_frame?: boolean;
        style?: string;
        entity_ref_mode?: "primary" | "sheet";
        inject_entity_appearance?: boolean;
      },
    ) =>
      request<GenerateResult & { shot_id: string }>(
        `/api/projects/${projectId}/shots/${shotId}/generate`,
        json(body),
      ),
    aiPlanScene: (
      projectId: string,
      sceneId: string,
      body: { mode?: "image_prompts" | "video_prompts"; style?: string; use_llm?: boolean; apply?: boolean } = {},
    ) =>
      request<{ source: string; note: string | null; updated_count: number; storyboard: StoryboardData }>(
        `/api/projects/${projectId}/scenes/${sceneId}/ai-plan`,
        json(body),
      ),
    generateGrid: (
      projectId: string,
      sceneId: string,
      body: { model_id: string; layout?: "2x2" | "3x3"; shot_ids?: string[]; style?: string; aspect_ratio?: string; resolution?: string },
    ) =>
      request<{ job_id: string; layout: string; shot_ids: string[] }>(
        `/api/projects/${projectId}/scenes/${sceneId}/generate-grid`,
        json(body),
      ),
    splitGridToShots: (
      projectId: string,
      sceneId: string,
      body: { asset_id: string; rows: number; columns: number; shot_ids: string[] },
    ) =>
      request<{ bound: { shot_id: string; asset_id: string }[]; storyboard: StoryboardData }>(
        `/api/projects/${projectId}/scenes/${sceneId}/split-grid-to-shots`,
        json(body),
      ),
    dubShot: (
      projectId: string,
      shotId: string,
      body: { model_id: string; voice?: string; speed?: number; text?: string },
    ) =>
      request<{ job_id: string; shot_id: string; speaker: string; voice: string; speed: number; text: string }>(
        `/api/projects/${projectId}/shots/${shotId}/dub`,
        json(body),
      ),
    dubScene: (
      projectId: string,
      sceneId: string,
      body: { model_id: string; default_voice?: string; speed?: number; overwrite?: boolean },
    ) =>
      request<{ queued: { job_id: string; shot_id: string; voice: string }[]; skipped: number }>(
        `/api/projects/${projectId}/scenes/${sceneId}/dub`,
        json(body),
      ),
  },

  timelines: {
    list: (projectId: string) =>
      request<{ items: Timeline[] }>(`/api/projects/${projectId}/timelines`),
    create: (
      projectId: string,
      body: { name?: string; width?: number; height?: number; fps?: number; from_storyboard?: boolean } = {},
    ) => request<Timeline>(`/api/projects/${projectId}/timelines`, json(body)),
    get: (projectId: string, timelineId: string) =>
      request<Timeline>(`/api/projects/${projectId}/timelines/${timelineId}`),
    update: (
      projectId: string,
      timelineId: string,
      body: {
        name?: string;
        width?: number;
        height?: number;
        fps?: number;
        tracks?: TimelineTrack[];
        save_snapshot?: boolean;
        snapshot_label?: string;
      },
    ) => request<Timeline>(`/api/projects/${projectId}/timelines/${timelineId}`, put(body)),
    remove: (projectId: string, timelineId: string) =>
      request<{ ok: boolean }>(`/api/projects/${projectId}/timelines/${timelineId}`, {
        method: "DELETE",
      }),
    syncStoryboard: (projectId: string, timelineId: string) =>
      request<Timeline>(`/api/projects/${projectId}/timelines/${timelineId}/sync-storyboard`, {
        method: "POST",
      }),
    restoreSnapshot: (projectId: string, timelineId: string, snapshotId: string) =>
      request<Timeline>(
        `/api/projects/${projectId}/timelines/${timelineId}/snapshots/${snapshotId}/restore`,
        { method: "POST" },
      ),
    render: (
      projectId: string,
      timelineId: string,
      options?: {
        burn_subtitles?: boolean;
        transition?: "none" | "fade";
        transition_ms?: number;
        ken_burns?: boolean;
        keep_video_audio?: boolean;
        bgm_ducking?: boolean;
      },
    ) =>
      request<{ item: Asset; subtitle_id: string | null }>(
        `/api/projects/${projectId}/timelines/${timelineId}/render`,
        options ? json(options) : { method: "POST" },
      ),
  },

  generate: (body: GenerateRequest) => request<GenerateResult>("/api/generate", json(body)),
  compilePrompt: (body: Record<string, unknown>) =>
    request<{ prompt: string; negative: string; refs: { index: number; role: string; title: string }[] }>(
      "/api/prompt/compile",
      json(body),
    ),
  cameraPresets: () =>
    request<{ camera_presets: CameraMovePreset[]; voices: VoicePreset[] }>("/api/prompts/camera-presets"),

  jobs: {
    list: (
      params: { status?: string; modality?: string; project_id?: string; q?: string; limit?: number; offset?: number } = {},
    ) => {
      const query = new URLSearchParams();
      if (params.status) query.set("status", params.status);
      if (params.modality) query.set("modality", params.modality);
      if (params.project_id) query.set("project_id", params.project_id);
      if (params.q) query.set("q", params.q);
      query.set("limit", String(params.limit ?? 30));
      query.set("offset", String(params.offset ?? 0));
      return request<JobList>(`/api/jobs?${query.toString()}`);
    },
    get: (id: string) => request<Job>(`/api/jobs/${id}`),
    cancel: (id: string) => request<{ ok: boolean; message: string }>(`/api/jobs/${id}/cancel`, { method: "POST" }),
    retry: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/retry`, { method: "POST" }),
    resume: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/resume`, { method: "POST" }),
    remove: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}`, { method: "DELETE" }),
  },

  assets: {
    list: (
      params: {
        kind?: string;
        favorite?: boolean;
        adopted?: boolean;
        locked?: boolean;
        project_id?: string;
        folder_id?: string;
        q?: string;
        limit?: number;
        offset?: number;
      } = {},
    ) => {
      const query = new URLSearchParams();
      if (params.kind) query.set("kind", params.kind);
      if (params.favorite !== undefined) query.set("favorite", String(params.favorite));
      if (params.adopted !== undefined) query.set("adopted", String(params.adopted));
      if (params.locked !== undefined) query.set("locked", String(params.locked));
      if (params.project_id) query.set("project_id", params.project_id);
      if (params.folder_id) query.set("folder_id", params.folder_id);
      if (params.q) query.set("q", params.q);
      query.set("limit", String(params.limit ?? 40));
      query.set("offset", String(params.offset ?? 0));
      return request<AssetList>(`/api/assets?${query.toString()}`);
    },
    lock: (id: string, locked: boolean) =>
      request<Asset>(`/api/assets/${id}/lock`, json({ locked })),
    assign: (body: { asset_ids: string[]; project_id: string | null; folder_id?: string | null }) =>
      request<{ updated: number; project_id: string | null; folder_id: string | null }>(
        "/api/assets/assign",
        json(body),
      ),
    batchDelete: (assetIds: string[]) =>
      request<{ deleted: number; deleted_ids: string[]; skipped_locked: number; missing: number }>(
        "/api/assets/batch-delete",
        json({ asset_ids: assetIds }),
      ),
    get: (id: string) => request<Asset>(`/api/assets/${id}`),
    refs: (id: string) => request<{ items: AssetRef[] }>(`/api/assets/${id}/refs`),
    lineage: (id: string) => request<AssetLineage>(`/api/assets/${id}/lineage`),
    adopt: (id: string, body: { adopted: boolean; add_to_library?: boolean }) =>
      request<{ item: Asset; library_item: LibraryItem | null; library_created: boolean }>(
        `/api/assets/${id}/adopt`,
        json(body),
      ),
    referenceZipUrl: (id: string) => `/api/assets/${id}/references.zip`,
    importUrl: (url: string) => request<Asset>("/api/assets/import-url", json({ url })),
    split: (id: string, body: { rows: number; columns: number; cells?: number[] }) =>
      request<{ items: Asset[] }>(`/api/assets/${id}/split`, json(body)),
    upscale: (id: string, factor: 2 | 4) =>
      request<Asset>(`/api/assets/${id}/upscale`, json({ factor })),
    trim: (id: string, body: { start_ms: number; end_ms: number; precise?: boolean }) =>
      request<{ item: Asset }>(`/api/assets/${id}/trim`, json(body)),
    extractFrame: (id: string, body: { at_ms: number }) =>
      request<{ item: Asset }>(`/api/assets/${id}/frames`, json(body)),
    setCover: (id: string, body: { at_ms: number }) =>
      request<Asset>(`/api/assets/${id}/cover`, json(body)),
    extractAudio: (id: string, format: "mp3" | "wav" = "mp3") =>
      request<{ item: Asset }>(`/api/assets/${id}/extract-audio`, json({ format })),
    subtitles: {
      list: (assetId: string) =>
        request<{ items: SubtitleTrack[] }>(`/api/assets/${assetId}/subtitles`),
      create: (
        assetId: string,
        body: {
          language?: string;
          label?: string;
          source?: "manual" | "import" | "transcribe";
          segments?: SubtitleSegment[];
          raw_text?: string;
        },
      ) => request<SubtitleTrack>(`/api/assets/${assetId}/subtitles`, json(body)),
      update: (
        assetId: string,
        subtitleId: string,
        body: { language?: string; label?: string; segments?: SubtitleSegment[] },
      ) => request<SubtitleTrack>(`/api/assets/${assetId}/subtitles/${subtitleId}`, put(body)),
      remove: (assetId: string, subtitleId: string) =>
        request<{ ok: boolean }>(`/api/assets/${assetId}/subtitles/${subtitleId}`, {
          method: "DELETE",
        }),
      transcribe: (
        assetId: string,
        body: { channel_id?: string; model?: string; language?: string; label?: string } = {},
      ) => request<SubtitleTrack>(`/api/assets/${assetId}/transcribe`, json(body)),
    },
    versions: (id: string) =>
      request<{ root_id: string; current_id: string; items: Asset[] }>(`/api/assets/${id}/versions`),
    patch: (
      id: string,
      body: {
        favorite?: boolean;
        adopted?: boolean;
        tags?: string;
        width?: number;
        height?: number;
        duration_ms?: number;
        project_id?: string | null;
        folder_id?: string | null;
      },
    ) => request<Asset>(`/api/assets/${id}`, patch(body)),
    remove: (id: string) => request<{ ok: boolean }>(`/api/assets/${id}`, { method: "DELETE" }),
    draft: (id: string) => request<{ prompt: string; negative: string; model_id: string | null; params: Record<string, unknown>; refs: unknown[] }>(`/api/assets/${id}/draft`),
    upload: async (files: File[], opts?: { project_id?: string | null; folder_id?: string | null }) => {
      const form = new FormData();
      files.forEach((file) => form.append("files", file));
      const query = new URLSearchParams();
      if (opts?.project_id) query.set("project_id", opts.project_id);
      if (opts?.folder_id) query.set("folder_id", opts.folder_id);
      const suffix = query.toString() ? `?${query.toString()}` : "";
      return request<{ items: Asset[] }>(`/api/assets/upload${suffix}`, { method: "POST", body: form });
    },
  },

  library: {
    list: (params: {
      kind?: string;
      q?: string;
      category?: string;
      facets?: string[];
      favorite?: boolean;
      depth?: boolean;
      group_poses?: boolean;
      limit?: number;
      offset?: number;
    } = {}) => {
      const query = new URLSearchParams();
      Object.entries(params).forEach(([key, value]) => {
        if (value === undefined || value === "" || value === false) return;
        if (key === "facets" && Array.isArray(value)) {
          value.forEach((facet) => query.append("facet", facet));
          return;
        }
        query.set(key, String(value));
      });
      return request<{ items: LibraryItem[]; total: number; raw_total?: number; grouped?: boolean }>(
        `/api/library?${query.toString()}`,
      );
    },
    random: (params: {
      kind?: string;
      q?: string;
      category?: string;
      facets?: string[];
      exclude?: string[];
      gender?: string;
      match_id?: string;
    } = {}) => {
      const query = new URLSearchParams();
      Object.entries(params).forEach(([key, value]) => {
        if (value === undefined || value === "") return;
        if (key === "facets" && Array.isArray(value)) {
          value.forEach((facet) => query.append("facet", facet));
          return;
        }
        if (key === "exclude" && Array.isArray(value)) {
          if (value.length) query.set("exclude", value.join(","));
          return;
        }
        query.set(key, String(value));
      });
      return request<LibraryItem>(`/api/library/random?${query.toString()}`);
    },
    variants: (id: string) =>
      request<{ group_key: string; items: LibraryItem[] }>(`/api/library/${id}/variants`),
    facets: (params: { kind?: string; q?: string; favorite?: boolean; facets?: string[] } = {}) => {
      const query = new URLSearchParams();
      Object.entries(params).forEach(([key, value]) => {
        if (value === undefined || value === "" || value === false) return;
        if (key === "facets" && Array.isArray(value)) {
          value.forEach((facet) => query.append("facet", facet));
          return;
        }
        query.set(key, String(value));
      });
      return request<LibraryFacets>(`/api/library/facets?${query.toString()}`);
    },
    reclassify: () => request<{ items: number; facets: number }>("/api/library/reclassify", { method: "POST" }),
    packs: () => request<LibraryPacksData>("/api/library/packs"),
    syncPacks: (body: {
      pack_ids: string[];
      proxy_url?: string;
      mirror_prefix?: string;
      target_dir?: string;
      update_existing?: boolean;
    }) => request<LibraryPackTask>("/api/library/packs/sync", json(body)),
    cancelPacks: () =>
      request<{ ok: boolean; canceled: boolean; task: LibraryPackTask | null }>("/api/library/packs/cancel", {
        method: "POST",
      }),
    fromAsset: (assetId: string) =>
      request<{ item: LibraryItem; created: boolean }>(`/api/library/assets/${assetId}`, { method: "POST" }),
    import: (mode: "folder" | "pose_gallery" | "open_pose_costume", path: string, kind: string) =>
      request<{
        added: number;
        updated?: number;
        scanned: number;
        skipped_remote?: number;
        skipped_missing?: number;
        depth_added?: number;
        sources?: Record<string, number>;
        root: string;
      }>("/api/library/import", json({ mode, path, kind })),
    patch: (id: string, body: { favorite?: boolean; tags?: string }) =>
      request<LibraryItem>(`/api/library/${id}`, patch(body)),
    remove: (id: string) => request<{ ok: boolean }>(`/api/library/${id}`, { method: "DELETE" }),
    upload: async (files: File[], kind = "custom") => {
      const form = new FormData();
      files.forEach((file) => form.append("files", file));
      return request<{ items: LibraryItem[] }>(`/api/library/upload?kind=${encodeURIComponent(kind)}`, {
        method: "POST",
        body: form,
      });
    },
  },

  stats: () => request<Stats>("/api/stats"),
  prompts: {
    list: (
      params: { category?: string; q?: string; favorite?: boolean } = {},
      signal?: AbortSignal,
    ) => {
      const query = new URLSearchParams();
      if (params.category) query.set("category", params.category);
      if (params.q) query.set("q", params.q);
      if (params.favorite !== undefined) query.set("favorite", String(params.favorite));
      return request<{ items: PromptItem[]; total: number }>(
        `/api/prompts?${query.toString()}`,
        signal ? { signal } : undefined,
      );
    },
    create: (body: {
      title: string;
      category: string;
      text: string;
      negative?: string;
      tags?: string;
      favorite?: boolean;
    }) => request<PromptItem>("/api/prompts", json(body)),
    update: (id: string, body: Record<string, unknown>) =>
      request<PromptItem>(`/api/prompts/${id}`, put(body)),
    favorite: (id: string) =>
      request<PromptItem>(`/api/prompts/${id}/favorite`, { method: "POST" }),
    remove: (id: string) => request<{ ok: boolean }>(`/api/prompts/${id}`, { method: "DELETE" }),
  },
  enhancePrompt: (body: {
    prompt: string;
    negative?: string;
    style?: string;
    modality?: string;
    has_refs?: boolean;
    language?: string;
    mode?: "llm" | "rules";
  }) => request<PromptEnhanceResult>("/api/prompt/enhance", json(body)),
  system: () => request<SystemInfo>("/api/system"),
  settings: {
    get: () => request<Record<string, string>>("/api/settings"),
    save: (values: Record<string, string>) => request<Record<string, string>>("/api/settings", put({ values })),
    testLlm: (body: { base_url?: string; api_key?: string; model?: string } = {}) =>
      request<{ ok: boolean; model: string; reply: string; message: string }>(
        "/api/settings/llm/test",
        json(body),
      ),
    testTts: (
      body: {
        provider?: "openai_speech" | "cosyvoice";
        base_url?: string;
        api_key?: string;
        model?: string;
        voice?: string;
        text?: string;
      } = {},
    ) =>
      request<{
        ok: boolean;
        provider: string;
        bytes: number;
        mime?: string;
        duration_ms: number;
        audio_data_url?: string;
        message: string;
      }>("/api/settings/tts/test", json(body)),
  },
};

export interface ModelPayload {
  name: string;
  modality: Modality;
  channel_id: string;
  upstream_model: string;
  description: string;
  enabled: boolean;
  caps: Caps;
  params: Record<string, string[]>;
  price: Price;
  overrides: Record<string, unknown>;
}
