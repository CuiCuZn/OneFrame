import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Bot,
  Box,
  Check,
  Clapperboard,
  Download,
  FileUp,
  Film,
  Grid2x2,
  Headphones,
  Image as ImageIcon,
  Images,
  Layers,
  Link2,
  Loader2,
  MapPin,
  Mic,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  UserRound,
  Users,
  Video,
  Volume2,
  Wand2,
  Zap,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useInterval } from "../lib/hooks";
import { useStore } from "../lib/store";
import type {
  Asset,
  Model,
  ProjectEntity,
  ProjectEntityKind,
  StoryboardData,
  StoryboardShot,
  StoryCharacter,
  StoryScene,
  VoicePreset,
} from "../lib/types";
import { Badge, Button, Chip, EmptyState, Field, IconButton, Modal } from "../components/ui";

const DIRECTOR_PREFS_KEY = "oneframe.director.prefs.v1";

interface DirectorPrefs {
  imageModelId?: string;
  videoModelId?: string;
  audioModelId?: string;
  aspectRatio?: string;
  entityRefMode?: "primary" | "sheet";
  injectAppearance?: boolean;
  entitiesOpen?: boolean;
  activeSceneByProject?: Record<string, string>;
}

function readDirectorPrefs(): DirectorPrefs {
  try {
    const raw = window.localStorage.getItem(DIRECTOR_PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as DirectorPrefs) : {};
  } catch {
    return {};
  }
}

function saveDirectorPrefs(patch: Partial<DirectorPrefs>): void {
  try {
    const next = { ...readDirectorPrefs(), ...patch };
    window.localStorage.setItem(DIRECTOR_PREFS_KEY, JSON.stringify(next));
  } catch {
    // Ignore storage quota or private-mode errors
  }
}

