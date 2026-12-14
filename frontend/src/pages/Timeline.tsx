import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Captions,
  Clapperboard,
  Download,
  Film,
  Headphones,
  History,
  Loader2,
  Pause,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Trash2,
  Volume2,
  VolumeX,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { formatRelative } from "../lib/hooks";
import { useStore } from "../lib/store";
import type { Asset, Timeline, TimelineClip, TimelineTrack } from "../lib/types";
import { Badge, Button, EmptyState, Field, IconButton, Modal } from "../components/ui";

const PX_PER_SEC = 56;

function fmtTime(ms: number): string {
  const total = Math.max(0, ms) / 1000;
  const m = Math.floor(total / 60);
  const s = total - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
}

export default function TimelinePage({ onGoProjects }: { onGoProjects: () => void }) {
  const { projects, activeProjectId, setActiveProjectId, toast } = useStore();
  const resolvedProjectId = useMemo(() => {
    if (activeProjectId && projects.some((p) => p.id === activeProjectId)) return activeProjectId;
    return projects.find((p) => p.status === "active")?.id ?? projects[0]?.id ?? "";
  }, [activeProjectId, projects]);

  const [list, setList] = useState<Timeline[]>([]);
  const [activeId, setActiveId] = useState("");
  const [timeline, setTimeline] = useState<Timeline | null>(null);
  const [tracks, setTracks] = useState<TimelineTrack[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [renderedAsset, setRenderedAsset] = useState<Asset | null>(null);
  const [dirty, setDirty] = useState(false);

  const [playheadMs, setPlayheadMs] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [selected, setSelected] = useState<{ trackId: string; clipId: string } | null>(null);
  const [addClipTrack, setAddClipTrack] = useState<TimelineTrack | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [renderModalOpen, setRenderModalOpen] = useState(false);
  const [burnSubtitles, setBurnSubtitles] = useState(true);
  const [transition, setTransition] = useState<"none" | "fade">("fade");
  const [transitionMs, setTransitionMs] = useState("300");
  const [kenBurns, setKenBurns] = useState(false);
  const [keepVideoAudio, setKeepVideoAudio] = useState(false);
  const [bgmDucking, setBgmDucking] = useState(true);
  const [projectAssets, setProjectAssets] = useState<Asset[]>([]);
  const [nameModal, setNameModal] = useState<{
    open: boolean;
    mode: "create" | "rename";
    fromStoryboard: boolean;
    value: string;
  }>({ open: false, mode: "create", fromStoryboard: false, value: "" });
  const [nameBusy, setNameBusy] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const playRef = useRef({ playing: false, lastTs: 0, head: 0 });
  const previewVideoRef = useRef<HTMLVideoElement | null>(null);
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  const totalDurationMs = useMemo(() => {
    let end = 0;
    for (const t of tracks) {
      for (const c of t.clips) {
        end = Math.max(end, c.start_ms + c.duration_ms);
      }
    }
    return Math.max(end, 8000);
  }, [tracks]);

  const loadList = useCallback(
    async (preferId?: string) => {
      if (!resolvedProjectId) {
        setList([]);
        setTimeline(null);
        setTracks([]);
        return;
      }
      setLoading(true);
      try {
        const [tlRes, assetRes] = await Promise.all([
          api.timelines.list(resolvedProjectId),
          api.assets.list({ project_id: resolvedProjectId, limit: 120 }),
        ]);
        setList(tlRes.items);
        setProjectAssets(assetRes.items);
        const nextId =
          (preferId !== undefined
            ? preferId && tlRes.items.some((i) => i.id === preferId)
              ? preferId
              : tlRes.items[0]?.id
            : activeId && tlRes.items.some((i) => i.id === activeId)
              ? activeId
              : tlRes.items[0]?.id) ?? "";
        setActiveId(nextId);
        if (nextId) {
          const detail = await api.timelines.get(resolvedProjectId, nextId);
          setTimeline(detail);
          setTracks(detail.tracks);
          setDirty(false);
        } else {
          setTimeline(null);
          setTracks([]);
          setDirty(false);
        }
      } catch (error) {
        toast(error instanceof ApiError ? error.message : "读取时间线失败", "error");
      } finally {
        setLoading(false);
      }
    },
    [resolvedProjectId, activeId, toast],
  );

  const seekTo = useCallback((ms: number) => {
    const clamped = Math.max(0, Math.round(ms));
    playRef.current.head = clamped;
    playRef.current.lastTs = performance.now();
    setPlayheadMs(clamped);
  }, []);

  useEffect(() => {
    setPlaying(false);
    seekTo(0);
    setSelected(null);
    setRenderedAsset(null);
    void loadList();
  }, [resolvedProjectId]);

  const selectTimeline = async (tid: string) => {
    if (!resolvedProjectId) return;
    setActiveId(tid);
    setPlaying(false);
    seekTo(0);
    setSelected(null);
    try {
      const detail = await api.timelines.get(resolvedProjectId, tid);
      setTimeline(detail);
      setTracks(detail.tracks);
      setDirty(false);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "切换时间线失败", "error");
    }
  };

  // Playback ticker
  useEffect(() => {
    playRef.current.playing = playing;
    if (!playing) return;
    let raf = 0;
    playRef.current.lastTs = performance.now();
    const tick = (now: number) => {
      if (!playRef.current.playing) return;
      const dt = now - playRef.current.lastTs;
      playRef.current.lastTs = now;
      const next = playRef.current.head + dt;
      if (next >= totalDurationMs) {
        playRef.current.head = 0;
        setPlayheadMs(0);
        setPlaying(false);
        return;
      }
      playRef.current.head = next;
      setPlayheadMs(Math.round(next));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, totalDurationMs]);

  const assetMap = useMemo(() => {
    const map: Record<string, { url: string; thumb_url: string; kind: string; prompt: string }> = {};
    if (timeline?.asset_map) {
      for (const [k, v] of Object.entries(timeline.asset_map)) {
        map[k] = { url: v.url, thumb_url: v.thumb_url, kind: v.kind, prompt: v.prompt };
      }
    }
    for (const a of projectAssets) {
      map[a.id] = { url: a.url, thumb_url: a.thumb_url, kind: a.kind, prompt: a.prompt };
    }
    return map;
  }, [timeline, projectAssets]);

  const activeVideoClip = useMemo(() => {
    for (const t of tracks) {
      if (t.kind !== "video" || t.muted) continue;
      const found = t.clips.find(
        (c) => playheadMs >= c.start_ms && playheadMs < c.start_ms + c.duration_ms,
      );
      if (found) return found;
    }
    return null;
  }, [tracks, playheadMs]);

  const activeSubText = useMemo(() => {
    const texts: string[] = [];
    for (const t of tracks) {
      if (t.kind !== "subtitle" || t.muted) continue;
      for (const c of t.clips) {
        if (playheadMs >= c.start_ms && playheadMs < c.start_ms + c.duration_ms && c.text.trim()) {
          texts.push(c.text.trim());
        }
      }
    }
    return texts.join("\n");
  }, [tracks, playheadMs]);

  const activeAudioClip = useMemo(() => {
    for (const t of tracks) {
      if (t.kind !== "audio" || t.muted) continue;
      const found = t.clips.find(
        (c) => playheadMs >= c.start_ms && playheadMs < c.start_ms + c.duration_ms && c.asset_id,
      );
      if (found) return found;
    }
    return null;
  }, [tracks, playheadMs]);

  const activePreviewAsset = activeVideoClip?.asset_id ? assetMap[activeVideoClip.asset_id] : null;
  const activeAudioAsset = activeAudioClip?.asset_id ? assetMap[activeAudioClip.asset_id] : null;

  useEffect(() => {
    const el = previewVideoRef.current;
    if (!el || !activeVideoClip || !activePreviewAsset || activePreviewAsset.kind !== "video") return;
    const offsetSec = Math.max(0, ((playheadMs - activeVideoClip.start_ms) + activeVideoClip.trim_start_ms) / 1000);
    if (Math.abs(el.currentTime - offsetSec) > (playing ? 0.5 : 0.12)) {
      el.currentTime = offsetSec;
    }
    if (playing && el.paused) {
      void el.play().catch(() => { /* ignore autoplay restriction */ });
    } else if (!playing && !el.paused) {
      el.pause();
    }
  }, [playheadMs, playing, activeVideoClip?.id, activePreviewAsset?.url]);

  useEffect(() => {
    const el = previewAudioRef.current;
    if (!el) return;
    if (!activeAudioClip || !activeAudioAsset) {
      if (!el.paused) el.pause();
      return;
    }
    el.volume = Math.max(0, Math.min(1, activeAudioClip.volume ?? 1));
    const offsetSec = Math.max(0, ((playheadMs - activeAudioClip.start_ms) + activeAudioClip.trim_start_ms) / 1000);
    if (Math.abs(el.currentTime - offsetSec) > (playing ? 0.45 : 0.12)) {
      try {
        el.currentTime = offsetSec;
      } catch {
        /* ignore before metadata loaded */
      }
    }
    if (playing && el.paused) {
      void el.play().catch(() => { /* ignore autoplay restriction */ });
    } else if (!playing && !el.paused) {
      el.pause();
    }
  }, [playheadMs, playing, activeAudioClip?.id, activeAudioClip?.volume, activeAudioAsset?.url]);

  const openCreateTimeline = (fromStoryboard: boolean) => {
    if (!resolvedProjectId) return;
    setNameModal({
      open: true,
      mode: "create",
      fromStoryboard,
      value: fromStoryboard ? `分镜初剪 ${list.length + 1}` : `时间线 ${list.length + 1}`,
    });
  };

  const openRenameTimeline = () => {
    if (!timeline) return;
    setNameModal({
      open: true,
      mode: "rename",
      fromStoryboard: false,
      value: timeline.name,
    });
  };

  const submitTimelineName = async () => {
    if (!resolvedProjectId) return;
    const trimmed = nameModal.value.trim();
    if (!trimmed) {
      toast("请输入时间线名称", "error");
      return;
    }
    setNameBusy(true);
    try {
      if (nameModal.mode === "create") {
        const created = await api.timelines.create(resolvedProjectId, {
          name: trimmed,
          from_storyboard: nameModal.fromStoryboard,
        });
        setList((current) => [created, ...current]);
        setActiveId(created.id);
        setTimeline(created);
        setTracks(created.tracks);
        setDirty(false);
        setPlaying(false);
        seekTo(0);
        setSelected(null);
        setRenderedAsset(null);
        setNameModal((cur) => ({ ...cur, open: false }));
        toast(
          nameModal.fromStoryboard ? `已从分镜创建「${created.name}」` : `已创建「${created.name}」`,
          "success",
        );
      } else if (timeline) {
        const updated = await api.timelines.update(resolvedProjectId, timeline.id, { name: trimmed });
        setTimeline(updated);
        setList((current) =>
          current.map((item) => (item.id === updated.id ? { ...item, name: updated.name } : item)),
        );
        setNameModal((cur) => ({ ...cur, open: false }));
        toast(`时间线已重命名为「${updated.name}」`, "success");
      }
    } catch (error) {
      toast(
        error instanceof ApiError ? error.message : nameModal.mode === "create" ? "创建失败" : "重命名失败",
        "error",
      );
    } finally {
      setNameBusy(false);
    }
  };

  const confirmDeleteTimeline = async () => {
    if (!resolvedProjectId || !timeline) return;
    setDeleting(true);
    try {
      const removedName = timeline.name;
      const fallbackId = list.find((item) => item.id !== timeline.id)?.id ?? "";
      await api.timelines.remove(resolvedProjectId, timeline.id);
      setDeleteOpen(false);
      setPlaying(false);
      seekTo(0);
      setSelected(null);
      setRenderedAsset(null);
      await loadList(fallbackId);
      toast(`已删除时间线「${removedName}」`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除时间线失败", "error");
    } finally {
      setDeleting(false);
    }
  };

  const saveTimeline = async (saveSnapshot = false, snapshotLabel = ""): Promise<boolean> => {
    if (!resolvedProjectId || !timeline) return false;
    setSaving(true);
    try {
      const updated = await api.timelines.update(resolvedProjectId, timeline.id, {
        tracks,
        save_snapshot: saveSnapshot,
        snapshot_label: snapshotLabel,
      });
      setTimeline(updated);
      setTracks(updated.tracks);
      setDirty(false);
      toast(saveSnapshot ? "已保存并创建历史快照" : "时间线已保存", "success");
      return true;
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
      return false;
    } finally {
      setSaving(false);
    }
  };

  const syncFromStoryboard = async () => {
    if (!resolvedProjectId || !timeline) return;
    if (!window.confirm("从最新分镜同步 V1 画面轨、A1 配音轨与 S1 字幕轨？（当前版本会自动保存快照，手动添加的 BGM 轨会保留）")) {
      return;
    }
    try {
      const updated = await api.timelines.syncStoryboard(resolvedProjectId, timeline.id);
      setTimeline(updated);
      setTracks(updated.tracks);
      setDirty(false);
      toast("已从分镜同步 V1 / A1 配音 / S1 字幕三轨", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "同步失败", "error");
    }
  };

  const restoreSnap = async (snapId: string) => {
    if (!resolvedProjectId || !timeline) return;
    try {
      const updated = await api.timelines.restoreSnapshot(resolvedProjectId, timeline.id, snapId);
      setTimeline(updated);
      setTracks(updated.tracks);
      setDirty(false);
      setHistoryOpen(false);
      toast("已恢复到选定历史快照", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "恢复失败", "error");
    }
  };

  const renderMp4 = async () => {
    if (!resolvedProjectId || !timeline) return;
    if (dirty) {
      const saved = await saveTimeline(false);
      if (!saved) return;
    }
    setRendering(true);
    try {
      const res = await api.timelines.render(resolvedProjectId, timeline.id, {
        burn_subtitles: burnSubtitles,
        transition,
        transition_ms: Math.max(50, Math.min(2000, Number(transitionMs) || 300)),
        ken_burns: kenBurns,
        keep_video_audio: keepVideoAudio,
        bgm_ducking: bgmDucking,
      });
      setRenderedAsset(res.item);
      setRenderModalOpen(false);
      toast("成片 MP4 已合成并保存到本项目作品库！", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "合成导出失败", "error");
    } finally {
      setRendering(false);
    }
  };

  const addBgmTrack = () => {
    const audioCount = tracks.filter((t) => t.kind === "audio").length;
    const nextIdx = audioCount + 1;
    const newTrack: TimelineTrack = {
      id: `a${nextIdx}`,
      kind: "audio",
      name: `背景音乐 / BGM A${nextIdx}`,
      muted: false,
      clips: [],
    };
    mutateTracks((current) => {
      const subIdx = current.findIndex((t) => t.kind === "subtitle");
      if (subIdx === -1) return [...current, newTrack];
      return [...current.slice(0, subIdx), newTrack, ...current.slice(subIdx)];
    });
    toast(`已新增音轨「${newTrack.name}」，可点击「添加」放入 BGM 并调低音量`, "success");
  };

  const mutateTracks = (fn: (current: TimelineTrack[]) => TimelineTrack[]) => {
    setTracks((current) => fn(current));
    setDirty(true);
  };

  const selectedTrack = selected ? tracks.find((t) => t.id === selected.trackId) ?? null : null;
  const selectedClip = selectedTrack?.clips.find((c) => c.id === selected?.clipId) ?? null;

  const updateSelectedClip = (patch: Partial<TimelineClip>) => {
    if (!selected) return;
    mutateTracks((current) =>
      current.map((track) =>
        track.id === selected.trackId
          ? {
              ...track,
              clips: track.clips
                .map((clip) => (clip.id === selected.clipId ? { ...clip, ...patch } : clip))
                .sort((a, b) => a.start_ms - b.start_ms),
            }
          : track,
      ),
    );
  };

  const deleteSelectedClip = () => {
    if (!selected) return;
    mutateTracks((current) =>
      current.map((track) =>
        track.id === selected.trackId
          ? { ...track, clips: track.clips.filter((clip) => clip.id !== selected.clipId) }
          : track,
      ),
    );
    setSelected(null);
  };

  const appendClipToTrack = (track: TimelineTrack, clip: Omit<TimelineClip, "id">) => {
    const id = `c_${Math.random().toString(36).slice(2, 10)}`;
    mutateTracks((current) =>
      current.map((t) =>
        t.id === track.id
          ? { ...t, clips: [...t.clips, { ...clip, id }].sort((a, b) => a.start_ms - b.start_ms) }
          : t,
      ),
    );
    setSelected({ trackId: track.id, clipId: id });
  };

  if (projects.length === 0) {
    return (
      <div className="panel">
        <EmptyState
          icon={<Film size={22} />}
          title="先创建一个项目"
          description="时间线归属于项目下；请先创建项目并准备好作品或分镜。"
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
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                项目：{p.name}
              </option>
            ))}
          </select>
          {list.length > 0 && (
            <>
              <select
                className="select select-compact"
                value={activeId}
                onChange={(event) => void selectTimeline(event.target.value)}
              >
                {list.map((tl) => (
                  <option key={tl.id} value={tl.id}>
                    {tl.name}
                  </option>
                ))}
              </select>
              {timeline && (
                <>
                  <IconButton label="重命名当前时间线" onClick={openRenameTimeline}>
                    <Pencil size={14} />
                  </IconButton>
                  <Button
                    variant="danger"
                    size="sm"
                    icon={<Trash2 size={14} />}
                    onClick={() => setDeleteOpen(true)}
                  >
                    删除时间线
                  </Button>
                </>
              )}
            </>
          )}
        </div>
        <div className="page-toolbar-right">
          <Button variant="ghost" size="sm" icon={<Clapperboard size={14} />} onClick={() => openCreateTimeline(true)}>
            从分镜新建
          </Button>
          <Button variant="soft" size="sm" icon={<Plus size={14} />} onClick={() => openCreateTimeline(false)}>
            新建空白
          </Button>
        </div>
      </div>

      {loading && !timeline ? (
        <div className="loading-row">
          <Loader2 size={16} className="spin" /> 正在加载时间线…
        </div>
      ) : !timeline ? (
        <div className="panel">
          <EmptyState
            icon={<Film size={22} />}
            title="该项目还没有剪辑时间线"
            description="可以直接从导演台分镜一键生成包含画面轨与对白字幕轨的时间线，或新建空白时间线自由编排。"
            action={
              <div className="row" style={{ gap: 8 }}>
                <Button variant="primary" icon={<Clapperboard size={15} />} onClick={() => openCreateTimeline(true)}>
                  从分镜一键生成时间线
                </Button>
                <Button variant="soft" icon={<Plus size={15} />} onClick={() => openCreateTimeline(false)}>
                  新建空白时间线
                </Button>
              </div>
            }
          />
        </div>
      ) : (
        <div className="timeline-page">
          <div className="timeline-top">
            <div className="timeline-preview-card panel">
              <div className="timeline-stage">
                {activePreviewAsset ? (
                  activePreviewAsset.kind === "video" ? (
                    <video
                      ref={previewVideoRef}
                      src={activePreviewAsset.url}
                      muted
                      playsInline
                    />
                  ) : (
                    <img src={activePreviewAsset.url} alt="" />
                  )
                ) : (
                  <div className="timeline-stage-empty">
                    <Film size={28} />
                    <span>播放头位置暂无画面片段</span>
                  </div>
                )}
                {activeSubText && <div className="timeline-sub-overlay">{activeSubText}</div>}
                <audio ref={previewAudioRef} src={activeAudioAsset?.url || undefined} hidden />
              </div>
              <div className="timeline-transport">
                <Button
                  size="sm"
                  variant="primary"
                  icon={playing ? <Pause size={14} /> : <Play size={14} />}
                  onClick={() => setPlaying((v) => !v)}
                >
                  {playing ? "暂停" : "播放预览"}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<RotateCcw size={13} />}
                  onClick={() => {
                    setPlaying(false);
                    setPlayheadMs(0);
                  }}
                >
                  归零
                </Button>
                <span className="mono" style={{ fontSize: 12 }}>
                  {fmtTime(playheadMs)} / {fmtTime(totalDurationMs)}
                </span>
                <span className="spacer" />
                <Badge>
                  {timeline.width}×{timeline.height} · {timeline.fps}fps
                </Badge>
              </div>
            </div>

            <div className="timeline-inspector panel">
              <div className="row" style={{ marginBottom: 10 }}>
                <strong style={{ fontSize: 13 }}>
                  {selectedClip ? `片段属性 · ${selectedClip.label || "未命名"}` : "操作与导出"}
                </strong>
                <span className="spacer" />
                {dirty && <Badge tone="warn">未保存</Badge>}
              </div>

              {selectedClip && selectedTrack ? (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <Field label="片段标签">
                    <input
                      className="input"
                      style={{ height: 30, fontSize: 12 }}
                      value={selectedClip.label}
                      onChange={(e) => updateSelectedClip({ label: e.target.value })}
                    />
                  </Field>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                    <Field label="开始时间 (秒)">
                      <SecNumberInput
                        valueMs={selectedClip.start_ms}
                        minMs={0}
                        onCommit={(ms) => updateSelectedClip({ start_ms: ms })}
                      />
                    </Field>
                    <Field label="持续时长 (秒)">
                      <SecNumberInput
                        valueMs={selectedClip.duration_ms}
                        minMs={200}
                        onCommit={(ms) => updateSelectedClip({ duration_ms: ms })}
                      />
                    </Field>
                  </div>
                  {selectedTrack.kind === "subtitle" ? (
                    <Field label="字幕文本">
                      <textarea
                        className="textarea"
                        rows={3}
                        value={selectedClip.text}
                        onChange={(e) => updateSelectedClip({ text: e.target.value })}
                      />
                    </Field>
                  ) : (
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                      <Field label="源裁切起点 (秒)">
                        <SecNumberInput
                          valueMs={selectedClip.trim_start_ms}
                          minMs={0}
                          onCommit={(ms) => updateSelectedClip({ trim_start_ms: ms })}
                        />
                      </Field>
                      {selectedTrack.kind === "audio" && (
                        <Field label="音量 (0 - 2)">
                          <input
                            className="input"
                            style={{ height: 30, fontSize: 12 }}
                            type="number"
                            step="0.1"
                            min="0"
                            max="2"
                            value={selectedClip.volume}
                            onChange={(e) => updateSelectedClip({ volume: Number(e.target.value || 1) })}
                          />
                        </Field>
                      )}
                    </div>
                  )}
                  <div className="row" style={{ gap: 6, marginTop: 4 }}>
                    <Button size="sm" variant="danger" icon={<Trash2 size={13} />} onClick={deleteSelectedClip}>
                      移除此片段
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setSelected(null)}>
                      取消选中
                    </Button>
                  </div>
                </div>
              ) : (
                <p className="panel-hint" style={{ margin: "0 0 12px" }}>
                  点击下方任意轨道的片段即可精细调节起止时间、裁切、音量或字幕文本。
                </p>
              )}

              <div className="timeline-ops">
                <Button size="sm" variant="soft" icon={<Save size={13} />} loading={saving} onClick={() => void saveTimeline(false)}>
                  保存
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<History size={13} />}
                  onClick={() => {
                    const label = window.prompt("快照备注（可选）", "手工里程碑");
                    if (label !== null) void saveTimeline(true, label);
                  }}
                >
                  存快照
                </Button>
                <Button size="sm" variant="ghost" icon={<History size={13} />} onClick={() => setHistoryOpen(true)}>
                  历史 ({timeline.snapshots?.length ?? 0})
                </Button>
                <Button size="sm" variant="ghost" icon={<RefreshCw size={13} />} onClick={() => void syncFromStoryboard()}>
                  同步分镜
                </Button>
                <Button size="sm" variant="ghost" icon={<Headphones size={13} />} onClick={addBgmTrack}>
                  + BGM 轨
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  icon={<Film size={13} />}
                  loading={rendering}
                  onClick={() => setRenderModalOpen(true)}
                >
                  合成导出 MP4
                </Button>
              </div>

              {renderedAsset && (
                <div className="rendered-banner">
                  <Badge tone="ok">最新导出成片</Badge>
                  <a className="btn btn-soft btn-sm" href={renderedAsset.download_url}>
                    <Download size={13} /> 下载 MP4
                  </a>
                </div>
              )}
            </div>
          </div>

          <div className="timeline-tracks-panel panel">
            <div className="timeline-ruler-row">
              <div className="timeline-track-label">时间标尺</div>
              <div
                className="timeline-ruler"
                style={{ width: Math.max(640, (totalDurationMs / 1000) * PX_PER_SEC + 80) }}
                onClick={(event) => {
                  const rect = event.currentTarget.getBoundingClientRect();
                  const sec = Math.max(0, (event.clientX - rect.left) / PX_PER_SEC);
                  seekTo(sec * 1000);
                }}
              >
                {Array.from({ length: Math.ceil(totalDurationMs / 2000) + 1 }, (_, i) => (
                  <span key={i} className="ruler-tick" style={{ left: i * 2 * PX_PER_SEC }}>
                    {i * 2}s
                  </span>
                ))}
                <i className="playhead-pin" style={{ left: (playheadMs / 1000) * PX_PER_SEC }} />
              </div>
            </div>

            {tracks.map((track) => (
              <div className="timeline-track-row" key={track.id}>
                <div className="timeline-track-label">
                  <div className="row" style={{ gap: 5 }}>
                    {track.kind === "video" ? (
                      <Film size={13} />
                    ) : track.kind === "audio" ? (
                      <Headphones size={13} />
                    ) : (
                      <Captions size={13} />
                    )}
                    <strong style={{ fontSize: 12 }}>{track.name}</strong>
                  </div>
                  <div className="row" style={{ gap: 4, marginTop: 4 }}>
                    <IconButton
                      label={track.muted ? "取消静音" : "静音/隐藏轨道"}
                      onClick={() =>
                        mutateTracks((cur) =>
                          cur.map((t) => (t.id === track.id ? { ...t, muted: !t.muted } : t)),
                        )
                      }
                    >
                      {track.muted ? <VolumeX size={12} /> : <Volume2 size={12} />}
                    </IconButton>
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Plus size={12} />}
                      onClick={() => {
                        if (track.kind === "subtitle") {
                          const end = track.clips.reduce((acc, c) => Math.max(acc, c.start_ms + c.duration_ms), 0);
                          appendClipToTrack(track, {
                            asset_id: null,
                            shot_id: null,
                            label: `字幕 ${track.clips.length + 1}`,
                            start_ms: end,
                            duration_ms: 2500,
                            trim_start_ms: 0,
                            volume: 1,
                            text: "请输入字幕文本",
                          });
                        } else {
                          setAddClipTrack(track);
                        }
                      }}
                    >
                      添加
                    </Button>
                  </div>
                </div>

                <div
                  className={`timeline-lane ${track.muted ? "is-muted" : ""}`}
                  style={{ width: Math.max(640, (totalDurationMs / 1000) * PX_PER_SEC + 80) }}
                >
                  <i className="playhead-line" style={{ left: (playheadMs / 1000) * PX_PER_SEC }} />
                  {track.clips.map((clip) => {
                    const left = (clip.start_ms / 1000) * PX_PER_SEC;
                    const width = Math.max(36, (clip.duration_ms / 1000) * PX_PER_SEC);
                    const isSel = selected?.trackId === track.id && selected?.clipId === clip.id;
                    const asset = clip.asset_id ? assetMap[clip.asset_id] : null;
                    return (
                      <button
                        type="button"
                        key={clip.id}
                        className={`tl-clip tl-clip-${track.kind} ${isSel ? "is-selected" : ""}`}
                        style={{ left, width }}
                        onClick={() => {
                          setSelected({ trackId: track.id, clipId: clip.id });
                          seekTo(clip.start_ms);
                        }}
                      >
                        {track.kind === "video" && asset?.thumb_url && (
                          <img src={asset.thumb_url} alt="" className="tl-clip-thumb" />
                        )}
                        <span className="tl-clip-text">
                          {track.kind === "subtitle" ? clip.text || clip.label : clip.label || "片段"}
                        </span>
                        <em className="tl-clip-dur">{(clip.duration_ms / 1000).toFixed(1)}s</em>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <Modal
        open={Boolean(addClipTrack)}
        title={`添加片段到「${addClipTrack?.name ?? ""}」`}
        subtitle="点击项目作品库中的任意素材直接追加到轨道末尾"
        onClose={() => setAddClipTrack(null)}
        width={680}
      >
        <div className="candidate-grid">
          {projectAssets
            .filter((asset) =>
              addClipTrack?.kind === "audio"
                ? asset.kind === "audio" || asset.kind === "video"
                : asset.kind === "image" || asset.kind === "video",
            )
            .map((asset) => (
              <button
                type="button"
                key={asset.id}
                className="candidate-tile"
                onClick={() => {
                  if (!addClipTrack) return;
                  const end = addClipTrack.clips.reduce(
                    (acc, c) => Math.max(acc, c.start_ms + c.duration_ms),
                    0,
                  );
                  appendClipToTrack(addClipTrack, {
                    asset_id: asset.id,
                    shot_id: null,
                    label: asset.prompt?.slice(0, 24) || (asset.kind === "audio" ? "音频片段" : "画面片段"),
                    start_ms: end,
                    duration_ms: asset.duration_ms && asset.duration_ms > 500 ? asset.duration_ms : 4000,
                    trim_start_ms: 0,
                    volume: 1,
                    text: "",
                  });
                  setAddClipTrack(null);
                }}
              >
                {asset.kind === "audio" ? (
                  <div className="audio-tile-cover" style={{ aspectRatio: "16/9" }}>
                    <Headphones size={20} />
                  </div>
                ) : (
                  <img src={asset.thumb_url} alt="" />
                )}
                <div className="candidate-foot">
                  <span style={{ fontSize: 11, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {asset.prompt || asset.kind}
                  </span>
                </div>
              </button>
            ))}
        </div>
      </Modal>

      <Modal
        open={renderModalOpen}
        title="成片渲染与导出选项"
        subtitle="由本机 FFmpeg 合成 MP4 并自动存入本项目作品库与配套外挂字幕轨"
        onClose={() => !rendering && setRenderModalOpen(false)}
        width={520}
        footer={
          <>
            <Button variant="ghost" disabled={rendering} onClick={() => setRenderModalOpen(false)}>
              取消
            </Button>
            <Button variant="primary" icon={<Film size={14} />} loading={rendering} onClick={() => void renderMp4()}>
              开始合成导出 MP4
            </Button>
          </>
        }
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
            <Field label="镜头转场">
              <select
                className="select"
                value={transition}
                onChange={(e) => setTransition(e.target.value as "none" | "fade")}
              >
                <option value="none">直切（无转场，最快）</option>
                <option value="fade">平滑叠化（xfade）</option>
              </select>
            </Field>
            <Field label="转场时长（毫秒）">
              <select
                className="select"
                value={transitionMs}
                onChange={(e) => setTransitionMs(e.target.value)}
                disabled={transition === "none"}
              >
                <option value="200">200 ms（干脆）</option>
                <option value="300">300 ms（推荐）</option>
                <option value="500">500 ms（柔和）</option>
                <option value="800">800 ms（抒情）</option>
              </select>
            </Field>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 9, fontSize: 12.5 }}>
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={burnSubtitles}
                onChange={(e) => setBurnSubtitles(e.target.checked)}
              />
              烧录中文硬字幕（将 S1 字幕轨以微软雅黑描边样式压入画面）
            </label>
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={kenBurns}
                onChange={(e) => setKenBurns(e.target.checked)}
              />
              静图缓慢微推镜（对 V1 中的静态图片启用 Ken Burns 推镜动态）
            </label>
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={keepVideoAudio}
                onChange={(e) => setKeepVideoAudio(e.target.checked)}
              />
              保留 V1 视频原声（自动检测含音轨的生成视频并参与最终混音）
            </label>
            <label className="row" style={{ gap: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={bgmDucking}
                onChange={(e) => setBgmDucking(e.target.checked)}
              />
              A2 背景音乐自动避让（A1 配音发声时自动压低 A2 BGM 音量）
            </label>
          </div>
        </div>
      </Modal>

      <Modal
        open={historyOpen}
        title="时间线历史快照"
        subtitle="每次同步分镜、手动存快照或恢复前都会自动备份；可一键回溯到任意版本"
        onClose={() => setHistoryOpen(false)}
        width={520}
      >
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {(timeline?.snapshots ?? []).map((snap) => (
            <div key={snap.id} className="member-row">
              <div className="member-info">
                <strong>{snap.label}</strong>
                <span>{formatRelative(snap.created_at)}</span>
              </div>
              <Button size="sm" variant="soft" onClick={() => void restoreSnap(snap.id)}>
                恢复此版本
              </Button>
            </div>
          ))}
        </div>
      </Modal>

      <Modal
        open={nameModal.open}
        title={nameModal.mode === "create" ? (nameModal.fromStoryboard ? "从分镜新建时间线" : "新建空白时间线") : "重命名时间线"}
        onClose={() => setNameModal((cur) => ({ ...cur, open: false }))}
        width={420}
        footer={
          <>
            <Button variant="ghost" onClick={() => setNameModal((cur) => ({ ...cur, open: false }))}>
              取消
            </Button>
            <Button variant="primary" loading={nameBusy} onClick={() => void submitTimelineName()}>
              {nameModal.mode === "create" ? "创建" : "保存"}
            </Button>
          </>
        }
      >
        <Field label="时间线名称">
          <input
            className="input"
            value={nameModal.value}
            onChange={(event) => setNameModal((cur) => ({ ...cur, value: event.target.value }))}
            onKeyDown={(event) => {
              if (event.key === "Enter") void submitTimelineName();
            }}
            placeholder="例如：第一集粗剪"
            autoFocus
          />
        </Field>
      </Modal>

      <Modal
        open={deleteOpen}
        title={`删除时间线「${timeline?.name ?? ""}」`}
        subtitle="将删除该时间线的所有轨道编排与历史快照；项目中的原始图片、视频、音频和已导出的成片不会受影响。"
        onClose={() => setDeleteOpen(false)}
        width={440}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteOpen(false)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={deleting}
              icon={<Trash2 size={14} />}
              onClick={() => void confirmDeleteTimeline()}
            >
              确认删除
            </Button>
          </>
        }
      >
        <p className="muted" style={{ margin: 0, fontSize: 13 }}>
          确定要永久删除当前时间线吗？此操作无法撤销。
        </p>
      </Modal>
    </>
  );
}

function SecNumberInput({
  valueMs,
  minMs = 0,
  onCommit,
}: {
  valueMs: number;
  minMs?: number;
  onCommit: (ms: number) => void;
}) {
  const [draft, setDraft] = useState((valueMs / 1000).toFixed(1));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) setDraft((valueMs / 1000).toFixed(1));
  }, [valueMs, focused]);

  const commit = () => {
    const parsed = Number(draft.trim());
    if (Number.isFinite(parsed)) {
      const clamped = Math.max(minMs, Math.round(parsed * 1000));
      onCommit(clamped);
      setDraft((clamped / 1000).toFixed(1));
    } else {
      setDraft((valueMs / 1000).toFixed(1));
    }
  };

  return (
    <input
      className="input"
      style={{ height: 30, fontSize: 12 }}
      type="text"
      inputMode="decimal"
      value={draft}
      onFocus={() => setFocused(true)}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        setFocused(false);
        commit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.currentTarget.blur();
        }
      }}
    />
  );
}
