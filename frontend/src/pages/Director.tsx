import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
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
  Loader2,
  MapPin,
  Mic,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  UserRound,
  Video,
  Wand2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useInterval } from "../lib/hooks";
import { useStore } from "../lib/store";
import type {
  Asset,
  ProjectEntity,
  ProjectEntityKind,
  StoryboardData,
  StoryboardShot,
  StoryScene,
  VoicePreset,
} from "../lib/types";
import { Badge, Button, Chip, EmptyState, Field, IconButton, Modal } from "../components/ui";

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

  const [board, setBoard] = useState<StoryboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [activeSceneId, setActiveSceneId] = useState("");
  const [imageModelId, setImageModelId] = useState("");
  const [videoModelId, setVideoModelId] = useState("");
  const [audioModelId, setAudioModelId] = useState("");
  const [aspectRatio, setAspectRatio] = useState("16:9");

  const [importOpen, setImportOpen] = useState(false);
  const [sceneModal, setSceneModal] = useState<{ open: boolean; scene?: StoryScene }>({ open: false });
  const [entityModal, setEntityModal] = useState<{ open: boolean; entity?: ProjectEntity }>({ open: false });
  const [entityKindFilter, setEntityKindFilter] = useState<"" | ProjectEntityKind>("");
  const [entitiesOpen, setEntitiesOpen] = useState(true);
  const [extractingEntities, setExtractingEntities] = useState(false);
  const [planningScene, setPlanningScene] = useState(false);
  const [dubbingScene, setDubbingScene] = useState(false);
  const [voices, setVoices] = useState<VoicePreset[]>([]);
  const [pickerShot, setPickerShot] = useState<StoryboardShot | null>(null);
  const [pendingJobs, setPendingJobs] = useState<Record<string, string>>({}); // targetKey -> jobId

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
    if (!imageModelId && imageModels[0]) setImageModelId(imageModels[0].id);
  }, [imageModelId, imageModels]);

  useEffect(() => {
    if (!videoModelId && videoModels[0]) setVideoModelId(videoModels[0].id);
  }, [videoModelId, videoModels]);

  useEffect(() => {
    if (!audioModelId && audioModels[0]) setAudioModelId(audioModels[0].id);
  }, [audioModelId, audioModels]);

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
          <Button variant="ghost" size="sm" icon={<FileUp size={14} />} onClick={() => setImportOpen(true)}>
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
      ) : !board || board.scenes.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={<BookOpen size={22} />}
            title="该项目还没有剧本或场次"
            description="可以一键导入 Fountain 剧本或小说段落自动拆分场次与初始镜头，也可以手动创建第一场。"
            action={
              <div className="row" style={{ gap: 8 }}>
                <Button variant="primary" icon={<FileUp size={15} />} onClick={() => setImportOpen(true)}>
                  导入剧本 / 小说
                </Button>
                <Button variant="soft" icon={<Plus size={15} />} onClick={() => setSceneModal({ open: true })}>
                  手动新建场次
                </Button>
              </div>
            }
          />
        </div>
      ) : (
        <>
          <section className="panel" style={{ flex: "none", marginBottom: 10, padding: "10px 14px" }}>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              <strong style={{ fontSize: 13 }}>
                项目 RPS 资产库（角色 / 场景 / 道具 · {board.entities?.length ?? 0}）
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
                onClick={() => void extractProjectEntities()}
              >
                从剧本自动提取
              </Button>
              <Button size="sm" variant="ghost" icon={<Plus size={13} />} onClick={() => setEntityModal({ open: true })}>
                新建资产
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEntitiesOpen((v) => !v)}>
                {entitiesOpen ? "收起" : "展开"}
              </Button>
            </div>

            {entitiesOpen && (
              <div style={{ marginTop: 10, maxHeight: 220, overflowY: "auto", paddingRight: 2 }}>
                {(board.entities ?? []).filter((e) => !entityKindFilter || e.kind === entityKindFilter).length === 0 ? (
                  <p className="panel-hint" style={{ margin: 0 }}>
                    暂无实体资产。点击「从剧本自动提取」可按 角色 / 场景 / 道具 建立固定档案，生成定妆图后在分镜中一键勾选绑定，自动保持多镜人物与场景一致。
                  </p>
                ) : (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))", gap: 10 }}>
                    {(board.entities ?? [])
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
                            <div className="row" style={{ gap: 8, alignItems: "flex-start" }}>
                              {thumb ? (
                                <img
                                  src={thumb}
                                  alt=""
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
                    variant="ghost"
                    icon={<Mic size={13} />}
                    loading={dubbingScene}
                    onClick={() => void dubActiveScene()}
                  >
                    整场配音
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
                    {activeScene.shots.map((shot, idx) => (
                      <ShotCard
                        key={shot.id}
                        shot={shot}
                        index={idx}
                        total={activeScene.shots.length}
                        grammar={grammar}
                        allEntities={board.entities ?? []}
                        generating={Boolean(pendingJobs[shot.id])}
                        dubbing={Boolean(pendingJobs[`dub:${shot.id}`])}
                        onSave={(patchBody) => void updateShot(shot, patchBody)}
                        onMove={(delta) => void moveShot(shot, delta)}
                        onDelete={() => void removeShot(shot)}
                        onGenerateImage={() => void generateShot(shot, "image")}
                        onGenerateVideo={(useLastFrame) => void generateShot(shot, "video", useLastFrame)}
                        onDub={() => void dubShot(shot)}
                        onOpenPicker={() => setPickerShot(shot)}
                        onSendStudio={() => sendShotToStudio(shot)}
                      />
                    ))}
                  </div>
                )}
              </>
            )}
          </section>
        </div>
        </>
      )}

      <EntityFormModal
        open={entityModal.open}
        projectId={resolvedProjectId}
        entity={entityModal.entity}
        voices={voices}
        onClose={() => setEntityModal({ open: false })}
        onSaved={async () => {
          setEntityModal({ open: false });
          await loadBoard(true);
        }}
      />

      <ImportScriptModal
        open={importOpen}
        projectId={resolvedProjectId}
        onClose={() => setImportOpen(false)}
        onImported={async () => {
          setImportOpen(false);
          await loadBoard();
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
  generating,
  dubbing,
  onSave,
  onMove,
  onDelete,
  onGenerateImage,
  onGenerateVideo,
  onDub,
  onOpenPicker,
  onSendStudio,
}: {
  shot: StoryboardShot;
  index: number;
  total: number;
  grammar: StoryboardData["grammar"];
  allEntities: ProjectEntity[];
  generating: boolean;
  dubbing: boolean;
  onSave: (patchBody: Parameters<typeof api.storyboard.patchShot>[2]) => void;
  onMove: (delta: -1 | 1) => void;
  onDelete: () => void;
  onGenerateImage: () => void;
  onGenerateVideo: (useLastFrame: boolean) => void;
  onDub: () => void;
  onOpenPicker: () => void;
  onSendStudio: () => void;
}) {
  const [title, setTitle] = useState(shot.title);
  const [prompt, setPrompt] = useState(shot.prompt);
  const [dialogue, setDialogue] = useState(shot.dialogue);
  const [durationSec, setDurationSec] = useState((shot.duration_ms / 1000).toFixed(1));

  useEffect(() => {
    setTitle(shot.title);
    setPrompt(shot.prompt);
    setDialogue(shot.dialogue);
    setDurationSec((shot.duration_ms / 1000).toFixed(1));
  }, [shot.id, shot.title, shot.prompt, shot.dialogue, shot.duration_ms]);

  const commitText = () => {
    const parsed = Number(durationSec.trim());
    const sec = Number.isFinite(parsed) && parsed > 0 ? parsed : shot.duration_ms / 1000;
    const ms = Math.max(500, Math.min(120000, Math.round(sec * 1000)));
    setDurationSec((ms / 1000).toFixed(1));
    if (
      title !== shot.title ||
      prompt !== shot.prompt ||
      dialogue !== shot.dialogue ||
      ms !== shot.duration_ms
    ) {
      onSave({ title, prompt, dialogue, duration_ms: ms });
    }
  };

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
          placeholder="画面描述 / 视觉提示词（人物动作、构图、光线、场景细节）…"
        />

        <input
          className="input shot-dialogue-input"
          value={dialogue}
          onChange={(e) => setDialogue(e.target.value)}
          onBlur={commitText}
          placeholder="对白 / 旁白（支持 [角色名]：“台词” 自动匹配角色音色配音）"
        />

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
            <audio src={shot.audio_asset.url} controls style={{ height: 28, flex: 1, maxWidth: 320 }} />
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
          >
            {shot.audio_asset_id ? "重新配音" : "生成配音"}
          </Button>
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
  projectId,
  onClose,
  onImported,
}: {
  open: boolean;
  projectId: string;
  onClose: () => void;
  onImported: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [mode, setMode] = useState<"fountain" | "novel">("fountain");
  const [text, setText] = useState("");
  const [autoShots, setAutoShots] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const handleFile = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    setText(await file.text());
    if (file.name.toLowerCase().endsWith(".fountain")) setMode("fountain");
    if (fileRef.current) fileRef.current.value = "";
  };

  const submit = async () => {
    if (!text.trim()) return toast("请先粘贴或选择剧本文本", "error");
    setBusy(true);
    try {
      const res = await api.storyboard.importScript(projectId, {
        mode,
        text,
        auto_shots: autoShots,
        replace_existing: replaceExisting,
      });
      toast(`已导入 ${res.imported_scenes} 个场次、${res.imported_shots} 个初始镜头`, "success");
      setText("");
      await onImported();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "导入失败", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title="导入剧本或小说"
      subtitle="支持标准 Fountain 剧本（INT./EXT./内景/外景）或按段落拆分小说大纲"
      onClose={onClose}
      width={680}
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
            解析并导入
          </Button>
        </>
      }
    >
      <div className="row" style={{ gap: 12, marginBottom: 10 }}>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "fountain"} onChange={() => setMode("fountain")} />
          Fountain 剧本格式
        </label>
        <label className="row" style={{ gap: 6, fontSize: 12.5, cursor: "pointer" }}>
          <input type="radio" checked={mode === "novel"} onChange={() => setMode("novel")} />
          小说 / 大纲纯文本
        </label>
      </div>
      <textarea
        className="textarea"
        rows={10}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={
          mode === "fountain"
            ? "# 第一章 雨夜\n\nINT. 霓虹侦探事务所 - 夜\n雨滴敲打百叶窗，林舟点燃台灯，审视桌上的旧照片。\n\nEXT. 潮湿小巷 - 夜\n霓虹灯倒映在积水中，黑衣人快步走入雾中。"
            : "第一章 初遇\n\n雨夜的街头霓虹闪烁，女孩撑着透明雨伞在站台等人。\n\n列车缓缓驶入，车窗反射出她的侧脸。"
        }
      />
      <div className="row" style={{ gap: 16, marginTop: 10, fontSize: 12 }}>
        <label className="row" style={{ gap: 6, cursor: "pointer" }}>
          <input type="checkbox" checked={autoShots} onChange={(e) => setAutoShots(e.target.checked)} />
          按场次段落自动拆出初始镜头草稿
        </label>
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