function fmtSeconds(ms: number): string {
  const sec = Math.max(0, ms) / 1000;
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

export default function Director({
  onGoStudio,
  onGoProjects,
}: {
  onGoStudio: () => void;
  onGoProjects: () => void;
}) {
  const {
    projects,
    activeProjectId,
    setActiveProjectId,
    models,
    refreshActiveJobs,
    toast,
  } = useStore();

  const resolvedProjectId = useMemo(() => {
    if (activeProjectId && projects.some((p) => p.id === activeProjectId)) return activeProjectId;
    return projects.find((p) => p.status === "active")?.id ?? projects[0]?.id ?? "";
  }, [activeProjectId, projects]);

  const initialPrefs = useMemo(() => readDirectorPrefs(), []);
  const [board, setBoard] = useState<StoryboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [activeSceneId, setActiveSceneId] = useState("");
  const [imageModelId, setImageModelId] = useState(initialPrefs.imageModelId ?? "");
  const [videoModelId, setVideoModelId] = useState(initialPrefs.videoModelId ?? "");
  const [audioModelId, setAudioModelId] = useState(initialPrefs.audioModelId ?? "");
  const [aspectRatio, setAspectRatio] = useState(initialPrefs.aspectRatio ?? "16:9");
  const [entityRefMode, setEntityRefMode] = useState<"primary" | "sheet">(
    initialPrefs.entityRefMode === "sheet" ? "sheet" : "primary",
  );
  const [injectAppearance, setInjectAppearance] = useState(
    initialPrefs.injectAppearance !== undefined ? Boolean(initialPrefs.injectAppearance) : true,
  );

  const [importModal, setImportModal] = useState<{ open: boolean; mode: "ai" | "fountain" | "novel" }>({
    open: false,
    mode: "ai",
  });
  const [sceneModal, setSceneModal] = useState<{ open: boolean; scene?: StoryScene }>({ open: false });
  const [entityModal, setEntityModal] = useState<{ open: boolean; entity?: ProjectEntity; initialKind?: ProjectEntityKind }>({ open: false });
  const [entityDetailId, setEntityDetailId] = useState<string | null>(null);
  const [entityKindFilter, setEntityKindFilter] = useState<"" | ProjectEntityKind>("");
  const [entitiesOpen, setEntitiesOpen] = useState(
    initialPrefs.entitiesOpen !== undefined ? Boolean(initialPrefs.entitiesOpen) : true,
  );
  const [extractingEntities, setExtractingEntities] = useState(false);
  const [planningScene, setPlanningScene] = useState(false);
  const [dubbingScene, setDubbingScene] = useState(false);
  const [voices, setVoices] = useState<VoicePreset[]>([]);
  const [charactersOpen, setCharactersOpen] = useState(false);
  const [batchModal, setBatchModal] = useState<{ open: boolean; mode: "keyframes" | "videos" }>({
    open: false,
    mode: "keyframes",
  });
  const [batchTtsOpen, setBatchTtsOpen] = useState(false);
  const [pickerShot, setPickerShot] = useState<StoryboardShot | null>(null);
  const [pendingJobs, setPendingJobs] = useState<Record<string, string>>({}); // targetKey -> jobId
  const [relayingShotId, setRelayingShotId] = useState<string | null>(null);
  const [ttsShotId, setTtsShotId] = useState<string | null>(null);

  const imageModels = useMemo(
    () => models.filter((m) => m.modality === "image" && m.available),
    [models],
  );
  const videoModels = useMemo(
    () => models.filter((m) => m.modality === "video" && m.available),
    [models],
  );
  const audioModels = useMemo(
    () => models.filter((m) => m.modality === "audio" && m.available),
    [models],
  );

  useEffect(() => {
    api.cameraPresets().then((res) => setVoices(res.voices)).catch(() => {});
  }, []);

  useEffect(() => {
    if (imageModels.length === 0) return;
    if (!imageModelId || !imageModels.some((m) => m.id === imageModelId)) {
      setImageModelId(imageModels[0].id);
    }
  }, [imageModelId, imageModels]);

  useEffect(() => {
    if (videoModels.length === 0) return;
    if (!videoModelId || !videoModels.some((m) => m.id === videoModelId)) {
      setVideoModelId(videoModels[0].id);
    }
  }, [videoModelId, videoModels]);

  useEffect(() => {
    if (audioModels.length === 0) return;
    if (!audioModelId || !audioModels.some((m) => m.id === audioModelId)) {
      setAudioModelId(audioModels[0].id);
    }
  }, [audioModelId, audioModels]);

  useEffect(() => {
    saveDirectorPrefs({
      imageModelId,
      videoModelId,
      audioModelId,
      aspectRatio,
      entityRefMode,
      injectAppearance,
      entitiesOpen,
    });
  }, [imageModelId, videoModelId, audioModelId, aspectRatio, entityRefMode, injectAppearance, entitiesOpen]);

  useEffect(() => {
    if (!resolvedProjectId || !activeSceneId) return;
    const prevMap = readDirectorPrefs().activeSceneByProject ?? {};
    if (prevMap[resolvedProjectId] !== activeSceneId) {
      saveDirectorPrefs({
        activeSceneByProject: { ...prevMap, [resolvedProjectId]: activeSceneId },
      });
    }
  }, [resolvedProjectId, activeSceneId]);

  const loadBoard = useCallback(
    async (silent = false) => {
      if (!resolvedProjectId) {
        setBoard(null);
        return;
      }
      if (!silent) setLoading(true);
      try {
        const data = await api.storyboard.get(resolvedProjectId);
        setBoard(data);
        setActiveSceneId((current) => {
          if (current && data.scenes.some((s) => s.id === current)) return current;
          const remembered = readDirectorPrefs().activeSceneByProject?.[resolvedProjectId];
          if (remembered && data.scenes.some((s) => s.id === remembered)) return remembered;
          return data.scenes[0]?.id ?? "";
        });
      } catch (error) {
        if (!silent) {
          toast(error instanceof ApiError ? error.message : "读取分镜板失败", "error");
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [resolvedProjectId, toast],
  );

  useEffect(() => {
    void loadBoard();
  }, [loadBoard]);

  // Poll pending shot generation jobs until terminal, then auto-refresh storyboard.
  const hasPending = Object.keys(pendingJobs).length > 0;
  useInterval(
    () => {
      void (async () => {
        const entries = Object.entries(pendingJobs);
        if (!entries.length) return;
        const finishedIds: string[] = [];
        for (const [shotId, jobId] of entries) {
          try {
            const job = await api.jobs.get(jobId);
            if (["succeeded", "failed", "canceled", "uncertain"].includes(job.status)) {
              finishedIds.push(shotId);
              if (job.status === "succeeded") {
                toast("镜头生成完成并已自动绑定到分镜", "success");
              } else if (job.status === "failed") {
                toast(`镜头生成失败：${job.error || "未知原因"}`, "error");
              }
            }
          } catch {
            finishedIds.push(shotId);
          }
        }
        if (finishedIds.length) {
          setPendingJobs((current) => {
            const next = { ...current };
            for (const sid of finishedIds) delete next[sid];
            return next;
          });
          await loadBoard(true);
          void refreshActiveJobs();
        }
      })();
    },
    hasPending ? 2000 : null,
  );

  const activeScene = board?.scenes.find((s) => s.id === activeSceneId) ?? board?.scenes[0] ?? null;
  const grammar = board?.grammar ?? {
    shot_sizes: ["大特写", "特写", "近景", "中景", "全景", "远景"],
    camera_angles: ["平视", "俯拍", "仰拍", "过肩", "主观视角"],
    camera_moves: ["固定", "推镜", "拉镜", "横摇", "跟拍", "环绕"],
  };

  const addShot = async () => {
    if (!resolvedProjectId || !activeScene) return;
    try {
      await api.storyboard.createShot(resolvedProjectId, activeScene.id, {
        title: `镜头 ${activeScene.shots.length + 1}`,
        shot_size: "中景",
        camera_angle: "平视",
        camera_move: "固定",
        duration_ms: 4000,
      });
      await loadBoard(true);
      toast("已新增镜头", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "新增镜头失败", "error");
    }
  };

  const updateShot = async (shot: StoryboardShot, patchBody: Parameters<typeof api.storyboard.patchShot>[2]) => {
    if (!resolvedProjectId) return;
    try {
      await api.storyboard.patchShot(resolvedProjectId, shot.id, patchBody);
      await loadBoard(true);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存镜头失败", "error");
    }
  };

  const removeShot = async (shot: StoryboardShot) => {
    if (!resolvedProjectId || !window.confirm(`删除镜头 #${shot.shot_no}「${shot.title}」？`)) return;
    try {
      await api.storyboard.deleteShot(resolvedProjectId, shot.id);
      await loadBoard(true);
      toast("镜头已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const moveShot = async (shot: StoryboardShot, delta: -1 | 1) => {
    if (!resolvedProjectId || !activeScene) return;
    const list = [...activeScene.shots];
    const index = list.findIndex((item) => item.id === shot.id);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= list.length) return;
    [list[index], list[target]] = [list[target], list[index]];
    try {
      await api.storyboard.reorderShots(
        resolvedProjectId,
        activeScene.id,
        list.map((item) => item.id),
      );
      await loadBoard(true);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "调整顺序失败", "error");
    }
  };

  const removeScene = async (scene: StoryScene) => {
    if (!resolvedProjectId || !window.confirm(`删除场次「${scene.heading}」及其下 ${scene.shot_count} 个镜头？`)) {
      return;
    }
    try {
      await api.storyboard.deleteScene(resolvedProjectId, scene.id);
      await loadBoard(true);
      toast("场次已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const generateShot = async (shot: StoryboardShot, modality: "image" | "video", useLastFrame = false) => {
    if (!resolvedProjectId) return;
    const modelId = modality === "image" ? imageModelId : videoModelId;
    if (!modelId) {
      toast(
        modality === "image"
          ? "没有可用的图像模型，请先在「模型与密钥」接入"
          : "没有可用的视频模型，请先在「模型与密钥」接入",
        "error",
      );
      return;
    }
    try {
      const res = await api.storyboard.generateShot(resolvedProjectId, shot.id, {
        model_id: modelId,
        aspect_ratio: aspectRatio,
        use_hero_as_first_frame: modality === "video",
        use_last_frame: modality === "video" && useLastFrame && Boolean(shot.last_frame_asset_id),
        entity_ref_mode: entityRefMode,
        inject_entity_appearance: injectAppearance,
      });
      setPendingJobs((current) => ({ ...current, [shot.id]: res.job_id }));
      void refreshActiveJobs();
      toast(
        modality === "image" ? `镜头 #${shot.shot_no} 关键帧已提交生成` : `镜头 #${shot.shot_no} 视频已提交生成`,
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提交生成失败", "error");
    }
  };

  const dubShot = async (shot: StoryboardShot) => {
    if (!resolvedProjectId) return;
    if (!audioModelId) {
      toast("没有可用的配音模型，请先在「模型与密钥」接入 TTS 或使用离线演示配音", "error");
      return;
    }
    try {
      const res = await api.storyboard.dubShot(resolvedProjectId, shot.id, { model_id: audioModelId });
      setPendingJobs((current) => ({ ...current, [`dub:${shot.id}`]: res.job_id }));
      void refreshActiveJobs();
      toast(`已提交配音（音色：${res.voice}${res.speaker ? ` · ${res.speaker}` : ""}）`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "配音提交失败", "error");
    }
  };

  const dubActiveScene = async () => {
    if (!resolvedProjectId || !activeScene) return;
    if (!audioModelId) {
      toast("没有可用的配音模型，请先在「模型与密钥」接入 TTS", "error");
      return;
    }
    setDubbingScene(true);
    try {
      const res = await api.storyboard.dubScene(resolvedProjectId, activeScene.id, {
        model_id: audioModelId,
        overwrite: false,
      });
      setPendingJobs((current) => {
        const next = { ...current };
        for (const q of res.queued) next[`dub:${q.shot_id}`] = q.job_id;
        return next;
      });
      void refreshActiveJobs();
      toast(`已批量提交 ${res.queued.length} 条镜头配音任务`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "批量配音失败", "error");
    } finally {
      setDubbingScene(false);
    }
  };

  const extractProjectEntities = async () => {
    if (!resolvedProjectId) return;
    setExtractingEntities(true);
    try {
      const res = await api.entities.extract(resolvedProjectId, { use_llm: true });
      await loadBoard(true);
      toast(
        `已提取资产：新增 ${res.created} 项、更新 ${res.updated} 项（${res.source === "llm" ? "AI" : "本地规则"}）`,
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提取资产失败", "error");
    } finally {
      setExtractingEntities(false);
    }
  };

  const generateEntityAsset = async (entity: ProjectEntity, mode: "primary" | "sheet") => {
    if (!resolvedProjectId) return;
    if (!imageModelId) {
      toast("没有可用的图像模型，请先在「模型与密钥」接入", "error");
      return;
    }
    try {
      const res = await api.entities.generate(resolvedProjectId, entity.id, {
        model_id: imageModelId,
        mode,
      });
      setPendingJobs((current) => ({ ...current, [`entity:${entity.id}:${mode}`]: res.job_id }));
      void refreshActiveJobs();
      toast(`已提交「${entity.name}」${mode === "sheet" ? "设定卡" : "主图"}生成`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "生成实体图失败", "error");
    }
  };

  const removeEntity = async (entity: ProjectEntity) => {
    if (!resolvedProjectId || !window.confirm(`删除资产「${entity.name}」？`)) return;
    try {
      await api.entities.remove(resolvedProjectId, entity.id);
      await loadBoard(true);
      toast("资产已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const runAiPlanScene = async (mode: "image_prompts" | "video_prompts") => {
    if (!resolvedProjectId || !activeScene) return;
    setPlanningScene(true);
    try {
      const res = await api.storyboard.aiPlanScene(resolvedProjectId, activeScene.id, {
        mode,
        use_llm: true,
        apply: true,
      });
      setBoard(res.storyboard);
      toast(
        `已完成 ${res.updated_count} 个镜头的${mode === "video_prompts" ? "连贯视频词" : "分镜绘图词"}规划（${res.source === "llm" ? "AI" : "本地规则"}）`,
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "AI 规划失败", "error");
    } finally {
      setPlanningScene(false);
    }
  };

  const generateSceneGrid = async (layout: "2x2" | "3x3") => {
    if (!resolvedProjectId || !activeScene) return;
    if (!imageModelId) {
      toast("宫格分镜需要选择一个可用图像模型", "error");
      return;
    }
    try {
      const res = await api.storyboard.generateGrid(resolvedProjectId, activeScene.id, {
        model_id: imageModelId,
        layout,
        aspect_ratio: aspectRatio,
      });
      setPendingJobs((current) => ({ ...current, [`grid:${activeScene.id}`]: res.job_id }));
      void refreshActiveJobs();
      toast(`已提交 ${layout} 宫格分镜，出图后将自动切分回填至 ${res.shot_ids.length} 个镜头`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提交宫格分镜失败", "error");
    }
  };

  const sendShotToStudio = (shot: StoryboardShot) => {
    if (!resolvedProjectId) return;
    setActiveProjectId(resolvedProjectId);
    const refs = [
      ...(shot.hero_asset && shot.hero_asset.kind === "image"
        ? [{ asset_id: shot.hero_asset.id, role: "reference", name: `镜头 #${shot.shot_no} 主图` }]
        : []),
      ...shot.ref_asset_ids
        .filter((id) => id !== shot.hero_asset_id)
        .map((id) => ({ asset_id: id, role: "reference", name: "分镜参考" })),
    ];
    const draft = {
      prompt: shot.prompt || shot.title,
      negative: "",
      model_id: imageModelId || null,
      params: { aspect_ratio: aspectRatio },
      refs,
    };
    window.localStorage.setItem("of.pendingDraft", JSON.stringify(draft));
    onGoStudio();
  };

  const relayPrevTail = async (shot: StoryboardShot) => {
    if (!resolvedProjectId) return;
    setRelayingShotId(shot.id);
    try {
      await api.storyboard.relayPrevTail(resolvedProjectId, shot.id);
      await loadBoard(true);
      toast(`已抽取上一镜尾帧并设为镜头 #${shot.shot_no} 首帧`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "尾帧抽取失败", "error");
    } finally {
      setRelayingShotId(null);
    }
  };

  const generateShotTts = async (shot: StoryboardShot) => {
    if (!resolvedProjectId) return;
    if (!shot.dialogue.trim()) {
      toast("请先给该镜头填写对白或旁白文本", "error");
      return;
    }
    setTtsShotId(shot.id);
    try {
      const res = await api.storyboard.generateShotTts(resolvedProjectId, shot.id, {
        sync_duration: true,
      });
      await loadBoard(true);
      const sec = res.duration_ms > 0 ? `${(res.duration_ms / 1000).toFixed(2)}s` : "已保存";
      toast(
        `镜头 #${shot.shot_no} 配音完成（${sec}，镜头时长已同步为 ${(res.synced_shot_duration_ms / 1000).toFixed(1)}s）`,
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "配音生成失败", "error");
    } finally {
      setTtsShotId(null);
    }
  };

  const orderedShots = useMemo(
    () => (board ? board.scenes.flatMap((s) => s.shots) : []),
    [board],
  );
  const prevShotMap = useMemo(() => {
    const map = new Map<string, StoryboardShot | null>();
    orderedShots.forEach((s, idx) => {
      map.set(s.id, idx > 0 ? orderedShots[idx - 1] : null);
    });
    return map;
  }, [orderedShots]);

  if (projects.length === 0) {
    return (
      <div className="panel">
        <EmptyState
          icon={<Clapperboard size={22} />}
          title="先创建一个项目"
          description="剧本、场次与分镜表均归属于具体项目下管理；请先前往「项目」新建一个短片或企划项目。"
          action={
            <Button variant="primary" icon={<Plus size={15} />} onClick={onGoProjects}>
              前往新建项目
            </Button>
          }
        />
      </div>
    );
  }

  return (
    <>
      <div className="page-toolbar">
        <div className="page-toolbar-left">
          <select
            className="select select-compact"
            value={resolvedProjectId}
            onChange={(event) => setActiveProjectId(event.target.value)}
            title="切换当前导演台项目"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                项目：{p.name}
              </option>
            ))}
          </select>
          {board && (
            <span className="page-toolbar-stat">
              <b>{board.scene_count}</b> 场次
            </span>
          )}
        </div>
        <div className="page-toolbar-right">
          <Button
            variant="ghost"
            size="sm"
            icon={<Users size={14} />}
            onClick={() => setCharactersOpen(true)}
          >
            角色档案 ({board?.character_count ?? 0})
          </Button>
          <Button
            variant="soft"
            size="sm"
            icon={<Bot size={14} />}
            onClick={() => setImportModal({ open: true, mode: "ai" })}
          >
            AI 智能拆剧本
          </Button>
          <Button
            variant="ghost"
            size="sm"
            icon={<FileUp size={14} />}
            onClick={() => setImportModal({ open: true, mode: "fountain" })}
          >
            导入剧本 / 小说
          </Button>
          {board && board.scene_count > 0 && (
            <a className="btn btn-soft btn-sm" href={api.storyboard.exportFountainUrl(resolvedProjectId)}>
              <Download size={14} /> 导出 .fountain
            </a>
          )}
          <Button
            variant="primary"
            size="sm"
            icon={<Plus size={14} />}
            onClick={() => setSceneModal({ open: true })}
          >
            新建场次
          </Button>
        </div>
      </div>

      {loading && !board ? (
        <div className="loading-row">
          <Loader2 size={16} className="spin" /> 正在读取剧本与分镜…
        </div>
      ) : (
        <>
          <section className="panel" style={{ flex: "none", width: "100%", minWidth: 0, maxWidth: "100%", boxSizing: "border-box", marginBottom: 10, padding: "10px 14px" }}>
            <div className="row" style={{ gap: 8, flexWrap: "wrap", minWidth: 0 }}>
              <strong style={{ fontSize: 13 }}>
                项目 RPS 资产库（角色 / 场景 / 道具 · {board?.entities?.length ?? 0}）
              </strong>
              <Chip active={entityKindFilter === ""} onClick={() => setEntityKindFilter("")}>
                全部
              </Chip>
              <Chip active={entityKindFilter === "character"} onClick={() => setEntityKindFilter("character")}>
                <UserRound size={12} /> 角色
              </Chip>
              <Chip active={entityKindFilter === "scene"} onClick={() => setEntityKindFilter("scene")}>
                <MapPin size={12} /> 场景
              </Chip>
              <Chip active={entityKindFilter === "prop"} onClick={() => setEntityKindFilter("prop")}>
                <Box size={12} /> 道具
              </Chip>
              <span className="spacer" />
              <Button
                size="sm"
                variant="soft"
                icon={<Wand2 size={13} />}
                loading={extractingEntities}
                disabled={!board || board.scene_count === 0}
                title={board && board.scene_count > 0 ? "从已导入剧本自动提取角色、场景和道具" : "请先导入剧本或新建场次，或直接点击右侧「新建资产」"}
                onClick={() => void extractProjectEntities()}
              >
                从剧本自动提取
              </Button>
              <Button
                size="sm"
                variant="primary"
                icon={<Plus size={13} />}
                onClick={() =>
                  setEntityModal({ open: true, initialKind: entityKindFilter || "character" })
                }
              >
                {entityKindFilter === "scene"
                  ? "新建场景"
                  : entityKindFilter === "prop"
                    ? "新建道具"
                    : entityKindFilter === "character"
                      ? "新建角色"
                      : "新建资产"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEntitiesOpen((v) => !v)}>
                {entitiesOpen ? "收起" : "展开"}
              </Button>
            </div>

            {entitiesOpen && (
              <div style={{ marginTop: 10, maxHeight: 220, overflowY: "auto", paddingRight: 2 }}>
                {(board?.entities ?? []).filter((e) => !entityKindFilter || e.kind === entityKindFilter).length === 0 ? (
                  <p className="panel-hint" style={{ margin: 0 }}>
                    暂无{entityKindFilter === "character" ? "角色" : entityKindFilter === "scene" ? "场景" : entityKindFilter === "prop" ? "道具" : "实体"}资产。点击右上角「新建资产」（可在弹窗切换 角色 / 场景 / 道具），或导入剧本后点「从剧本自动提取」。
                  </p>
                ) : (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 10 }}>
                    {(board?.entities ?? [])
                      .filter((e) => !entityKindFilter || e.kind === entityKindFilter)
                      .map((ent) => {
                        const thumb = ent.primary_asset?.thumb_url || ent.sheet_asset?.thumb_url || "";
                        const busyPrimary = Boolean(pendingJobs[`entity:${ent.id}:primary`]);
                        const busySheet = Boolean(pendingJobs[`entity:${ent.id}:sheet`]);
                        return (
                          <div
                            key={ent.id}
                            style={{
                              border: "1px solid var(--line)",
                              borderRadius: 10,
                              padding: 9,
                              display: "flex",
                              flexDirection: "column",
                              gap: 6,
                              background: "var(--surface-2, var(--surface))",
                            }}
                          >
                            <div
                              role="button"
                              tabIndex={0}
                              className="row"
                              style={{ gap: 8, alignItems: "flex-start", cursor: "pointer", minWidth: 0 }}
                              title="点击查看详情与大图"
                              onClick={() => setEntityDetailId(ent.id)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault();
                                  setEntityDetailId(ent.id);
                                }
                              }}
                            >
                              {thumb ? (
                                <img
                                  src={thumb}
                                  alt={ent.name}
                                  style={{ width: 46, height: 46, borderRadius: 6, objectFit: "cover", flexShrink: 0 }}
                                />
                              ) : (
                                <div
                                  style={{
                                    width: 46,
                                    height: 46,
                                    borderRadius: 6,
                                    border: "1px dashed var(--line)",
                                    display: "grid",
                                    placeItems: "center",
                                    flexShrink: 0,
                                    color: "var(--ink-3)",
                                  }}
                                >
                                  {ent.kind === "character" ? (
                                    <UserRound size={16} />
                                  ) : ent.kind === "scene" ? (
                                    <MapPin size={16} />
                                  ) : (
                                    <Box size={16} />
                                  )}
                                </div>
                              )}
                              <div style={{ minWidth: 0, flex: 1 }}>
                                <div className="row" style={{ gap: 4 }}>
                                  <strong style={{ fontSize: 12.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                    {ent.name}
                                  </strong>
                                  <Badge tone={ent.kind === "character" ? "accent" : ent.kind === "scene" ? "ok" : "neutral"}>
                                    {ent.kind === "character" ? "角色" : ent.kind === "scene" ? "场景" : "道具"}
                                  </Badge>
                                  {ent.sheet_asset && (
                                    <Badge tone="ok">{ent.kind === "character" ? "五视图" : "四视图"}</Badge>
                                  )}
                                </div>
                                <div className="faint" style={{ fontSize: 11, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                  {ent.appearance || ent.summary || "待补充视觉设定"}
                                </div>
                                {ent.kind === "character" && ent.voice_id && (
                                  <div className="faint" style={{ fontSize: 10.5, marginTop: 2 }}>
                                    <Headphones size={10} style={{ display: "inline", marginRight: 3 }} />
                                    音色：{ent.voice_name || ent.voice_id} ({ent.voice_speed}x)
                                  </div>
                                )}
                              </div>
                            </div>
                            <div className="row" style={{ gap: 4, flexWrap: "wrap" }}>
                              <Button
                                size="sm"
                                variant="soft"
                                loading={busyPrimary}
                                onClick={() => void generateEntityAsset(ent, "primary")}
                              >
                                生主图
                              </Button>
                              {ent.kind !== "prop" && (
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  loading={busySheet}
                                  onClick={() => void generateEntityAsset(ent, "sheet")}
                                >
                                  {ent.kind === "character" ? "五视图" : "四视图"}
                                </Button>
                              )}
                              <span className="spacer" />
                              <IconButton label="编辑资产" onClick={() => setEntityModal({ open: true, entity: ent })}>
                                <Pencil size={12} />
                              </IconButton>
                              <IconButton label="删除资产" onClick={() => void removeEntity(ent)}>
                                <Trash2 size={12} />
                              </IconButton>
                            </div>
                          </div>
                        );
                      })}
                  </div>
                )}
              </div>
            )}
          </section>

          {!board || board.scenes.length === 0 ? (
            <div className="panel">
              <EmptyState
                icon={<BookOpen size={22} />}
                title="该项目还没有剧本或场次"
                description="可以先在上方「项目 RPS 资产库」创建角色 / 场景 / 道具并生成定妆图，也可以直接导入 Fountain 剧本或小说段落自动拆分场次。"
                action={
                  <div className="row" style={{ gap: 8, flexWrap: "wrap", justifyContent: "center" }}>
                    <Button
                      variant="primary"
                      icon={<Bot size={15} />}
                      onClick={() => setImportModal({ open: true, mode: "ai" })}
                    >
                      AI 智能拆剧本
                    </Button>
                    <Button
                      variant="soft"
                      icon={<FileUp size={15} />}
                      onClick={() => setImportModal({ open: true, mode: "fountain" })}
                    >
                      导入剧本 / 小说
                    </Button>
                    <Button variant="ghost" icon={<Plus size={15} />} onClick={() => setSceneModal({ open: true })}>
                      手动新建场次
                    </Button>
                  </div>
                }
              />
            </div>
          ) : (
          <div className="director-layout">
          <aside className="director-scenes panel">
            <div className="section-bar" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 12.5 }}>场次大纲（{board.scene_count}）</strong>
              <span className="faint" style={{ fontSize: 11 }}>
                {board.shot_count} 镜 · {fmtSeconds(board.total_duration_ms)}
              </span>
            </div>

            <div className="scene-list">
              {board.scenes.map((scene) => {
                const active = activeScene?.id === scene.id;
                return (
                  <div
                    key={scene.id}
                    className={`scene-card ${active ? "is-active" : ""}`}
                    onClick={() => setActiveSceneId(scene.id)}
                  >
                    <div className="scene-card-top">
                      <Badge tone={active ? "accent" : "neutral"}>场 {scene.scene_no}</Badge>
                      {scene.chapter && <span className="scene-chapter">{scene.chapter}</span>}
                      <span className="spacer" />
                      <span className="scene-actions" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="folder-mini-btn"
                          title="编辑场次"
                          onClick={() => setSceneModal({ open: true, scene })}
                        >
                          <Pencil size={11} />
                        </button>
                        <button
                          type="button"
                          className="folder-mini-btn"
                          title="删除场次"
                          onClick={() => void removeScene(scene)}
                        >
                          <Trash2 size={11} />
                        </button>
                      </span>
                    </div>
                    <strong className="scene-heading">{scene.heading}</strong>
                    <div className="scene-meta">
                      <span>{scene.shot_count} 个镜头</span>
                      <span>·</span>
                      <span>{fmtSeconds(scene.duration_ms)}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </aside>

          <section className="director-main">
            {activeScene && (
              <>
                <div className="panel director-scene-head">
                  <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                    <Badge tone="accent">第 {activeScene.scene_no} 场</Badge>
                    <strong style={{ fontSize: 15 }}>{activeScene.heading}</strong>
                    {activeScene.time_of_day && <Badge>{activeScene.time_of_day}</Badge>}
                    <span className="spacer" />
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Pencil size={13} />}
                      onClick={() => setSceneModal({ open: true, scene: activeScene })}
                    >
                      编辑剧本正文
                    </Button>
                    <Button size="sm" variant="primary" icon={<Plus size={13} />} onClick={() => void addShot()}>
                      添加镜头
                    </Button>
                  </div>
                  {activeScene.body && <p className="director-scene-body">{activeScene.body}</p>}
                </div>

                <div className="director-toolbar">
                  <div className="row" style={{ gap: 6 }}>
                    <ImageIcon size={13} className="faint" />
                    <select
                      className="select select-compact"
                      value={imageModelId}
                      onChange={(event) => setImageModelId(event.target.value)}
                      title="分镜关键帧生图模型"
                    >
                      {imageModels.length === 0 && <option value="">无可用图像模型</option>}
                      {imageModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          关键帧：{m.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="row" style={{ gap: 6 }}>
                    <Video size={13} className="faint" />
                    <select
                      className="select select-compact"
                      value={videoModelId}
                      onChange={(event) => setVideoModelId(event.target.value)}
                      title="镜头首帧生视频模型"
                    >
                      {videoModels.length === 0 && <option value="">无可用视频模型</option>}
                      {videoModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          视频：{m.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="row" style={{ gap: 6 }}>
                    <Headphones size={13} className="faint" />
                    <select
                      className="select select-compact"
                      value={audioModelId}
                      onChange={(event) => setAudioModelId(event.target.value)}
                      title="对白 TTS 配音模型"
                    >
                      {audioModels.length === 0 && <option value="">无可用配音模型</option>}
                      {audioModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          配音：{m.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <select
                    className="select select-compact"
                    value={aspectRatio}
                    onChange={(event) => setAspectRatio(event.target.value)}
                    title="镜头画幅比例"
                  >
                    <option value="16:9">16:9 宽银幕</option>
                    <option value="9:16">9:16 竖屏短剧</option>
                    <option value="3:2">3:2 电影感</option>
                    <option value="1:1">1:1 方形</option>
                  </select>
                  <select
                    className="select"
                    style={{ width: 138 }}
                    value={entityRefMode}
                    onChange={(e) => setEntityRefMode(e.target.value as "primary" | "sheet")}
                    title="生成分镜时优先注入的 RPS 资产参考图类型（无对应视图时自动回退）"
                  >
                    <option value="primary">资产参考：主图</option>
                    <option value="sheet">资产参考：多视图</option>
                  </select>
                  <label
                    className="row"
                    style={{ gap: 5, fontSize: 12, cursor: "pointer", whiteSpace: "nowrap" }}
                    title="生首帧或无首帧参考生视频时，自动把已绑定角色/道具的固定外观描述追加到提示词"
                  >
                    <input
                      type="checkbox"
                      checked={injectAppearance}
                      onChange={(e) => setInjectAppearance(e.target.checked)}
                    />
                    自动锚定外观词
                  </label>

                  <span className="spacer" />

                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Wand2 size={13} />}
                    loading={planningScene}
                    onClick={() => void runAiPlanScene("image_prompts")}
                  >
                    AI 绘图词
                  </Button>
                  <Button
                    size="sm"
                    variant="soft"
                    icon={<Sparkles size={13} />}
                    loading={planningScene}
                    onClick={() => void runAiPlanScene("video_prompts")}
                  >
                    AI 连贯视频词
                  </Button>
                  <Button
                    size="sm"
                    variant="soft"
                    icon={<Grid2x2 size={13} />}
                    loading={Boolean(activeScene && pendingJobs[`grid:${activeScene.id}`])}
                    onClick={() => void generateSceneGrid("2x2")}
                  >
                    2×2 宫格
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Grid2x2 size={13} />}
                    loading={Boolean(activeScene && pendingJobs[`grid:${activeScene.id}`])}
                    onClick={() => void generateSceneGrid("3x3")}
                  >
                    3×3 宫格
                  </Button>
                  <Button
                    size="sm"
                    variant="soft"
                    icon={<Layers size={13} />}
                    onClick={() => setBatchModal({ open: true, mode: "keyframes" })}
                  >
                    批量生首帧
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    icon={<Zap size={13} />}
                    onClick={() => setBatchModal({ open: true, mode: "videos" })}
                  >
                    批量首帧转视频
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Mic size={13} />}
                    loading={dubbingScene}
                    onClick={() => void dubActiveScene()}
                    title="使用顶部选中的 TTS 模型渠道批量为本场次配音"
                  >
                    整场配音
                  </Button>
                  <Button
                    size="sm"
                    variant="soft"
                    icon={<Volume2 size={13} />}
                    onClick={() => setBatchTtsOpen(true)}
                    title="使用设置中的 AI 配音引擎批量配音并同步分镜时长"
                  >
                    批量配音
                  </Button>
                </div>

                {activeScene.shots.length === 0 ? (
                  <div className="panel">
                    <EmptyState
                      icon={<Film size={20} />}
                      title="当前场次还没有镜头"
                      description="点击右上角「添加镜头」开始编排机位、景别、运镜与画面提示词。"
                      action={
                        <Button variant="primary" icon={<Plus size={14} />} onClick={() => void addShot()}>
                          添加第一个镜头
                        </Button>
                      }
                    />
                  </div>
                ) : (
                  <div className="shot-list">
                    {activeScene.shots.map((shot, idx) => {
                      const prevShot = prevShotMap.get(shot.id) ?? null;
                      const prevHasVideo = Boolean(
                        prevShot &&
                          (prevShot.hero_asset?.kind === "video" ||
                            prevShot.candidates.some((c) => c.kind === "video")),
                      );
                      return (
                        <ShotCard
                          key={shot.id}
                          shot={shot}
                          index={idx}
                          total={activeScene.shots.length}
                          grammar={grammar}
                          allEntities={board.entities ?? []}
                          characters={board.characters ?? []}
                          generating={Boolean(pendingJobs[shot.id])}
                          dubbing={Boolean(pendingJobs[`dub:${shot.id}`])}
                          relaying={relayingShotId === shot.id}
                          ttsBusy={ttsShotId === shot.id}
                          canRelayPrevTail={Boolean(prevShot)}
                          prevHasVideo={prevHasVideo}
                          onSave={(patchBody) => void updateShot(shot, patchBody)}
                          onMove={(delta) => void moveShot(shot, delta)}
                          onDelete={() => void removeShot(shot)}
                          onGenerateImage={() => void generateShot(shot, "image")}
                          onGenerateVideo={(useLastFrame) => void generateShot(shot, "video", useLastFrame)}
                          onDub={() => void dubShot(shot)}
                          onGenerateTts={() => void generateShotTts(shot)}
                          onRelayPrevTail={() => void relayPrevTail(shot)}
                          onOpenPicker={() => setPickerShot(shot)}
                          onSendStudio={() => sendShotToStudio(shot)}
                        />
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </section>
        </div>
          )}
        </>
      )}

      <EntityDetailModal
        projectId={resolvedProjectId}
        entity={entityDetailId ? (board?.entities ?? []).find((e) => e.id === entityDetailId) ?? null : null}
        busyPrimary={Boolean(entityDetailId && pendingJobs[`entity:${entityDetailId}:primary`])}
        busySheet={Boolean(entityDetailId && pendingJobs[`entity:${entityDetailId}:sheet`])}
        onClose={() => setEntityDetailId(null)}
        onEdit={(ent) => {
          setEntityDetailId(null);
          setEntityModal({ open: true, entity: ent });
        }}
        onGenerate={(ent, mode) => void generateEntityAsset(ent, mode)}
        onBound={async () => {
          await loadBoard(true);
        }}
      />

      <EntityFormModal
        open={entityModal.open}
        projectId={resolvedProjectId}
        entity={entityModal.entity}
        initialKind={entityModal.initialKind}
        voices={voices}
        onClose={() => setEntityModal({ open: false })}
        onSaved={async () => {
          setEntityModal({ open: false });
          await loadBoard(true);
        }}
      />

      <ImportScriptModal
        open={importModal.open}
        initialMode={importModal.mode}
        projectId={resolvedProjectId}
        onClose={() => setImportModal((cur) => ({ ...cur, open: false }))}
        onImported={async () => {
          setImportModal((cur) => ({ ...cur, open: false }));
          await loadBoard();
        }}
      />

      <CharactersModal
        open={charactersOpen}
        projectId={resolvedProjectId}
        characters={board?.characters ?? []}
        onClose={() => setCharactersOpen(false)}
        onChanged={async () => {
          await loadBoard(true);
        }}
      />

      <BatchGenerateModal
        open={batchModal.open}
        initialMode={batchModal.mode}
        projectId={resolvedProjectId}
        activeScene={activeScene}
        imageModels={imageModels}
        videoModels={videoModels}
        defaultImageModelId={imageModelId}
        defaultVideoModelId={videoModelId}
        defaultAspectRatio={aspectRatio}
        defaultEntityRefMode={entityRefMode}
        defaultInjectAppearance={injectAppearance}
        onClose={() => setBatchModal((cur) => ({ ...cur, open: false }))}
        onQueued={(items) => {
          setPendingJobs((current) => {
            const next = { ...current };
            for (const item of items) next[item.shot_id] = item.job_id;
            return next;
          });
          void refreshActiveJobs();
          setBatchModal((cur) => ({ ...cur, open: false }));
        }}
      />

      <BatchTtsModal
        open={batchTtsOpen}
        projectId={resolvedProjectId}
        activeScene={activeScene}
        onClose={() => setBatchTtsOpen(false)}
        onDone={async (nextBoard) => {
          setBoard(nextBoard);
          setBatchTtsOpen(false);
        }}
      />

      <SceneFormModal
        open={sceneModal.open}
        projectId={resolvedProjectId}
        scene={sceneModal.scene}
        onClose={() => setSceneModal({ open: false })}
        onSaved={async (savedSceneId) => {
          setSceneModal({ open: false });
          await loadBoard();
          if (savedSceneId) setActiveSceneId(savedSceneId);
        }}
      />

      <ShotCandidatesModal
        open={Boolean(pickerShot)}
        projectId={resolvedProjectId}
        shot={
          pickerShot
            ? board?.scenes.flatMap((s) => s.shots).find((s) => s.id === pickerShot.id) ?? pickerShot
            : null
        }
        onClose={() => setPickerShot(null)}
        onChanged={async () => {
          await loadBoard(true);
        }}
      />
    </>
  );
}

function ShotCard({
  shot,
  index,
  total,
  grammar,
  allEntities,
  characters,
  generating,
  dubbing,
  relaying,
  ttsBusy,
  canRelayPrevTail,
  prevHasVideo,
  onSave,
  onMove,
  onDelete,
  onGenerateImage,
  onGenerateVideo,
  onDub,
  onGenerateTts,
  onRelayPrevTail,
  onOpenPicker,
  onSendStudio,
}: {
  shot: StoryboardShot;
  index: number;
  total: number;
  grammar: StoryboardData["grammar"];
  allEntities: ProjectEntity[];
  characters: StoryCharacter[];
  generating: boolean;
  dubbing: boolean;
  relaying: boolean;
  ttsBusy: boolean;
  canRelayPrevTail: boolean;
  prevHasVideo: boolean;
  onSave: (patchBody: Parameters<typeof api.storyboard.patchShot>[2]) => void;
  onMove: (delta: -1 | 1) => void;
  onDelete: () => void;
  onGenerateImage: () => void;
  onGenerateVideo: (useLastFrame: boolean) => void;
  onDub: () => void;
  onGenerateTts: () => void;
  onRelayPrevTail: () => void;
  onOpenPicker: () => void;
  onSendStudio: () => void;
}) {
  const [title, setTitle] = useState(shot.title);
  const [prompt, setPrompt] = useState(shot.prompt);
  const [videoPrompt, setVideoPrompt] = useState(shot.video_prompt ?? "");
  const [speaker, setSpeaker] = useState(shot.speaker ?? "");
  const [dialogue, setDialogue] = useState(shot.dialogue);
  const [durationSec, setDurationSec] = useState((shot.duration_ms / 1000).toFixed(1));

  useEffect(() => {
    setTitle(shot.title);
    setPrompt(shot.prompt);
    setVideoPrompt(shot.video_prompt ?? "");
    setSpeaker(shot.speaker ?? "");
    setDialogue(shot.dialogue);
    setDurationSec((shot.duration_ms / 1000).toFixed(1));
  }, [
    shot.id,
    shot.title,
    shot.prompt,
    shot.video_prompt,
    shot.speaker,
    shot.dialogue,
    shot.duration_ms,
  ]);

  const commitText = () => {
    const parsed = Number(durationSec.trim());
    const sec = Number.isFinite(parsed) && parsed > 0 ? parsed : shot.duration_ms / 1000;
    const ms = Math.max(500, Math.min(120000, Math.round(sec * 1000)));
    setDurationSec((ms / 1000).toFixed(1));
    if (
      title !== shot.title ||
      prompt !== shot.prompt ||
      videoPrompt !== (shot.video_prompt ?? "") ||
      speaker !== (shot.speaker ?? "") ||
      dialogue !== shot.dialogue ||
      ms !== shot.duration_ms
    ) {
      onSave({ title, prompt, video_prompt: videoPrompt, speaker, dialogue, duration_ms: ms });
    }
  };

  const speakerListId = `speakers-${shot.id}`;

  return (
    <article className="shot-card panel">
      <div className="shot-preview" onClick={onOpenPicker} title="点击挑片或绑定候选版本">
        {shot.hero_asset ? (
          shot.hero_asset.kind === "video" ? (
            <video
              src={shot.hero_asset.url}
              poster={shot.hero_asset.thumb_url}
              controls
              muted
              playsInline
              onClick={(event) => event.stopPropagation()}
            />
          ) : (
            <img src={shot.hero_asset.thumb_url || shot.hero_asset.url} alt="" loading="lazy" />
          )
        ) : (
          <div className="shot-preview-empty">
            <Clapperboard size={22} />
            <span>暂无画面 · 点击挑片或右侧生成</span>
          </div>
        )}
        <div className="shot-preview-badges">
          <Badge tone="accent">#{shot.shot_no}</Badge>
          {shot.hero_asset?.kind === "video" && <Badge tone="ok">视频镜头</Badge>}
          {generating && (
            <Badge tone="warn">
              <Loader2 size={10} className="spin" /> 生成中
            </Badge>
          )}
        </div>
      </div>

      <div className="shot-body">
        <div className="shot-top-row">
          <input
            className="input shot-title-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={commitText}
            placeholder="镜头标题"
          />
          <select
            className="select select-compact"
            value={shot.shot_size}
            onChange={(e) => onSave({ shot_size: e.target.value })}
            title="景别"
          >
            {grammar.shot_sizes.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
          <select
            className="select select-compact"
            value={shot.camera_angle}
            onChange={(e) => onSave({ camera_angle: e.target.value })}
            title="机位角度"
          >
            {grammar.camera_angles.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
          <select
            className="select select-compact"
            value={shot.camera_move}
            onChange={(e) => onSave({ camera_move: e.target.value })}
            title="运镜方式"
          >
            {grammar.camera_moves.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
          <label className="shot-dur-box" title="镜头时长（秒）">
            <input
              className="input"
              value={durationSec}
              onChange={(e) => setDurationSec(e.target.value)}
              onBlur={commitText}
            />
            <span>s</span>
          </label>
          <IconButton label="上移" disabled={index === 0} onClick={() => onMove(-1)}>
            <ArrowUp size={13} />
          </IconButton>
          <IconButton label="下移" disabled={index === total - 1} onClick={() => onMove(1)}>
            <ArrowDown size={13} />
          </IconButton>
          <IconButton label="删除镜头" onClick={onDelete}>
            <Trash2 size={13} />
          </IconButton>
        </div>

        <textarea
          className="textarea shot-prompt-area"
          rows={2}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onBlur={commitText}
          placeholder="首帧画面词（静态构图、人物固定外貌特征、环境光影）…"
        />

        <textarea
          className="textarea shot-prompt-area"
          rows={2}
          value={videoPrompt}
          onChange={(e) => setVideoPrompt(e.target.value)}
          onBlur={commitText}
          placeholder="图生视频动态词（动作演进、表情微动、镜头运动轨迹，留空则沿用首帧画面词）…"
        />

        <div style={{ display: "grid", gridTemplateColumns: "130px 1fr", gap: 8 }}>
          <input
            className="input shot-dialogue-input"
            list={speakerListId}
            value={speaker}
            onChange={(e) => setSpeaker(e.target.value)}
            onBlur={commitText}
            placeholder="说话人 / 旁白"
          />
          <datalist id={speakerListId}>
            <option value="旁白" />
            {characters.map((ch) => (
              <option key={ch.id} value={ch.name} />
            ))}
            {allEntities
              .filter((e) => e.kind === "character" && !characters.some((c) => c.name === e.name))
              .map((ent) => (
                <option key={ent.id} value={ent.name} />
              ))}
          </datalist>
          <input
            className="input shot-dialogue-input"
            value={dialogue}
            onChange={(e) => setDialogue(e.target.value)}
            onBlur={commitText}
            placeholder="对白 / 旁白（支持 [角色名]：“台词” 自动匹配音色）"
          />
        </div>

        {allEntities.length > 0 && (
          <div className="row" style={{ gap: 5, flexWrap: "wrap", alignItems: "center" }}>
            <span className="faint" style={{ fontSize: 11 }}>
              绑定资产(@图N)：
            </span>
            {allEntities.map((ent) => {
              const active = (shot.entity_ids ?? []).includes(ent.id);
              return (
                <Chip
                  key={ent.id}
                  active={active}
                  onClick={() => {
                    const cur = shot.entity_ids ?? [];
                    const next = active ? cur.filter((id) => id !== ent.id) : [...cur, ent.id];
                    onSave({ entity_ids: next });
                  }}
                >
                  {ent.name}
                  {ent.primary_asset_id ? " ✓" : ""}
                </Chip>
              );
            })}
          </div>
        )}

        {shot.audio_asset && (
          <div className="row" style={{ gap: 8, alignItems: "center" }}>
            <Badge tone="ok">
              <Headphones size={10} /> 已配音
            </Badge>
            <audio
              controls
              src={shot.audio_asset.url}
              style={{ flex: 1, height: 30, maxWidth: 360 }}
            />
          </div>
        )}

        <div className="shot-actions">
          <Button
            size="sm"
            variant="primary"
            icon={<Sparkles size={13} />}
            loading={generating}
            onClick={onGenerateImage}
          >
            生成关键帧
          </Button>
          <Button
            size="sm"
            variant="soft"
            icon={<Video size={13} />}
            loading={generating}
            onClick={() => onGenerateVideo(Boolean(shot.last_frame_asset_id))}
          >
            {shot.last_frame_asset_id
              ? "首尾帧生视频"
              : shot.hero_asset?.kind === "image"
                ? "首帧生视频"
                : "生成视频"}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            icon={<Mic size={13} />}
            loading={dubbing}
            onClick={onDub}
            title="使用顶部选中的 TTS 模型渠道按 RPS 角色音色生成配音"
          >
            {shot.audio_asset_id ? "重配(模型)" : "模型配音"}
          </Button>
          <Button
            size="sm"
            variant={dialogue.trim() ? "soft" : "ghost"}
            icon={<Volume2 size={13} />}
            loading={ttsBusy}
            onClick={onGenerateTts}
            title="使用设置中的 AI 配音引擎（CosyVoice/OpenAI）生成配音并同步分镜时长"
          >
            {shot.audio_asset ? "重配(引擎)" : "引擎配音"}
          </Button>
          {canRelayPrevTail && (
            <Button
              size="sm"
              variant={prevHasVideo ? "soft" : "ghost"}
              icon={<Link2 size={13} />}
              loading={relaying}
              onClick={onRelayPrevTail}
              title={prevHasVideo ? "抽取上一镜视频末帧设为本镜首帧" : "上一镜出视频后可抽取尾帧接力"}
            >
              借上镜尾帧
            </Button>
          )}
          <Button size="sm" variant="ghost" icon={<Images size={13} />} onClick={onOpenPicker}>
            挑片 / 尾帧 ({shot.candidates.length})
          </Button>
          <Button size="sm" variant="ghost" icon={<Wand2 size={13} />} onClick={onSendStudio}>
            送入创作台
          </Button>
        </div>
      </div>
    </article>
  );
}

function ImportScriptModal({
  open,
  initialMode,
  projectId,
  onClose,
  onImported,
}: {
  open: boolean;
  initialMode: "ai" | "fountain" | "novel";
  projectId: string;
  onClose: () => void;
  onImported: () => Promise<void>;
}) {
  const { catalog, settings, toast } = useStore();
  const [mode, setMode] = useState<"ai" | "fountain" | "novel">(initialMode);
  const [text, setText] = useState("");
  const [autoShots, setAutoShots] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [style, setStyle] = useState("cinematic");
  const [targetDuration, setTargetDuration] = useState("3.5");
  const [maxScenes, setMaxScenes] = useState("6");
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) setMode(initialMode);
  }, [open, initialMode]);

  const llmReady = Boolean((settings.llm_base_url || "").trim() && (settings.llm_model || "").trim());

  const handleFile = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    setText(await file.text());
    if (file.name.toLowerCase().endsWith(".fountain")) setMode("fountain");
    if (fileRef.current) fileRef.current.value = "";
  };

  const submit = async () => {
    if (!text.trim()) return toast("请先粘贴或选择故事/剧本文本", "error");
    setBusy(true);
    try {
      if (mode === "ai") {
        const dur = Math.max(2, Math.min(12, Number(targetDuration) || 3.5));
        const scenesCap = Math.max(1, Math.min(20, Math.round(Number(maxScenes) || 6)));
        const res = await api.storyboard.aiBreakdown(projectId, {
          text,
          style,
          target_shot_duration_s: dur,
          replace_existing: replaceExisting,
          max_scenes: scenesCap,
        });
        toast(
          `AI 拆镜完成（${res.model}）：提取 ${res.imported_characters} 个角色、${res.imported_scenes} 个场次、${res.imported_shots} 个镜头`,
          "success",
        );
      } else {
        const res = await api.storyboard.importScript(projectId, {
          mode,
          text,
          auto_shots: autoShots,
          replace_existing: replaceExisting,
        });
        toast(`已导入 ${res.imported_scenes} 个场次、${res.imported_shots} 个初始镜头`, "success");
      }
      setText("");
      await onImported();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "处理失败", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title={mode === "ai" ? "AI 智能拆剧本与分镜" : "导入剧本或小说"}
      subtitle={
        mode === "ai"
          ? "调用设置的 LLM 自动提取角色外貌档案、分场剧本，以及每个镜头的首帧图词、动态运镜词与对白"
          : "支持标准 Fountain 剧本（INT./EXT./内景/外景）或按段落拆分小说大纲"
      }
      onClose={onClose}
      width={720}
      footer={
        <>
          <Button variant="ghost" onClick={() => fileRef.current?.click()} style={{ marginRight: "auto" }}>
            <FileUp size={14} /> 从本地文件读取
          </Button>
          <input ref={fileRef} type="file" accept=".fountain,.txt,.md" hidden onChange={(e) => void handleFile(e.target.files)} />
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void submit()}>
            {mode === "ai" ? "开始 AI 拆镜" : "解析并导入"}
          </Button>
        </>
      }
    >
      <div className="row" style={{ gap: 14, marginBottom: 10, flexWrap: "wrap" }}>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "ai"} onChange={() => setMode("ai")} />
          AI 智能拆剧本（LLM）
        </label>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "fountain"} onChange={() => setMode("fountain")} />
          Fountain 剧本格式
        </label>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "novel"} onChange={() => setMode("novel")} />
          小说 / 大纲按段快拆
        </label>
        {mode === "ai" && (
          <>
            <span className="spacer" />
            <Badge tone={llmReady ? "ok" : "warn"}>
              {llmReady ? `模型：${settings.llm_model}` : "尚未配置 LLM（请先到设置页填写）"}
            </Badge>
          </>
        )}
      </div>

      {mode === "ai" && (
        <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1fr 1fr", gap: 10, marginBottom: 10 }}>
          <Field label="画面视觉风格">
            <select className="select" value={style} onChange={(e) => setStyle(e.target.value)}>
              {(catalog?.styles ?? [{ id: "none", name: "默认电影感", zh: "", en: "" }]).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="目标单镜时长（秒）">
            <select className="select" value={targetDuration} onChange={(e) => setTargetDuration(e.target.value)}>
              <option value="2.5">2.5s（快节奏 / 8G 安全档）</option>
              <option value="3.5">3.5s（标准短片）</option>
              <option value="4.0">4.0s（叙事镜头）</option>
              <option value="5.0">5.0s（舒缓长镜）</option>
            </select>
          </Field>
          <Field label="最大场次数">
            <input
              className="input"
              type="number"
              min={1}
              max={20}
              value={maxScenes}
              onChange={(e) => setMaxScenes(e.target.value)}
            />
          </Field>
        </div>
      )}

      <textarea
        className="textarea"
        rows={10}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={
          mode === "ai"
            ? "直接粘贴 200~3000 字的小说段落、短剧脚本或创意梗概，AI 将自动提取固定角色外貌、分场脚本与逐镜首帧图词/动态运镜词/对白…"
            : mode === "fountain"
              ? "# 第一章 雨夜\n\nINT. 霓虹侦探事务所 - 夜\n雨滴敲打百叶窗，林舟点燃台灯，审视桌上的旧照片。\n\nEXT. 潮湿小巷 - 夜\n霓虹灯倒映在积水中，黑衣人快步走入雾中。"
              : "第一章 初遇\n\n雨夜的街头霓虹闪烁，女孩撑着透明雨伞在站台等人。\n\n列车缓缓驶入，车窗反射出她的侧脸。"
        }
      />
      <div className="row" style={{ gap: 16, marginTop: 10, fontSize: 12, flexWrap: "wrap" }}>
        {mode !== "ai" && (
          <label className="row" style={{ gap: 6, cursor: "pointer" }}>
            <input type="checkbox" checked={autoShots} onChange={(e) => setAutoShots(e.target.checked)} />
            按场次段落自动拆出初始镜头草稿
          </label>
        )}
        <label className="row" style={{ gap: 6, cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={replaceExisting}
            onChange={(e) => setReplaceExisting(e.target.checked)}
          />
          清空本项目已有场次后再导入
        </label>
      </div>
    </Modal>
  );
}

function BatchGenerateModal({
  open,
  initialMode,
  projectId,
  activeScene,
  imageModels,
  videoModels,
  defaultImageModelId,
  defaultVideoModelId,
  defaultAspectRatio,
  defaultEntityRefMode,
  defaultInjectAppearance,
  onClose,
  onQueued,
}: {
  open: boolean;
  initialMode: "keyframes" | "videos";
  projectId: string;
  activeScene: StoryScene | null;
  imageModels: Model[];
  videoModels: Model[];
  defaultImageModelId: string;
  defaultVideoModelId: string;
  defaultAspectRatio: string;
  defaultEntityRefMode: "primary" | "sheet";
  defaultInjectAppearance: boolean;
  onClose: () => void;
  onQueued: (items: { shot_id: string; job_id: string }[]) => void;
}) {
  const { toast } = useStore();
  const [mode, setMode] = useState<"keyframes" | "videos">(initialMode);
  const [scope, setScope] = useState<"all" | "scene">("all");
  const [modelId, setModelId] = useState("");
  const [aspectRatio, setAspectRatio] = useState(defaultAspectRatio);
  const [resolution, setResolution] = useState("1K");
  const [duration, setDuration] = useState("");
  const [skipExisting, setSkipExisting] = useState(true);
  const [entityRefMode, setEntityRefMode] = useState<"primary" | "sheet">(defaultEntityRefMode);
  const [injectAppearance, setInjectAppearance] = useState(defaultInjectAppearance);
  const [busy, setBusy] = useState(false);

  const list = mode === "keyframes" ? imageModels : videoModels;
  const selectedModel = list.find((m) => m.id === modelId) ?? list[0] ?? null;

  useEffect(() => {
    if (!open) return;
    setMode(initialMode);
    setAspectRatio(defaultAspectRatio);
    setEntityRefMode(defaultEntityRefMode);
    setInjectAppearance(defaultInjectAppearance);
    setScope("all");
    setSkipExisting(true);
    setDuration("");
    const nextId =
      initialMode === "keyframes"
        ? defaultImageModelId || imageModels[0]?.id || ""
        : defaultVideoModelId || videoModels[0]?.id || "";
    setModelId(nextId);
  }, [
    open,
    initialMode,
    defaultAspectRatio,
    defaultEntityRefMode,
    defaultInjectAppearance,
    defaultImageModelId,
    defaultVideoModelId,
    imageModels,
    videoModels,
  ]);

  useEffect(() => {
    if (!open) return;
    const candidates = mode === "keyframes" ? imageModels : videoModels;
    if (!candidates.some((m) => m.id === modelId)) {
      setModelId(candidates[0]?.id ?? "");
    }
    if (mode === "keyframes") {
      setResolution("1K");
    } else {
      const m = candidates.find((item) => item.id === modelId) ?? candidates[0];
      const allowed = m?.params?.resolution ?? [];
      setResolution(allowed[0] ?? "480p");
    }
  }, [mode, open, modelId, imageModels, videoModels]);

  const submit = async () => {
    if (!modelId) {
      return toast(mode === "keyframes" ? "请先选择可用图像模型" : "请先选择可用视频模型", "error");
    }
    setBusy(true);
    try {
      const res = await api.storyboard.batchGenerate(projectId, {
        mode,
        model_id: modelId,
        scene_id: scope === "scene" && activeScene ? activeScene.id : null,
        aspect_ratio: aspectRatio,
        resolution,
        duration: mode === "videos" && duration ? Number(duration) : null,
        skip_existing: skipExisting,
        entity_ref_mode: entityRefMode,
        inject_entity_appearance: injectAppearance,
      });
      if (res.queued === 0) {
        const firstReason = res.skipped_items[0]?.reason;
        toast(
          `没有需要排队的镜头（跳过 ${res.skipped} 个${firstReason ? `：${firstReason}` : ""}）`,
          "info",
        );
      } else {
        toast(
          `已按分镜顺序提交 ${res.queued} 个${mode === "keyframes" ? "首帧生图" : "首帧转视频"}任务（跳过 ${res.skipped} 个），本地 ComfyUI 将自动串行执行`,
          "success",
        );
      }
      onQueued(res.items);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "批量提交失败", "error");
    } finally {
      setBusy(false);
    }
  };

  const videoResOptions = selectedModel?.params?.resolution ?? ["480p", "720p"];
  const videoDurOptions = selectedModel?.params?.duration ?? ["2", "3", "4", "5"];

  return (
    <Modal
      open={open}
      title={mode === "keyframes" ? "批量生成首帧图" : "批量首帧转视频"}
      subtitle="按场次与分镜顺序排入本地任务队列；ComfyUI 渠道自动开启串行并发锁，避免 8GB 显存 OOM"
      onClose={onClose}
      width={560}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void submit()}>
            加入队列执行
          </Button>
        </>
      }
    >
      <div className="row" style={{ gap: 14, marginBottom: 12 }}>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "keyframes"} onChange={() => setMode("keyframes")} />
          阶段 1：批量生首帧图
        </label>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "videos"} onChange={() => setMode("videos")} />
          阶段 2：批量首帧转视频
        </label>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <Field label="执行范围">
          <select className="select" value={scope} onChange={(e) => setScope(e.target.value as "all" | "scene")}>
            <option value="all">全部场次</option>
            {activeScene && <option value="scene">仅当前场次（第 {activeScene.scene_no} 场）</option>}
          </select>
        </Field>
        <Field label={mode === "keyframes" ? "图像模型" : "视频模型"}>
          <select className="select" value={modelId} onChange={(e) => setModelId(e.target.value)}>
            {list.length === 0 && <option value="">无可用模型</option>}
            {list.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="画幅比例">
          <select className="select" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)}>
            <option value="16:9">16:9 宽银幕</option>
            <option value="9:16">9:16 竖屏</option>
            <option value="3:2">3:2 电影感</option>
            <option value="1:1">1:1 方形</option>
          </select>
        </Field>
        {mode === "keyframes" ? (
          <Field label="清晰度">
            <select className="select" value={resolution} onChange={(e) => setResolution(e.target.value)}>
              <option value="1K">1K（本地推荐）</option>
              <option value="2K">2K</option>
              <option value="4K">4K</option>
            </select>
          </Field>
        ) : (
          <Field label="视频分辨率">
            <select className="select" value={resolution} onChange={(e) => setResolution(e.target.value)}>
              {videoResOptions.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </Field>
        )}
      </div>

      {mode === "videos" && (
        <Field label="视频时长" hint="默认按各镜头的设定时长自动匹配最接近档位">
          <select className="select" value={duration} onChange={(e) => setDuration(e.target.value)}>
            <option value="">按每镜设定时长自动匹配</option>
            {videoDurOptions.map((opt) => (
              <option key={opt} value={opt}>
                统一 {opt} 秒
              </option>
            ))}
          </select>
        </Field>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10, marginTop: 10 }}>
        <Field label="RPS 资产参考图" hint="侧脸/背面镜头可切换为多视图设定卡">
          <select
            className="select"
            value={entityRefMode}
            onChange={(e) => setEntityRefMode(e.target.value as "primary" | "sheet")}
          >
            <option value="primary">优先主图（白底正面）</option>
            <option value="sheet">优先多视图（五视图 / 四视图）</option>
          </select>
        </Field>
        <div className="row" style={{ alignItems: "flex-end", paddingBottom: 8 }}>
          <label className="row" style={{ gap: 8, fontSize: 12.5, cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={injectAppearance}
              onChange={(e) => setInjectAppearance(e.target.checked)}
            />
            自动追加角色/道具外观锚点词
          </label>
        </div>
      </div>

      <label className="row" style={{ gap: 8, marginTop: 10, fontSize: 12.5, cursor: "pointer" }}>
        <input
          type="checkbox"
          checked={skipExisting}
          onChange={(e) => setSkipExisting(e.target.checked)}
        />
        {mode === "keyframes"
          ? "跳过已有主画面的镜头（避免重复生成）"
          : "跳过已有视频成片的镜头（仅对已有首帧图但未出视频的镜头生成）"}
      </label>
    </Modal>
  );
}

function CharactersModal({
  open,
  projectId,
  characters,
  onClose,
  onChanged,
}: {
  open: boolean;
  projectId: string;
  characters: StoryCharacter[];
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [name, setName] = useState("");
  const [appearance, setAppearance] = useState("");
  const [voicePreset, setVoicePreset] = useState("");
  const [saving, setSaving] = useState(false);
  const [pool, setPool] = useState<Asset[]>([]);
  const [audioPool, setAudioPool] = useState<Asset[]>([]);

  useEffect(() => {
    if (!open || !projectId) return;
    api.assets
      .list({ project_id: projectId, kind: "image", limit: 40 })
      .then((res) => setPool(res.items))
      .catch(() => setPool([]));
    api.assets
      .list({ project_id: projectId, kind: "audio", limit: 40 })
      .then((res) => setAudioPool(res.items))
      .catch(() => setAudioPool([]));
  }, [open, projectId]);

  const addCharacter = async () => {
    if (!name.trim()) return toast("请填写角色名称", "error");
    setSaving(true);
    try {
      await api.storyboard.createCharacter(projectId, {
        name: name.trim(),
        appearance: appearance.trim(),
        voice_preset: voicePreset.trim(),
      });
      setName("");
      setAppearance("");
      setVoicePreset("");
      await onChanged();
      toast("角色已添加到档案", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "添加失败", "error");
    } finally {
      setSaving(false);
    }
  };

  const updateChar = async (char: StoryCharacter, body: Parameters<typeof api.storyboard.patchCharacter>[2]) => {
    try {
      await api.storyboard.patchCharacter(projectId, char.id, body);
      await onChanged();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "更新角色失败", "error");
    }
  };

  const removeChar = async (char: StoryCharacter) => {
    if (!window.confirm(`删除角色「${char.name}」？`)) return;
    try {
      await api.storyboard.deleteCharacter(projectId, char.id);
      await onChanged();
      toast("角色已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  return (
    <Modal
      open={open}
      title="角色档案表"
      subtitle="统一管理跨镜头人物固定外貌设定、音色标签与角色参考图（供 AI 拆镜、首帧一致性与后续 TTS 配音复用）"
      onClose={onClose}
      width={760}
      footer={
        <Button variant="primary" onClick={onClose}>
          完成
        </Button>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
        {characters.length === 0 ? (
          <p className="panel-hint">
            当前项目还没有角色档案。运行「AI 智能拆剧本」会自动提取主要角色，也可以在下方手动添加。
          </p>
        ) : (
          characters.map((ch) => (
            <CharacterRow
              key={ch.id}
              char={ch}
              pool={pool}
              audioPool={audioPool}
              onSave={(body) => void updateChar(ch, body)}
              onDelete={() => void removeChar(ch)}
            />
          ))
        )}

        <div style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
          <strong style={{ fontSize: 12.5, display: "block", marginBottom: 8 }}>新增角色</strong>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginBottom: 8 }}>
            <input
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="角色名（如：林舟）"
            />
            <input
              className="input"
              value={voicePreset}
              onChange={(e) => setVoicePreset(e.target.value)}
              placeholder="音色标签（可选，供 TTS 配音）"
            />
          </div>
          <div className="row" style={{ gap: 8 }}>
            <input
              className="input grow"
              value={appearance}
              onChange={(e) => setAppearance(e.target.value)}
              placeholder="固定外貌特征（年龄、发型发色、五官、固定服装与配饰）"
            />
            <Button variant="primary" size="sm" icon={<Plus size={13} />} loading={saving} onClick={() => void addCharacter()}>
              添加
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}

function CharacterRow({
  char,
  pool,
  audioPool,
  onSave,
  onDelete,
}: {
  char: StoryCharacter;
  pool: Asset[];
  audioPool: Asset[];
  onSave: (body: Parameters<typeof api.storyboard.patchCharacter>[2]) => void;
  onDelete: () => void;
}) {
  const [name, setName] = useState(char.name);
  const [appearance, setAppearance] = useState(char.appearance);
  const [voicePreset, setVoicePreset] = useState(char.voice_preset);

  useEffect(() => {
    setName(char.name);
    setAppearance(char.appearance);
    setVoicePreset(char.voice_preset);
  }, [char.id, char.name, char.appearance, char.voice_preset]);

  const commit = () => {
    if (name !== char.name || appearance !== char.appearance || voicePreset !== char.voice_preset) {
      if (!name.trim()) return;
      onSave({ name: name.trim(), appearance, voice_preset: voicePreset });
    }
  };

  return (
    <div
      className="panel"
      style={{ padding: 10, display: "grid", gridTemplateColumns: "56px 1fr", gap: 10, alignItems: "start" }}
    >
      <div
        style={{
          width: 56,
          height: 56,
          borderRadius: 8,
          overflow: "hidden",
          background: "var(--surface-2)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {char.ref_asset ? (
          <img
            src={char.ref_asset.thumb_url || char.ref_asset.url}
            alt={char.name}
            style={{ width: "100%", height: "100%", objectFit: "cover" }}
          />
        ) : (
          <Users size={18} className="faint" />
        )}
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        <div className="row" style={{ gap: 8 }}>
          <input
            className="input"
            style={{ maxWidth: 160 }}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={commit}
          />
          <input
            className="input"
            style={{ maxWidth: 180 }}
            value={voicePreset}
            onChange={(e) => setVoicePreset(e.target.value)}
            onBlur={commit}
            placeholder="音色名 / 预设（可选）"
          />
          <select
            className="select select-compact grow"
            value={char.ref_asset_id ?? ""}
            onChange={(e) => onSave({ ref_asset_id: e.target.value || null })}
            title="绑定角色参考图"
          >
            <option value="">不绑定参考图</option>
            {pool.map((asset) => (
              <option key={asset.id} value={asset.id}>
                参考图：{asset.prompt ? asset.prompt.slice(0, 18) : asset.id.slice(0, 8)}
              </option>
            ))}
          </select>
          <select
            className="select select-compact grow"
            value={char.voice_ref_asset_id ?? ""}
            onChange={(e) => onSave({ voice_ref_asset_id: e.target.value || null })}
            title="绑定 CosyVoice 零样本参考音频"
          >
            <option value="">不绑定参考音频</option>
            {audioPool.map((asset) => (
              <option key={asset.id} value={asset.id}>
                音色音频：{asset.prompt ? asset.prompt.slice(0, 16) : asset.id.slice(0, 8)}
              </option>
            ))}
          </select>
          <IconButton label="删除角色" onClick={onDelete}>
            <Trash2 size={13} />
          </IconButton>
        </div>
        <textarea
          className="textarea"
          rows={2}
          value={appearance}
          onChange={(e) => setAppearance(e.target.value)}
          onBlur={commit}
          placeholder="固定外貌特征词…"
        />
      </div>
    </div>
  );
}

function BatchTtsModal({
  open,
  projectId,
  activeScene,
  onClose,
  onDone,
}: {
  open: boolean;
  projectId: string;
  activeScene: StoryScene | null;
  onClose: () => void;
  onDone: (board: StoryboardData) => Promise<void>;
}) {
  const { settings, toast } = useStore();
  const [scope, setScope] = useState<"all" | "scene">("all");
  const [speed, setSpeed] = useState("1.0");
  const [skipExisting, setSkipExisting] = useState(true);
  const [syncDuration, setSyncDuration] = useState(true);
  const [busy, setBusy] = useState(false);

  const ttsReady = Boolean((settings.tts_base_url || "").trim());

  const submit = async () => {
    setBusy(true);
    try {
      const res = await api.storyboard.batchTts(projectId, {
        scene_id: scope === "scene" && activeScene ? activeScene.id : null,
        speed: Number(speed) || 1.0,
        skip_existing: skipExisting,
        sync_duration: syncDuration,
      });
      if (res.failed > 0) {
        toast(
          `批量配音结束：成功 ${res.generated} 条，跳过 ${res.skipped} 条，失败 ${res.failed} 条（${res.errors[0]?.error || ""}）`,
          "error",
        );
      } else {
        toast(
          `批量配音完成：生成 ${res.generated} 条配音（跳过 ${res.skipped} 条）${syncDuration ? "，已按真实音频回写分镜时长" : ""}`,
          res.generated > 0 ? "success" : "info",
        );
      }
      await onDone(res.storyboard);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "批量配音失败", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title="批量生成分镜配音（TTS）"
      subtitle="按分镜顺序串行调用配置的 TTS 引擎（CosyVoice / OpenAI 兼容），自动匹配角色音色与参考音频"
      onClose={onClose}
      width={520}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" icon={<Volume2 size={14} />} loading={busy} onClick={() => void submit()}>
            开始批量配音
          </Button>
        </>
      }
    >
      <div className="row" style={{ marginBottom: 10 }}>
        <Badge tone={ttsReady ? "ok" : "warn"}>
          {ttsReady
            ? `已配置：${settings.tts_provider === "cosyvoice" ? "CosyVoice 原生" : settings.tts_model || "OpenAI TTS"}`
            : "尚未配置 TTS（请先到设置页填写）"}
        </Badge>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <Field label="配音范围">
          <select className="select" value={scope} onChange={(e) => setScope(e.target.value as "all" | "scene")}>
            <option value="all">全部场次有对白的镜头</option>
            {activeScene && <option value="scene">仅当前场次（第 {activeScene.scene_no} 场）</option>}
          </select>
        </Field>
        <Field label="语速（OpenAI 兼容模式生效）">
          <select className="select" value={speed} onChange={(e) => setSpeed(e.target.value)}>
            <option value="0.85">0.85x 舒缓</option>
            <option value="1.0">1.0x 标准</option>
            <option value="1.15">1.15x 紧凑</option>
            <option value="1.25">1.25x 快节奏</option>
          </select>
        </Field>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 10, fontSize: 12.5 }}>
        <label className="row" style={{ gap: 8, cursor: "pointer" }}>
          <input type="checkbox" checked={syncDuration} onChange={(e) => setSyncDuration(e.target.checked)} />
          以声定画：按生成音频的真实时长 + 0.3s 自动更新镜头时长
        </label>
        <label className="row" style={{ gap: 8, cursor: "pointer" }}>
          <input type="checkbox" checked={skipExisting} onChange={(e) => setSkipExisting(e.target.checked)} />
          跳过已有配音的镜头
        </label>
      </div>
    </Modal>
  );
}

function SceneFormModal({
  open,
  projectId,
  scene,
  onClose,
  onSaved,
}: {
  open: boolean;
  projectId: string;
  scene?: StoryScene;
  onClose: () => void;
  onSaved: (sceneId?: string) => Promise<void>;
}) {
  const { toast } = useStore();
  const [chapter, setChapter] = useState("");
  const [heading, setHeading] = useState("");
  const [location, setLocation] = useState("");
  const [timeOfDay, setTimeOfDay] = useState("");
  const [body, setBody] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setChapter(scene?.chapter ?? "");
    setHeading(scene?.heading ?? "");
    setLocation(scene?.location ?? "");
    setTimeOfDay(scene?.time_of_day ?? "");
    setBody(scene?.body ?? "");
  }, [open, scene]);

  const save = async () => {
    if (!heading.trim()) return toast("请填写场次标题", "error");
    setSaving(true);
    try {
      if (scene) {
        await api.storyboard.patchScene(projectId, scene.id, {
          chapter,
          heading,
          location,
          time_of_day: timeOfDay,
          body,
        });
        toast("场次已更新", "success");
        await onSaved(scene.id);
      } else {
        const created = await api.storyboard.createScene(projectId, {
          chapter,
          heading,
          location,
          time_of_day: timeOfDay,
          body,
        });
        toast("场次已创建", "success");
        await onSaved(created.id);
      }
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存场次失败", "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={scene ? `编辑第 ${scene.scene_no} 场` : "新建场次"}
      onClose={onClose}
      width={600}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            保存
          </Button>
        </>
      }
    >
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1.6fr", gap: 10 }}>
        <Field label="章节（可选）">
          <input className="input" value={chapter} onChange={(e) => setChapter(e.target.value)} placeholder="第一章" />
        </Field>
        <Field label="场次标题">
          <input
            className="input"
            value={heading}
            onChange={(e) => setHeading(e.target.value)}
            placeholder="INT. 霓虹事务所 - 夜"
          />
        </Field>
        <Field label="地点">
          <input className="input" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="霓虹事务所" />
        </Field>
        <Field label="时段">
          <input className="input" value={timeOfDay} onChange={(e) => setTimeOfDay(e.target.value)} placeholder="夜 / 黄昏 / 日" />
        </Field>
      </div>
      <Field label="场次剧本正文（动作与对白）">
        <textarea className="textarea" rows={6} value={body} onChange={(e) => setBody(e.target.value)} />
      </Field>
    </Modal>
  );
}

function ShotCandidatesModal({
  open,
  projectId,
  shot,
  onClose,
  onChanged,
}: {
  open: boolean;
  projectId: string;
  shot: StoryboardShot | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [pool, setPool] = useState<Asset[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open || !projectId) return;
    setLoading(true);
    api.assets
      .list({ project_id: projectId, limit: 60 })
      .then((res) => setPool(res.items.filter((i) => i.kind !== "audio")))
      .catch(() => setPool([]))
      .finally(() => setLoading(false));
  }, [open, projectId]);

  if (!open || !shot) return null;

  const setHero = async (assetId: string) => {
    try {
      await api.storyboard.bindAsset(projectId, shot.id, { asset_id: assetId, set_hero: true });
      await onChanged();
      toast("已切换为主画面", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const setLastFrame = async (assetId: string) => {
    try {
      await api.storyboard.bindAsset(projectId, shot.id, { asset_id: assetId, role: "last_frame" });
      await onChanged();
      toast("已设为镜头尾帧（用于首尾帧视频生成）", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const unbind = async (assetId: string) => {
    try {
      await api.storyboard.unbindAsset(projectId, shot.id, assetId);
      await onChanged();
      toast("已移除候选");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  return (
    <Modal
      open={open}
      title={`镜头 #${shot.shot_no} · 挑片与候选版本`}
      subtitle="点选任意候选设为当前镜头主画面，或从本项目作品库直接绑定已有图像/视频"
      onClose={onClose}
      width={760}
      footer={
        <Button variant="primary" onClick={onClose}>
          完成
        </Button>
      }
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div>
          <strong style={{ fontSize: 12.5 }}>已绑定候选（{shot.candidates.length}）</strong>
          {shot.candidates.length === 0 ? (
            <p className="panel-hint" style={{ marginTop: 6 }}>
              还没有绑定候选画面，可从下方项目作品库点击任意作品绑定，或直接点击「生成关键帧」。
            </p>
          ) : (
            <div className="candidate-grid" style={{ marginTop: 8 }}>
              {shot.candidates.map((cand) => {
                const isHero = shot.hero_asset_id === cand.id;
                const isLast = shot.last_frame_asset_id === cand.id;
                return (
                  <div key={cand.id} className={`candidate-tile ${isHero ? "is-hero" : ""}`}>
                    {cand.kind === "audio" ? (
                      <div className="audio-tile-cover" style={{ aspectRatio: "16/9" }}>
                        <Headphones size={22} />
                      </div>
                    ) : (
                      <img src={cand.thumb_url} alt="" />
                    )}
                    <div className="candidate-foot">
                      <Badge tone={isHero ? "accent" : isLast ? "ok" : "neutral"}>
                        {isHero ? "主画面" : isLast ? "尾帧" : cand.kind === "video" ? "视频" : cand.kind === "audio" ? "配音" : "图像"}
                      </Badge>
                      <span className="spacer" />
                      {!isHero && cand.kind !== "audio" && (
                        <Button size="sm" variant="ghost" onClick={() => void setHero(cand.id)}>
                          主图
                        </Button>
                      )}
                      {!isLast && cand.kind === "image" && (
                        <Button size="sm" variant="ghost" onClick={() => void setLastFrame(cand.id)}>
                          尾帧
                        </Button>
                      )}
                      <button
                        type="button"
                        className="folder-mini-btn"
                        title="解绑"
                        onClick={() => void unbind(cand.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
          <strong style={{ fontSize: 12.5 }}>从本项目作品库绑定（{pool.length}）</strong>
          {loading ? (
            <div className="loading-row">
              <Loader2 size={14} className="spin" /> 加载项目作品…
            </div>
          ) : pool.length === 0 ? (
            <p className="panel-hint" style={{ marginTop: 6 }}>
              本项目暂无已归类作品。
            </p>
          ) : (
            <div className="candidate-grid" style={{ marginTop: 8 }}>
              {pool.map((asset) => {
                const bound = shot.candidates.some((c) => c.id === asset.id);
                return (
                  <button
                    type="button"
                    key={asset.id}
                    className={`candidate-tile ${bound ? "is-hero" : ""}`}
                    onClick={() => void setHero(asset.id)}
                  >
                    <img src={asset.thumb_url} alt="" loading="lazy" />
                    <div className="candidate-foot">
                      <span style={{ fontSize: 11, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {asset.kind === "video" ? "视频" : "图像"}
                      </span>
                      <span className="spacer" />
                      {bound ? <Check size={12} /> : <Plus size={12} />}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

function EntityDetailModal({
  projectId,
  entity,
  busyPrimary,
  busySheet,
  onClose,
  onEdit,
  onGenerate,
  onBound,
}: {
  projectId: string;
  entity: ProjectEntity | null;
  busyPrimary: boolean;
  busySheet: boolean;
  onClose: () => void;
  onEdit: (entity: ProjectEntity) => void;
  onGenerate: (entity: ProjectEntity, mode: "primary" | "sheet") => void;
  onBound: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [pickSlot, setPickSlot] = useState<"primary" | "sheet" | null>(null);
  const [scope, setScope] = useState<"project" | "all">("project");
  const [pool, setPool] = useState<Asset[]>([]);
  const [loadingPool, setLoadingPool] = useState(false);
  const [bindingId, setBindingId] = useState<string | null>(null);

  useEffect(() => {
    setPickSlot(null);
    setScope("project");
  }, [entity?.id]);

  useEffect(() => {
    if (!pickSlot || !entity) return;
    setLoadingPool(true);
    const params = scope === "project" ? { project_id: projectId, limit: 80 } : { limit: 80 };
    api.assets
      .list(params)
      .then((res) => setPool(res.items.filter((i) => i.kind === "image")))
      .catch(() => setPool([]))
      .finally(() => setLoadingPool(false));
  }, [pickSlot, scope, projectId, entity]);

  if (!entity) return null;
  const kindLabel = entity.kind === "character" ? "角色" : entity.kind === "scene" ? "场景" : "道具";
  const sheetLabel = entity.kind === "character" ? "五视图设定卡" : "四视图设计稿";

  const bindAsset = async (slot: "primary" | "sheet", assetId: string | null) => {
    setBindingId(assetId ?? "clear");
    try {
      await api.entities.patch(
        projectId,
        entity.id,
        slot === "primary" ? { primary_asset_id: assetId } : { sheet_asset_id: assetId },
      );
      await onBound();
      const slotName = slot === "primary" ? "主图" : sheetLabel;
      toast(assetId ? `已将该图片设为「${entity.name}」的${slotName}` : `已解除${slotName}绑定`, "success");
      setPickSlot(null);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "绑定失败", "error");
    } finally {
      setBindingId(null);
    }
  };

  return (
    <Modal
      open={Boolean(entity)}
      title={`${kindLabel}详情 · ${entity.name}`}
      subtitle={entity.summary || `查看${kindLabel}定妆图、多视图设定与完整视觉描述`}
      onClose={onClose}
      width={860}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            关闭
          </Button>
          <Button variant="soft" icon={<Pencil size={13} />} onClick={() => onEdit(entity)}>
            编辑设定
          </Button>
          <Button
            variant="soft"
            loading={busyPrimary}
            onClick={() => onGenerate(entity, "primary")}
          >
            {entity.primary_asset ? "重新生成主图" : "生成主图"}
          </Button>
          {entity.kind !== "prop" && (
            <Button
              variant="primary"
              loading={busySheet}
              onClick={() => onGenerate(entity, "sheet")}
            >
              {entity.sheet_asset ? `重新生成${entity.kind === "character" ? "五视图" : "四视图"}` : `生成${entity.kind === "character" ? "五视图" : "四视图"}`}
            </Button>
          )}
        </>
      }
    >
      <div
        style={{
          display: "grid",
          gridTemplateColumns: entity.kind === "prop" ? "1fr" : "repeat(auto-fit, minmax(300px, 1fr))",
          gap: 14,
          marginBottom: 14,
        }}
      >
        <div
          style={{
            border: `1px solid ${pickSlot === "primary" ? "var(--accent)" : "var(--line)"}`,
            borderRadius: 10,
            padding: 10,
            background: "var(--surface-2, var(--surface))",
          }}
        >
          <div className="row" style={{ marginBottom: 8, gap: 6, flexWrap: "wrap" }}>
            <strong style={{ fontSize: 12.5 }}>主图</strong>
            <span className="spacer" />
            <Button
              size="sm"
              variant={pickSlot === "primary" ? "primary" : "soft"}
              icon={<Images size={12} />}
              onClick={() => setPickSlot((cur) => (cur === "primary" ? null : "primary"))}
            >
              从已有选择
            </Button>
            {entity.primary_asset && (
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  loading={bindingId === "clear" && pickSlot === "primary"}
                  onClick={() => void bindAsset("primary", null)}
                >
                  解绑
                </Button>
                <a
                  className="btn btn-ghost btn-sm"
                  href={entity.primary_asset.url}
                  target="_blank"
                  rel="noreferrer"
                >
                  <Download size={12} /> 原图
                </a>
              </>
            )}
          </div>
          {entity.primary_asset ? (
            <a href={entity.primary_asset.url} target="_blank" rel="noreferrer" style={{ display: "block" }}>
              <img
                src={entity.primary_asset.url}
                alt={`${entity.name} 主图`}
                style={{
                  width: "100%",
                  maxHeight: 380,
                  objectFit: "contain",
                  borderRadius: 8,
                  background: "var(--bg)",
                  display: "block",
                }}
              />
            </a>
          ) : (
            <div
              className="faint"
              style={{
                height: 220,
                borderRadius: 8,
                border: "1px dashed var(--line)",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: 8,
                fontSize: 12.5,
              }}
            >
              <span>{busyPrimary ? "主图生成中…" : "尚未绑定主图"}</span>
              <Button
                size="sm"
                variant="soft"
                icon={<Images size={12} />}
                onClick={() => setPickSlot("primary")}
              >
                从已生成作品中选择
              </Button>
            </div>
          )}
        </div>

        {entity.kind !== "prop" && (
          <div
            style={{
              border: `1px solid ${pickSlot === "sheet" ? "var(--accent)" : "var(--line)"}`,
              borderRadius: 10,
              padding: 10,
              background: "var(--surface-2, var(--surface))",
            }}
          >
            <div className="row" style={{ marginBottom: 8, gap: 6, flexWrap: "wrap" }}>
              <strong style={{ fontSize: 12.5 }}>{sheetLabel}</strong>
              <span className="spacer" />
              <Button
                size="sm"
                variant={pickSlot === "sheet" ? "primary" : "soft"}
                icon={<Images size={12} />}
                onClick={() => setPickSlot((cur) => (cur === "sheet" ? null : "sheet"))}
              >
                从已有选择
              </Button>
              {entity.sheet_asset && (
                <>
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={bindingId === "clear" && pickSlot === "sheet"}
                    onClick={() => void bindAsset("sheet", null)}
                  >
                    解绑
                  </Button>
                  <a
                    className="btn btn-ghost btn-sm"
                    href={entity.sheet_asset.url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    <Download size={12} /> 原图
                  </a>
                </>
              )}
            </div>
            {entity.sheet_asset ? (
              <a href={entity.sheet_asset.url} target="_blank" rel="noreferrer" style={{ display: "block" }}>
                <img
                  src={entity.sheet_asset.url}
                  alt={`${entity.name} ${sheetLabel}`}
                  style={{
                    width: "100%",
                    maxHeight: 380,
                    objectFit: "contain",
                    borderRadius: 8,
                    background: "var(--bg)",
                    display: "block",
                  }}
                />
              </a>
            ) : (
              <div
                className="faint"
                style={{
                  height: 220,
                  borderRadius: 8,
                  border: "1px dashed var(--line)",
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  justifyContent: "center",
                  gap: 8,
                  fontSize: 12.5,
                }}
              >
                <span>{busySheet ? `${sheetLabel}生成中…` : `尚未绑定${sheetLabel}`}</span>
                <Button
                  size="sm"
                  variant="soft"
                  icon={<Images size={12} />}
                  onClick={() => setPickSlot("sheet")}
                >
                  从已生成作品中选择
                </Button>
              </div>
            )}
          </div>
        )}
      </div>

      {pickSlot && (
        <div
          style={{
            border: "1px solid var(--accent)",
            borderRadius: 10,
            padding: 12,
            marginBottom: 14,
            background: "var(--surface-2, var(--surface))",
          }}
        >
          <div className="row" style={{ gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
            <strong style={{ fontSize: 12.5 }}>
              选择一张图片作为「{entity.name}」的{pickSlot === "primary" ? "主图" : sheetLabel}
            </strong>
            <Chip active={scope === "project"} onClick={() => setScope("project")}>
              当前项目
            </Chip>
            <Chip active={scope === "all"} onClick={() => setScope("all")}>
              全部作品
            </Chip>
            <span className="spacer" />
            <Button size="sm" variant="ghost" onClick={() => setPickSlot(null)}>
              取消选择
            </Button>
          </div>
          {loadingPool ? (
            <div className="loading-row">
              <Loader2 size={14} className="spin" /> 正在加载已生成图片…
            </div>
          ) : pool.length === 0 ? (
            <p className="panel-hint" style={{ margin: 0 }}>
              {scope === "project" ? "当前项目暂无已生成图片，可切换「全部作品」查找。" : "作品库中暂无图片。"}
            </p>
          ) : (
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fill, minmax(110px, 1fr))",
                gap: 8,
                maxHeight: 260,
                overflowY: "auto",
                paddingRight: 2,
              }}
            >
              {pool.map((asset) => {
                const currentId = pickSlot === "primary" ? entity.primary_asset_id : entity.sheet_asset_id;
                const isCurrent = asset.id === currentId;
                return (
                  <button
                    key={asset.id}
                    type="button"
                    disabled={bindingId !== null}
                    onClick={() => void bindAsset(pickSlot, asset.id)}
                    style={{
                      position: "relative",
                      padding: 0,
                      borderRadius: 8,
                      overflow: "hidden",
                      border: `2px solid ${isCurrent ? "var(--accent)" : "var(--line)"}`,
                      background: "var(--bg)",
                      cursor: "pointer",
                      aspectRatio: "1 / 1",
                    }}
                    title={asset.prompt || "点击绑定"}
                  >
                    <img
                      src={asset.thumb_url || asset.url}
                      alt=""
                      loading="lazy"
                      style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                    />
                    {isCurrent && (
                      <span
                        style={{
                          position: "absolute",
                          top: 4,
                          right: 4,
                          background: "var(--accent)",
                          color: "#fff",
                          borderRadius: 999,
                          padding: "2px 6px",
                          fontSize: 10,
                          fontWeight: 600,
                        }}
                      >
                        当前
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div>
          <div className="faint" style={{ fontSize: 11.5, marginBottom: 4 }}>
            {entity.kind === "character" ? "视觉外观与造型描述" : entity.kind === "scene" ? "空间环境与光影描述" : "造型、材质与细节描述"}
          </div>
          <div
            style={{
              fontSize: 13,
              lineHeight: 1.65,
              padding: "10px 12px",
              borderRadius: 8,
              border: "1px solid var(--line)",
              background: "var(--surface-2, var(--surface))",
              whiteSpace: "pre-wrap",
            }}
          >
            {entity.appearance || "尚未填写详细外观描述"}
          </div>
        </div>
        {entity.kind === "character" && (
          <div className="faint" style={{ fontSize: 12 }}>
            <Headphones size={12} style={{ display: "inline", marginRight: 4, verticalAlign: "-1px" }} />
            绑定音色：{entity.voice_id ? `${entity.voice_name || entity.voice_id}（${entity.voice_speed}x）` : "未指定（使用默认音色）"}
          </div>
        )}
      </div>
    </Modal>
  );
}

function EntityFormModal({
  open,
  projectId,
  entity,
  initialKind,
  voices,
  onClose,
  onSaved,
}: {
  open: boolean;
  projectId: string;
  entity?: ProjectEntity;
  initialKind?: ProjectEntityKind;
  voices: VoicePreset[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [kind, setKind] = useState<ProjectEntityKind>(initialKind ?? "character");
  const [name, setName] = useState("");
  const [summary, setSummary] = useState("");
  const [appearance, setAppearance] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [voiceSpeed, setVoiceSpeed] = useState("1.0");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setKind(entity?.kind ?? initialKind ?? "character");
    setName(entity?.name ?? "");
    setSummary(entity?.summary ?? "");
    setAppearance(entity?.appearance ?? "");
    setVoiceId(entity?.voice_id ?? "");
    setVoiceSpeed(String(entity?.voice_speed ?? 1.0));
  }, [open, entity]);

  const save = async () => {
    if (!name.trim()) return toast("请填写资产名称", "error");
    const voiceObj = voices.find((v) => v.id === voiceId);
    const speedNum = Math.max(0.5, Math.min(2.0, Number(voiceSpeed) || 1.0));
    setSaving(true);
    try {
      if (entity) {
        await api.entities.patch(projectId, entity.id, {
          name: name.trim(),
          summary,
          appearance,
          voice_id: kind === "character" ? voiceId : "",
          voice_name: kind === "character" ? voiceObj?.name ?? voiceId : "",
          voice_speed: speedNum,
        });
        toast("资产已更新", "success");
      } else {
        await api.entities.create(projectId, {
          kind,
          name: name.trim(),
          summary,
          appearance,
          voice_id: kind === "character" ? voiceId : "",
          voice_name: kind === "character" ? voiceObj?.name ?? voiceId : "",
          voice_speed: speedNum,
        });
        toast("已新建项目资产", "success");
      }
      await onSaved();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  const kindMeta =
    kind === "scene"
      ? {
          label: "场景",
          createTitle: "新建场景资产",
          subtitle: "建立统一空间、时段光影与陈设档案，所有分镜一键引用",
          namePlaceholder: "例如：便利店门外雨街_深夜",
          nameHint: "建议格式：地点_时段，如 霓虹事务所_夜晚",
          summaryLabel: "场景定位 / 氛围简介",
          summaryPlaceholder: "例如：冷暖强对比的雨夜街角，情绪转折发生地",
          appearanceLabel: "空间环境与光影描述",
          appearanceHint: "用于自动生成空镜主图 / 四视图与跨镜头环境一致",
          appearancePlaceholder: "建筑结构、空间布局、地面材质、天气、时段光线与色温细节…",
          saveLabel: "保存场景",
        }
      : kind === "prop"
        ? {
            label: "道具",
            createTitle: "新建道具资产",
            subtitle: "建立关键道具材质与外观档案，所有分镜一键引用",
            namePlaceholder: "例如：黄铜怀表",
            nameHint: "在分镜中可用 @图N[名称] 引用",
            summaryLabel: "道具作用 / 剧情简介",
            summaryPlaceholder: "例如：停在 02:17 的核心叙事信物",
            appearanceLabel: "造型、材质与细节描述",
            appearanceHint: "用于自动生成道具白底设定图与跨镜头一致性",
            appearancePlaceholder: "尺寸比例、材质质感、颜色、纹理、刻痕或使用痕迹…",
            saveLabel: "保存道具",
          }
        : {
            label: "角色",
            createTitle: "新建角色资产",
            subtitle: "建立统一角色视觉档案与配音音色，所有分镜一键引用",
            namePlaceholder: "例如：林知夏",
            nameHint: "在分镜中可用 @图N[名称] 引用",
            summaryLabel: "身份 / 简介",
            summaryPlaceholder: "身份、关系或核心性格特征",
            appearanceLabel: "视觉外观与造型描述",
            appearanceHint: "用于自动生成白底主图 / 五视图与跨镜头一致性",
            appearancePlaceholder: "年龄、脸型五官、发型发色、标志性服装、配色与配饰细节…",
            saveLabel: "保存角色",
          };

  return (
    <Modal
      open={open}
      title={entity ? `编辑${kindMeta.label} · ${entity.name}` : kindMeta.createTitle}
      subtitle={kindMeta.subtitle}
      onClose={onClose}
      width={600}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            {kindMeta.saveLabel}
          </Button>
        </>
      }
    >
      <div style={{ display: "grid", gridTemplateColumns: "140px 1fr", gap: 10 }}>
        <Field label="资产类型">
          <select
            className="select"
            value={kind}
            disabled={Boolean(entity)}
            onChange={(e) => setKind(e.target.value as ProjectEntityKind)}
          >
            <option value="character">角色</option>
            <option value="scene">场景</option>
            <option value="prop">道具</option>
          </select>
        </Field>
        <Field label="标准名称" hint={kindMeta.nameHint}>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={kindMeta.namePlaceholder} />
        </Field>
      </div>
      <Field label={kindMeta.summaryLabel}>
        <input className="input" value={summary} onChange={(e) => setSummary(e.target.value)} placeholder={kindMeta.summaryPlaceholder} />
      </Field>
      <Field label={kindMeta.appearanceLabel} hint={kindMeta.appearanceHint}>
        <textarea className="textarea" rows={3} value={appearance} onChange={(e) => setAppearance(e.target.value)} placeholder={kindMeta.appearancePlaceholder} />
      </Field>
      {kind === "character" && (
        <div style={{ display: "grid", gridTemplateColumns: "1.4fr 1fr", gap: 10 }}>
          <Field label="绑定配音音色（TTS）">
            <select className="select" value={voiceId} onChange={(e) => setVoiceId(e.target.value)}>
              <option value="">不指定（使用默认音色）</option>
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} · {v.style}
                </option>
              ))}
            </select>
          </Field>
          <Field label="默认语速 (0.5 - 2.0)">
            <input
              className="input"
              type="number"
              step="0.1"
              min="0.5"
              max="2.0"
              value={voiceSpeed}
              onChange={(e) => setVoiceSpeed(e.target.value)}
            />
          </Field>
        </div>
      )}
    </Modal>
  );
}
