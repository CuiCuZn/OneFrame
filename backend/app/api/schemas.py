"""Pydantic request/response schemas for the local API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

NonEmpty80 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
NonEmpty160 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
NonEmpty200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
NonEmpty4000 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class KeyIn(BaseModel):
    label: str = Field(default="", max_length=80)
    secret: NonEmpty4000
    enabled: bool = True


class ChannelIn(BaseModel):
    name: NonEmpty80
    protocol: str = Field(min_length=1, max_length=40)
    base_url: str = Field(default="", max_length=500)
    headers: dict[str, str] = Field(default_factory=dict)
    note: str = Field(default="", max_length=500)
    enabled: bool = True
    max_concurrency: int | None = Field(default=None, ge=1, le=16)
    keys: list[KeyIn] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("服务地址必须以 http:// 或 https:// 开头")
        return value


class PresetChannelIn(BaseModel):
    preset_id: str = Field(min_length=1, max_length=60)
    name: str = Field(default="", max_length=80)
    base_url: str = Field(default="", max_length=500)
    headers: dict[str, str] = Field(default_factory=dict)
    note: str = Field(default="", max_length=500)
    enabled: bool = True
    max_concurrency: int | None = Field(default=None, ge=1, le=16)
    keys: list[KeyIn] = Field(default_factory=list)
    model_keys: list[str] | None = None

    @field_validator("base_url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("服务地址必须以 http:// 或 https:// 开头")
        return value


class RouteIn(BaseModel):
    """Deprecated: v2 binds a model directly to one channel."""

    channel_id: str = ""
    upstream_model: str = ""
    priority: int = 100
    weight: int = 100
    enabled: bool = True
    overrides: dict[str, Any] = Field(default_factory=dict)


class PriceIn(BaseModel):
    mode: Literal["unconfigured", "per_image", "per_request", "per_second", "per_1k_chars"] = "unconfigured"
    amount: float = Field(default=0, ge=0, le=100000)
    currency: str = Field(default="CNY", max_length=8)


class CapsIn(BaseModel):
    max_refs: int = Field(default=0, ge=0, le=16)
    max_count: int = Field(default=1, ge=1, le=16)
    features: list[str] = Field(default_factory=list)
    sizes: list[str] = Field(default_factory=list)
    aspects: list[str] = Field(default_factory=list)


class ModelIn(BaseModel):
    name: NonEmpty80
    modality: Literal["image", "video", "audio"]
    channel_id: str = Field(min_length=1, max_length=64)
    upstream_model: NonEmpty160
    description: str = Field(default="", max_length=500)
    enabled: bool = True
    caps: CapsIn = Field(default_factory=CapsIn)
    params: dict[str, list[str]] = Field(default_factory=dict)
    price: PriceIn = Field(default_factory=PriceIn)
    overrides: dict[str, Any] = Field(default_factory=dict)


class RefIn(BaseModel):
    asset_id: str | None = None
    library_id: str | None = None
    role: str = "reference"
    name: str = ""
    variant: Literal["base", "depth"] = "base"


class GenerateIn(BaseModel):
    model_id: str
    prompt: str = Field(default="", max_length=8000)
    negative: str = Field(default="", max_length=4000)
    count: int = Field(default=1, ge=1, le=16)
    params: dict[str, Any] = Field(default_factory=dict)
    refs: list[RefIn] = Field(default_factory=list, max_length=16)
    style: str = Field(default="none", max_length=40)
    source: str = Field(default="studio", max_length=40)
    tool: Literal["", "extract_costume", "refine", "inpaint", "character"] = ""
    options: dict[str, Any] = Field(default_factory=dict)
    mask: str | None = Field(default=None, max_length=12_000_000)
    matrix_id: str | None = Field(default=None, max_length=64)
    project_id: str | None = Field(default=None, max_length=64)
    folder_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def require_prompt_unless_tool(self):
        if not self.tool and not self.prompt.strip():
            raise ValueError("请先填写提示词")
        return self


class CompileIn(BaseModel):
    refs: list[dict[str, Any]] = Field(default_factory=list)
    style: str = "none"
    extra: str = ""
    subject: str = ""
    language: str = "zh"
    quality: bool = True
    negative: str = ""


class AssetPatch(BaseModel):
    favorite: bool | None = None
    adopted: bool | None = None
    tags: str | None = Field(default=None, max_length=500)
    width: int | None = Field(default=None, ge=1, le=16384)
    height: int | None = Field(default=None, ge=1, le=16384)
    duration_ms: int | None = Field(default=None, ge=1, le=86_400_000)
    project_id: str | None = Field(default=None, max_length=64)
    folder_id: str | None = Field(default=None, max_length=64)


class AssignAssetsIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=200)
    project_id: str | None = Field(default=None, max_length=64)
    folder_id: str | None = Field(default=None, max_length=64)


class BatchDeleteAssetsIn(BaseModel):
    asset_ids: list[str] = Field(min_length=1, max_length=200)


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    cover_asset_id: str | None = Field(default=None, max_length=64)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    cover_asset_id: str | None = Field(default=None, max_length=64)
    status: Literal["active", "archived"] | None = None
    sort_order: int | None = None


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    parent_id: str | None = Field(default=None, max_length=64)
    cover_asset_id: str | None = Field(default=None, max_length=64)


class FolderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    cover_asset_id: str | None = Field(default=None, max_length=64)
    sort_order: int | None = None


class AdoptIn(BaseModel):
    adopted: bool = True
    add_to_library: bool = False


class LockAssetIn(BaseModel):
    locked: bool = True


class AuthSetupIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40)]
    display_name: str = Field(default="", max_length=60)
    password: str = Field(min_length=4, max_length=128)


class AuthLoginIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    password: str = Field(min_length=1, max_length=128)


class AuthModeIn(BaseModel):
    enabled: bool


class UserCreateIn(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40)]
    display_name: str = Field(default="", max_length=60)
    role: Literal["admin", "editor", "viewer"] = "editor"
    password: str = Field(min_length=4, max_length=128)


class UserPatchIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=60)
    role: Literal["admin", "editor", "viewer"] | None = None
    password: str | None = Field(default=None, min_length=4, max_length=128)
    enabled: bool | None = None


class SceneIn(BaseModel):
    chapter: str = Field(default="", max_length=120)
    heading: NonEmpty200
    location: str = Field(default="", max_length=120)
    time_of_day: str = Field(default="", max_length=40)
    summary: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=40000)


class ScenePatch(BaseModel):
    chapter: str | None = Field(default=None, max_length=120)
    heading: str | None = Field(default=None, min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=120)
    time_of_day: str | None = Field(default=None, max_length=40)
    summary: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, max_length=40000)
    sort_order: int | None = None


class StoryImportIn(BaseModel):
    mode: Literal["fountain", "novel"] = "fountain"
    text: str = Field(min_length=1, max_length=200_000)
    auto_shots: bool = True
    replace_existing: bool = False


class ShotIn(BaseModel):
    title: str = Field(default="", max_length=120)
    shot_size: str = Field(default="中景", max_length=40)
    camera_angle: str = Field(default="平视", max_length=40)
    camera_move: str = Field(default="固定", max_length=40)
    duration_ms: int = Field(default=4000, ge=500, le=120_000)
    prompt: str = Field(default="", max_length=4000)
    video_prompt: str = Field(default="", max_length=4000)
    speaker: str = Field(default="", max_length=80)
    dialogue: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=1000)
    ref_asset_ids: list[str] = Field(default_factory=list, max_length=12)
    entity_ids: list[str] = Field(default_factory=list, max_length=12)
    hero_asset_id: str | None = Field(default=None, max_length=64)
    audio_asset_id: str | None = Field(default=None, max_length=64)
    last_frame_asset_id: str | None = Field(default=None, max_length=64)


class ShotPatch(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    shot_size: str | None = Field(default=None, max_length=40)
    camera_angle: str | None = Field(default=None, max_length=40)
    camera_move: str | None = Field(default=None, max_length=40)
    duration_ms: int | None = Field(default=None, ge=500, le=120_000)
    prompt: str | None = Field(default=None, max_length=4000)
    video_prompt: str | None = Field(default=None, max_length=4000)
    speaker: str | None = Field(default=None, max_length=80)
    dialogue: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=1000)
    ref_asset_ids: list[str] | None = Field(default=None, max_length=12)
    entity_ids: list[str] | None = Field(default=None, max_length=12)
    hero_asset_id: str | None = Field(default=None, max_length=64)
    audio_asset_id: str | None = Field(default=None, max_length=64)
    last_frame_asset_id: str | None = Field(default=None, max_length=64)
    sort_order: int | None = None


class CharacterIn(BaseModel):
    name: NonEmpty80
    appearance: str = Field(default="", max_length=2000)
    voice_preset: str = Field(default="", max_length=120)
    voice_ref_asset_id: str | None = Field(default=None, max_length=64)
    ref_asset_id: str | None = Field(default=None, max_length=64)


class CharacterPatch(BaseModel):
    name: NonEmpty80 | None = None
    appearance: str | None = Field(default=None, max_length=2000)
    voice_preset: str | None = Field(default=None, max_length=120)
    voice_ref_asset_id: str | None = Field(default=None, max_length=64)
    ref_asset_id: str | None = Field(default=None, max_length=64)


class StoryAiBreakdownIn(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)
    style: str = Field(default="none", max_length=40)
    target_shot_duration_s: float = Field(default=3.5, ge=2.0, le=12.0)
    replace_existing: bool = False
    max_scenes: int = Field(default=6, ge=1, le=20)


class StoryboardBatchGenerateIn(BaseModel):
    mode: Literal["keyframes", "videos"]
    model_id: str = Field(min_length=1, max_length=64)
    scene_id: str | None = Field(default=None, max_length=64)
    aspect_ratio: str = Field(default="16:9", max_length=16)
    resolution: str = Field(default="", max_length=16)
    duration: int | None = Field(default=None, ge=2, le=30)
    style: str = Field(default="none", max_length=40)
    negative: str = Field(default="", max_length=4000)
    skip_existing: bool = True
    entity_ref_mode: Literal["primary", "sheet"] = "primary"
    inject_entity_appearance: bool = True


class ShotTtsIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    voice: str = Field(default="", max_length=120)
    prompt_text: str = Field(default="", max_length=500)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    response_format: Literal["wav", "mp3", "flac", "ogg", "opus"] = "wav"
    sync_duration: bool = True


class StoryboardBatchTtsIn(BaseModel):
    scene_id: str | None = Field(default=None, max_length=64)
    voice: str = Field(default="", max_length=120)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    response_format: Literal["wav", "mp3", "flac", "ogg", "opus"] = "wav"
    skip_existing: bool = True
    sync_duration: bool = True


class ShotReorderIn(BaseModel):
    scene_id: str = Field(min_length=1, max_length=64)
    shot_ids: list[str] = Field(min_length=1, max_length=500)


class ShotAssetBindIn(BaseModel):
    asset_id: str = Field(min_length=1, max_length=64)
    role: Literal["keyframe", "video", "candidate", "audio", "last_frame"] = "candidate"
    set_hero: bool = False


class ShotGenerateIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=64)
    prompt: str = Field(default="", max_length=8000)
    negative: str = Field(default="", max_length=4000)
    aspect_ratio: str = Field(default="16:9", max_length=16)
    resolution: str = Field(default="1K", max_length=16)
    duration: int | None = Field(default=None, ge=2, le=30)
    use_hero_as_first_frame: bool = True
    use_last_frame: bool = False
    style: str = Field(default="none", max_length=40)
    entity_ref_mode: Literal["primary", "sheet"] = "primary"
    inject_entity_appearance: bool = True


class EntityIn(BaseModel):
    kind: Literal["character", "scene", "prop"]
    name: NonEmpty80
    summary: str = Field(default="", max_length=1000)
    appearance: str = Field(default="", max_length=4000)
    voice_id: str = Field(default="", max_length=80)
    voice_name: str = Field(default="", max_length=80)
    voice_speed: float = Field(default=1.0, ge=0.5, le=2.0)
    primary_asset_id: str | None = Field(default=None, max_length=64)
    sheet_asset_id: str | None = Field(default=None, max_length=64)
    meta: dict[str, Any] = Field(default_factory=dict)


class EntityPatch(BaseModel):
    name: NonEmpty80 | None = None
    summary: str | None = Field(default=None, max_length=1000)
    appearance: str | None = Field(default=None, max_length=4000)
    voice_id: str | None = Field(default=None, max_length=80)
    voice_name: str | None = Field(default=None, max_length=80)
    voice_speed: float | None = Field(default=None, ge=0.5, le=2.0)
    primary_asset_id: str | None = Field(default=None, max_length=64)
    sheet_asset_id: str | None = Field(default=None, max_length=64)
    meta: dict[str, Any] | None = None
    sort_order: int | None = None


class EntityExtractIn(BaseModel):
    text: str = Field(default="", max_length=200_000)
    use_llm: bool = True


class EntityGenerateIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=64)
    mode: Literal["primary", "sheet"] = "primary"
    style: str = Field(default="none", max_length=40)
    aspect_ratio: str = Field(default="", max_length=16)
    resolution: str = Field(default="1K", max_length=16)
    extra_prompt: str = Field(default="", max_length=2000)


class SceneAiPlanIn(BaseModel):
    mode: Literal["image_prompts", "video_prompts"] = "video_prompts"
    style: str = Field(default="none", max_length=40)
    use_llm: bool = True
    apply: bool = True


class SceneGridGenerateIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=64)
    layout: Literal["2x2", "3x3"] = "2x2"
    shot_ids: list[str] = Field(default_factory=list, max_length=9)
    style: str = Field(default="none", max_length=40)
    aspect_ratio: str = Field(default="16:9", max_length=16)
    resolution: str = Field(default="2K", max_length=16)


class SplitGridToShotsIn(BaseModel):
    asset_id: str = Field(min_length=1, max_length=64)
    rows: int = Field(default=2, ge=1, le=3)
    columns: int = Field(default=2, ge=1, le=3)
    shot_ids: list[str] = Field(min_length=1, max_length=9)


class ShotDubIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=64)
    voice: str = Field(default="", max_length=80)
    speed: float | None = Field(default=None, ge=0.5, le=2.0)
    text: str = Field(default="", max_length=2000)


class SceneDubIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=64)
    default_voice: str = Field(default="alloy", max_length=80)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    overwrite: bool = False


class ResolveRefsIn(BaseModel):
    prompt: str = Field(default="", max_length=8000)
    refs: list[dict[str, Any]] = Field(default_factory=list, max_length=16)
    first_frame_mode: bool = False


class TimelineClipIn(BaseModel):
    id: str = Field(default="", max_length=64)
    asset_id: str | None = Field(default=None, max_length=64)
    shot_id: str | None = Field(default=None, max_length=64)
    label: str = Field(default="", max_length=120)
    start_ms: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=4000, ge=100, le=3_600_000)
    trim_start_ms: int = Field(default=0, ge=0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    text: str = Field(default="", max_length=2000)


class TimelineTrackIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["video", "audio", "subtitle"]
    name: str = Field(min_length=1, max_length=80)
    muted: bool = False
    clips: list[TimelineClipIn] = Field(default_factory=list, max_length=500)


class TimelineCreateIn(BaseModel):
    name: NonEmpty80 = "主时间线"
    width: int = Field(default=1280, ge=320, le=3840)
    height: int = Field(default=720, ge=240, le=2160)
    fps: int = Field(default=24, ge=12, le=60)
    from_storyboard: bool = False


class TimelineUpdateIn(BaseModel):
    name: NonEmpty80 | None = None
    width: int | None = Field(default=None, ge=320, le=3840)
    height: int | None = Field(default=None, ge=240, le=2160)
    fps: int | None = Field(default=None, ge=12, le=60)
    tracks: list[TimelineTrackIn] | None = None
    save_snapshot: bool = False
    snapshot_label: str = Field(default="", max_length=120)


class TimelineRenderIn(BaseModel):
    burn_subtitles: bool = False
    transition: Literal["none", "fade"] = "none"
    transition_ms: int = Field(default=300, ge=50, le=2000)
    ken_burns: bool = False
    keep_video_audio: bool = False
    bgm_ducking: bool = False


class CanvasNodeIn(BaseModel):
    id: NonEmpty80
    type: str = Field(default="note", max_length=40)
    title: str = Field(default="", max_length=120)
    x: float = 0
    y: float = 0
    data: dict[str, Any] = Field(default_factory=dict)


class CanvasEdgeIn(BaseModel):
    id: str = Field(default="", max_length=80)
    source: NonEmpty80
    target: NonEmpty80


class CanvasCreateIn(BaseModel):
    name: NonEmpty80 = "创意画布"


class CanvasUpdateIn(BaseModel):
    name: NonEmpty80 | None = None
    nodes: list[CanvasNodeIn] | None = Field(default=None, max_length=300)
    edges: list[CanvasEdgeIn] | None = Field(default=None, max_length=600)
    viewport: dict[str, Any] | None = None


class CanvasRunNodeIn(BaseModel):
    model_id: str | None = Field(default=None, max_length=64)
    aspect_ratio: str | None = Field(default=None, max_length=16)
    resolution: str | None = Field(default=None, max_length=16)
    camera_preset: str | None = Field(default=None, max_length=64)


class SplitIn(BaseModel):
    rows: int = Field(default=2, ge=1, le=4)
    columns: int = Field(default=2, ge=1, le=4)
    cells: list[int] | None = Field(default=None, max_length=16)


class UpscaleIn(BaseModel):
    factor: Literal[2, 4] = 2


class TrimIn(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    precise: bool = False


class FrameIn(BaseModel):
    at_ms: int = Field(ge=0)


class CoverIn(BaseModel):
    at_ms: int = Field(ge=0)


class ExtractAudioIn(BaseModel):
    format: Literal["mp3", "wav"] = "mp3"


class SubtitleSegmentIn(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)


class SubtitleIn(BaseModel):
    language: str = Field(default="zh", max_length=24)
    label: str = Field(default="默认字幕", max_length=80)
    source: Literal["manual", "import", "transcribe"] = "manual"
    segments: list[SubtitleSegmentIn] = Field(default_factory=list, max_length=5000)
    raw_text: str | None = Field(default=None, max_length=1_000_000)


class SubtitleUpdateIn(BaseModel):
    language: str | None = Field(default=None, max_length=24)
    label: str | None = Field(default=None, max_length=80)
    segments: list[SubtitleSegmentIn] | None = Field(default=None, max_length=5000)


class TranscribeIn(BaseModel):
    channel_id: str | None = Field(default=None, max_length=64)
    model: str = Field(default="whisper-1", min_length=1, max_length=120)
    language: str = Field(default="", max_length=24)
    label: str = Field(default="", max_length=80)


class PromptIn(BaseModel):
    title: NonEmpty80
    category: Literal["quality", "camera", "lighting", "style", "custom"] = "custom"
    text: NonEmpty4000
    negative: str = Field(default="", max_length=4000)
    tags: str = Field(default="", max_length=200)
    favorite: bool = False


class EnhanceIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    negative: str = Field(default="", max_length=4000)
    style: str = Field(default="none", max_length=40)
    modality: Literal["image", "video"] = "image"
    has_refs: bool = False
    language: Literal["zh", "en"] = "zh"
    mode: Literal["rules", "llm"] = "rules"


class LibraryPatch(BaseModel):
    favorite: bool | None = None
    tags: str | None = Field(default=None, max_length=500)


class ImportIn(BaseModel):
    mode: Literal["folder", "pose_gallery", "open_pose_costume"] = "folder"
    path: str
    kind: str = "other"


class LibraryPackSyncIn(BaseModel):
    pack_ids: list[str] = Field(min_length=1, max_length=10)
    proxy_url: str = Field(default="", max_length=500)
    mirror_prefix: str = Field(default="", max_length=500)
    target_dir: str = Field(default="", max_length=500)
    update_existing: bool = False


class SettingsIn(BaseModel):
    values: dict[str, str]


class LlmTestIn(BaseModel):
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=4000)
    model: str | None = Field(default=None, max_length=160)


class TtsTestIn(BaseModel):
    provider: Literal["openai_speech", "cosyvoice"] | None = None
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=4000)
    model: str | None = Field(default=None, max_length=160)
    voice: str | None = Field(default=None, max_length=120)
    text: str = Field(default="你好，这是一段配音连通性测试。", max_length=300)