function EntityFormModal({
  open,
  projectId,
  entity,
  voices,
  onClose,
  onSaved,
}: {
  open: boolean;
  projectId: string;
  entity?: ProjectEntity;
  voices: VoicePreset[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [kind, setKind] = useState<ProjectEntityKind>("character");
  const [name, setName] = useState("");
  const [summary, setSummary] = useState("");
  const [appearance, setAppearance] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [voiceSpeed, setVoiceSpeed] = useState("1.0");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setKind(entity?.kind ?? "character");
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

  return (
    <Modal
      open={open}
      title={entity ? `编辑资产 · ${entity.name}` : "新建 RPS 资产（角色 / 场景 / 道具）"}
      subtitle="建立统一视觉档案与角色配音音色，所有分镜一键引用"
      onClose={onClose}
      width={600}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            保存资产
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
        <Field label="标准名称" hint={kind === "scene" ? "建议格式：地点_时段，如 霓虹事务所_夜晚" : "在分镜中可用 @图N[名称] 引用"}>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={kind === "character" ? "林舟" : kind === "scene" ? "霓虹事务所_夜晚" : "旧怀表"} />
        </Field>
      </div>
      <Field label="身份 / 简介">
        <input className="input" value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="身份、关系或核心叙事作用" />
      </Field>
      <Field label="视觉外观与造型描述" hint="用于自动生成主图/设定卡与分镜一致性">
        <textarea className="textarea" rows={3} value={appearance} onChange={(e) => setAppearance(e.target.value)} placeholder="五官特征、发型、标志性服装/材质/光影细节…" />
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
