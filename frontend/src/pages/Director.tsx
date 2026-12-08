import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Check,
  Clapperboard,
  Download,
  FileUp,
  Film,
  Image as ImageIcon,
  Images,
  Loader2,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  Video,
  Wand2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useInterval } from "../lib/hooks";
import { useStore } from "../lib/store";
import type { Asset, StoryboardData, StoryboardShot, StoryScene } from "../lib/types";
import { Badge, Button, EmptyState, Field, IconButton, Modal, PageHead } from "../components/ui";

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
  const [aspectRatio, setAspectRatio] = useState("16:9");

  const [importOpen, setImportOpen] = useState(false);
  const [sceneModal, setSceneModal] = useState<{ open: boolean; scene?: StoryScene }>({ open: false });
  const [pickerShot, setPickerShot] = useState<StoryboardShot | null>(null);
  const [pendingJobs, setPendingJobs] = useState<Record<string, string>>({}); // shotId -> jobId

  const imageModels = useMemo(
    () => models.filter((m) => m.modality === "image" && m.available),
    [models],
  );
  const videoModels = useMemo(
    () => models.filter((m) => m.modality === "video" && m.available),
    [models],
  );

  useEffect(() => {
    if (!imageModelId && imageModels[0]) setImageModelId(imageModels[0].id);
  }, [imageModelId, imageModels]);

  useEffect(() => {
    if (!videoModelId && videoModels[0]) setVideoModelId(videoModels[0].id);
  }, [videoModelId, videoModels]);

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

  const generateShot = async (shot: StoryboardShot, modality: "image" | "video") => {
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
      <>
        <PageHead
          eyebrow="Director · D3"
          title="导演台 · 剧本与分镜"
          description="导入 Fountain 剧本或小说大纲，拆解场次与镜头表，并在每个镜头上直接出关键帧、图生视频与挑片。"
        />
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
      </>
    );
  }

  return (
    <>
      <PageHead
        eyebrow="Director · D3"
        title="导演台 · 剧本与分镜"
        description="从故事剧本到场次拆解、镜头语法与一键关键帧/首帧视频生成，统一管理全片分镜。"
        actions={
          <>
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
            <Button variant="ghost" icon={<FileUp size={15} />} onClick={() => setImportOpen(true)}>
              导入剧本 / 小说
            </Button>
            {board && board.scene_count > 0 && (
              <a className="btn btn-soft" href={api.storyboard.exportFountainUrl(resolvedProjectId)}>
                <Download size={15} /> 导出 .fountain
              </a>
            )}
            <Button
              variant="primary"
              icon={<Plus size={15} />}
              onClick={() => setSceneModal({ open: true })}
            >
              新建场次
            </Button>
          </>
        }
      />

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
                        generating={Boolean(pendingJobs[shot.id])}
                        onSave={(patchBody) => void updateShot(shot, patchBody)}
                        onMove={(delta) => void moveShot(shot, delta)}
                        onDelete={() => void removeShot(shot)}
                        onGenerateImage={() => void generateShot(shot, "image")}
                        onGenerateVideo={() => void generateShot(shot, "video")}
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
      )}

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
  generating,
  onSave,
  onMove,
  onDelete,
  onGenerateImage,
  onGenerateVideo,
  onOpenPicker,
  onSendStudio,
}: {
  shot: StoryboardShot;
  index: number;
  total: number;
  grammar: StoryboardData["grammar"];
  generating: boolean;
  onSave: (patchBody: Parameters<typeof api.storyboard.patchShot>[2]) => void;
  onMove: (delta: -1 | 1) => void;
  onDelete: () => void;
  onGenerateImage: () => void;
  onGenerateVideo: () => void;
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
          placeholder="对白 / 旁白 / 音效备注（可选）"
        />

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
            onClick={onGenerateVideo}
          >
            {shot.hero_asset?.kind === "image" ? "首帧生视频" : "生成视频"}
          </Button>
          <Button size="sm" variant="ghost" icon={<Images size={13} />} onClick={onOpenPicker}>
            挑片 / 绑定 ({shot.candidates.length})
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
                return (
                  <div key={cand.id} className={`candidate-tile ${isHero ? "is-hero" : ""}`}>
                    <img src={cand.thumb_url} alt="" />
                    <div className="candidate-foot">
                      <Badge tone={isHero ? "accent" : "neutral"}>
                        {isHero ? "主画面" : cand.kind === "video" ? "视频" : "图像"}
                      </Badge>
                      <span className="spacer" />
                      {!isHero && (
                        <Button size="sm" variant="ghost" onClick={() => void setHero(cand.id)}>
                          设为主图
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
