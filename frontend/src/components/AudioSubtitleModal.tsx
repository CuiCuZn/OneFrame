import { useCallback, useEffect, useRef, useState } from "react";
import {
  Captions,
  Download,
  FileUp,
  Headphones,
  Loader2,
  Mic,
  Play,
  Plus,
  Save,
  Trash2,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import type { Asset, SubtitleSegment, SubtitleTrack } from "../lib/types";
import { Badge, Button, Field, Modal } from "./ui";

function msToSecStr(ms: number): string {
  return (Math.max(0, ms) / 1000).toFixed(2);
}

function secStrToMs(raw: string, fallback: number): number {
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 0) return fallback;
  return Math.round(num * 1000);
}

export default function AudioSubtitleModal({
  open,
  asset,
  onClose,
  onExtracted,
  onSubtitlesChanged,
}: {
  open: boolean;
  asset: Asset | null;
  onClose: () => void;
  onExtracted?: (audioAsset: Asset) => void;
  onSubtitlesChanged?: (tracks: SubtitleTrack[]) => void;
}) {
  const { channels, toast } = useStore();
  const [tracks, setTracks] = useState<SubtitleTrack[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeId, setActiveId] = useState("");
  const [label, setLabel] = useState("默认字幕");
  const [language, setLanguage] = useState("zh");
  const [segments, setSegments] = useState<SubtitleSegment[]>([]);
  const [saving, setSaving] = useState(false);
  const [extractFmt, setExtractFmt] = useState<"mp3" | "wav">("mp3");
  const [extracting, setExtracting] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [importLabel, setImportLabel] = useState("导入字幕");
  const [importLang, setImportLang] = useState("zh");
  const [importing, setImporting] = useState(false);

  const openaiChannels = channels.filter(
    (ch) => ch.enabled && ch.base_url && (ch.protocol === "openai_image" || ch.protocol === "openai_video"),
  );
  const [txChannelId, setTxChannelId] = useState("");
  const [txModel, setTxModel] = useState("whisper-1");
  const [txLanguage, setTxLanguage] = useState("zh");
  const [transcribing, setTranscribing] = useState(false);

  const mediaRef = useRef<HTMLVideoElement | HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const syncEditorFromTrack = useCallback((track: SubtitleTrack | null) => {
    if (!track) {
      setActiveId("");
      setLabel("默认字幕");
      setLanguage("zh");
      setSegments([]);
      return;
    }
    setActiveId(track.id);
    setLabel(track.label);
    setLanguage(track.language);
    setSegments(track.segments.map((item) => ({ ...item })));
  }, []);

  const loadTracks = useCallback(
    async (preferId?: string) => {
      if (!asset) return;
      setLoading(true);
      try {
        const res = await api.assets.subtitles.list(asset.id);
        setTracks(res.items);
        onSubtitlesChanged?.(res.items);
        const picked =
          (preferId ? res.items.find((item) => item.id === preferId) : null) ??
          res.items[0] ??
          null;
        syncEditorFromTrack(picked);
      } catch (error) {
        toast(error instanceof ApiError ? error.message : "读取字幕失败", "error");
      } finally {
        setLoading(false);
      }
    },
    [asset, onSubtitlesChanged, syncEditorFromTrack, toast],
  );

  useEffect(() => {
    if (!open || !asset) return;
    setImportOpen(false);
    setImportText("");
    if (openaiChannels.length > 0 && !txChannelId) {
      setTxChannelId(openaiChannels[0].id);
    }
    void loadTracks();
  }, [open, asset?.id]);

  if (!open || !asset) return null;

  const activeTrack = tracks.find((item) => item.id === activeId) ?? null;

  const seekTo = (ms: number) => {
    const el = mediaRef.current;
    if (!el) return;
    el.currentTime = Math.max(0, ms / 1000);
    void el.play().catch(() => {
      /* autoplay might be blocked */
    });
  };

  const addSegmentAtNow = () => {
    const nowMs = Math.round((mediaRef.current?.currentTime ?? 0) * 1000);
    const next: SubtitleSegment = {
      start_ms: nowMs,
      end_ms: nowMs + 2500,
      text: "新字幕内容",
    };
    setSegments((current) => [...current, next].sort((a, b) => a.start_ms - b.start_ms));
  };

  const createEmptyTrack = async () => {
    try {
      const created = await api.assets.subtitles.create(asset.id, {
        label: `字幕轨 ${tracks.length + 1}`,
        language: "zh",
        source: "manual",
        segments: [{ start_ms: 0, end_ms: 2500, text: "第一句字幕" }],
      });
      await loadTracks(created.id);
      toast("已新建字幕轨", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "创建失败", "error");
    }
  };

  const saveTrack = async () => {
    if (!activeTrack) {
      if (!segments.length) return toast("请先添加至少一条字幕", "error");
      setSaving(true);
      try {
        const created = await api.assets.subtitles.create(asset.id, {
          label: label.trim() || "默认字幕",
          language: language.trim() || "zh",
          source: "manual",
          segments,
        });
        await loadTracks(created.id);
        toast("字幕已保存", "success");
      } catch (error) {
        toast(error instanceof ApiError ? error.message : "保存失败", "error");
      } finally {
        setSaving(false);
      }
      return;
    }

    setSaving(true);
    try {
      const updated = await api.assets.subtitles.update(asset.id, activeTrack.id, {
        label: label.trim() || "默认字幕",
        language: language.trim() || "zh",
        segments,
      });
      await loadTracks(updated.id);
      toast("字幕已更新", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  const deleteTrack = async (track: SubtitleTrack) => {
    if (!window.confirm(`删除字幕轨「${track.label}」？`)) return;
    try {
      await api.assets.subtitles.remove(asset.id, track.id);
      await loadTracks();
      toast("字幕轨已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const importSubtitle = async () => {
    if (!importText.trim()) return toast("请粘贴或选择 SRT / VTT 字幕文件", "error");
    setImporting(true);
    try {
      const created = await api.assets.subtitles.create(asset.id, {
        label: importLabel.trim() || "导入字幕",
        language: importLang.trim() || "zh",
        source: "import",
        raw_text: importText,
      });
      setImportOpen(false);
      setImportText("");
      await loadTracks(created.id);
      toast(`已导入 ${created.segment_count} 条字幕`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "导入失败", "error");
    } finally {
      setImporting(false);
    }
  };

  const handleSubtitleFile = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    const text = await file.text();
    setImportText(text);
    setImportLabel(file.name.replace(/\.(srt|vtt)$/i, "") || "导入字幕");
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const extractAudio = async () => {
    setExtracting(true);
    try {
      const res = await api.assets.extractAudio(asset.id, extractFmt);
      toast(`已提取 ${extractFmt.toUpperCase()} 独立音频至作品库`, "success");
      onExtracted?.(res.item);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提取音轨失败", "error");
    } finally {
      setExtracting(false);
    }
  };

  const runTranscribe = async () => {
    setTranscribing(true);
    try {
      const created = await api.assets.subtitles.transcribe(asset.id, {
        channel_id: txChannelId || undefined,
        model: txModel.trim() || "whisper-1",
        language: txLanguage.trim(),
      });
      await loadTracks(created.id);
      toast(`转写完成，共生成 ${created.segment_count} 条字幕`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "语音转写失败", "error");
    } finally {
      setTranscribing(false);
    }
  };

  return (
    <Modal
      open={open}
      title={asset.kind === "video" ? "音频与字幕工作台" : "音频字幕与转写"}
      subtitle="支持提取独立音轨、OpenAI Whisper 兼容语音转写、SRT/WebVTT 导入导出与实时挂轨预览"
      onClose={onClose}
      width={860}
      footer={
        <>
          {activeTrack && (
            <div className="row" style={{ gap: 6, marginRight: "auto" }}>
              <a className="btn btn-ghost btn-sm" href={activeTrack.srt_url}>
                <Download size={13} /> 导出 SRT
              </a>
              <a className="btn btn-ghost btn-sm" href={`${activeTrack.vtt_url}&dl=1`}>
                <Download size={13} /> 导出 VTT
              </a>
            </div>
          )}
          <Button variant="ghost" onClick={onClose}>
            关闭
          </Button>
          <Button
            variant="primary"
            icon={<Save size={14} />}
            loading={saving}
            onClick={() => void saveTrack()}
          >
            保存字幕
          </Button>
        </>
      }
    >
      <div className="audio-sub-layout">
        <div className="audio-sub-left">
          <div className="audio-sub-player">
            {asset.kind === "video" ? (
              <video
                key={`${asset.id}-${activeTrack?.vtt_url ?? "none"}`}
                ref={(el) => {
                  mediaRef.current = el;
                }}
                src={asset.url}
                poster={asset.poster_url || asset.thumb_url}
                controls
                playsInline
                style={{ width: "100%", maxHeight: 240, borderRadius: 10, background: "#000" }}
              >
                {activeTrack && (
                  <track
                    kind="subtitles"
                    src={activeTrack.vtt_url}
                    srcLang={activeTrack.language || "zh"}
                    label={activeTrack.label}
                    default
                  />
                )}
              </video>
            ) : (
              <div className="audio-player-box">
                <Headphones size={26} />
                <audio
                  ref={(el) => {
                    mediaRef.current = el;
                  }}
                  src={asset.url}
                  controls
                  style={{ width: "100%" }}
                />
              </div>
            )}
          </div>

          {asset.kind === "video" && (
            <div className="sub-tool-card">
              <div className="sub-tool-title">
                <Headphones size={14} /> <strong>提取独立音轨</strong>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <select
                  className="select select-compact"
                  value={extractFmt}
                  onChange={(event) => setExtractFmt(event.target.value as "mp3" | "wav")}
                >
                  <option value="mp3">MP3（轻量通用）</option>
                  <option value="wav">WAV（16kHz PCM）</option>
                </select>
                <Button
                  size="sm"
                  variant="soft"
                  loading={extracting}
                  onClick={() => void extractAudio()}
                >
                  提取并入库
                </Button>
              </div>
            </div>
          )}

          <div className="sub-tool-card">
            <div className="sub-tool-title">
              <Mic size={14} /> <strong>AI 语音转写（Whisper 兼容）</strong>
            </div>
            <div className="sub-tx-grid">
              <Field label="渠道">
                <select
                  className="select select-compact"
                  style={{ width: "100%" }}
                  value={txChannelId}
                  onChange={(event) => setTxChannelId(event.target.value)}
                >
                  <option value="">自动选择可用 OpenAI 兼容渠道</option>
                  {openaiChannels.map((ch) => (
                    <option key={ch.id} value={ch.id}>
                      {ch.name}
                    </option>
                  ))}
                </select>
              </Field>
              <div style={{ display: "grid", gridTemplateColumns: "1.2fr 0.8fr", gap: 8 }}>
                <Field label="模型">
                  <input
                    className="input"
                    style={{ height: 30, fontSize: 12 }}
                    value={txModel}
                    onChange={(event) => setTxModel(event.target.value)}
                    placeholder="whisper-1"
                  />
                </Field>
                <Field label="语言">
                  <select
                    className="select select-compact"
                    style={{ width: "100%" }}
                    value={txLanguage}
                    onChange={(event) => setTxLanguage(event.target.value)}
                  >
                    <option value="">自动识别</option>
                    <option value="zh">中文</option>
                    <option value="en">英文</option>
                    <option value="ja">日语</option>
                  </select>
                </Field>
              </div>
              <Button
                size="sm"
                variant="primary"
                icon={<Mic size={13} />}
                loading={transcribing}
                onClick={() => void runTranscribe()}
              >
                开始转写生成字幕
              </Button>
            </div>
          </div>
        </div>

        <div className="audio-sub-right">
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <strong style={{ fontSize: 12.5, display: "inline-flex", alignItems: "center", gap: 5 }}>
              <Captions size={14} /> 字幕轨（{tracks.length}）
            </strong>
            <span className="spacer" />
            <Button size="sm" variant="ghost" icon={<FileUp size={13} />} onClick={() => setImportOpen((v) => !v)}>
              导入 SRT/VTT
            </Button>
            <Button size="sm" variant="soft" icon={<Plus size={13} />} onClick={() => void createEmptyTrack()}>
              新建字幕轨
            </Button>
          </div>

          {importOpen && (
            <div className="sub-tool-card">
              <div className="row" style={{ gap: 8, marginBottom: 6 }}>
                <input
                  className="input"
                  style={{ height: 30, fontSize: 12, flex: 1 }}
                  value={importLabel}
                  onChange={(event) => setImportLabel(event.target.value)}
                  placeholder="字幕轨名称"
                />
                <input
                  className="input"
                  style={{ height: 30, fontSize: 12, width: 72 }}
                  value={importLang}
                  onChange={(event) => setImportLang(event.target.value)}
                  placeholder="zh"
                />
                <Button size="sm" variant="ghost" onClick={() => fileInputRef.current?.click()}>
                  选文件
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".srt,.vtt,text/plain"
                  hidden
                  onChange={(event) => void handleSubtitleFile(event.target.files)}
                />
              </div>
              <textarea
                className="textarea"
                rows={4}
                value={importText}
                onChange={(event) => setImportText(event.target.value)}
                placeholder={"粘贴 SRT 或 WebVTT 内容，例如：\n1\n00:00:00,000 --> 00:00:02,500\n你好，这是一条字幕"}
              />
              <div className="row" style={{ justifyContent: "flex-end", gap: 6, marginTop: 6 }}>
                <Button size="sm" variant="ghost" onClick={() => setImportOpen(false)}>
                  取消
                </Button>
                <Button size="sm" variant="primary" loading={importing} onClick={() => void importSubtitle()}>
                  解析并导入
                </Button>
              </div>
            </div>
          )}

          {loading ? (
            <div className="loading-row">
              <Loader2 size={14} className="spin" /> 读取字幕轨…
            </div>
          ) : (
            <>
              {tracks.length > 0 && (
                <div className="sub-track-tabs">
                  {tracks.map((track) => (
                    <div
                      key={track.id}
                      className={`sub-track-pill ${track.id === activeId ? "is-active" : ""}`}
                      onClick={() => syncEditorFromTrack(track)}
                    >
                      <span>{track.label}</span>
                      <Badge>{track.language}</Badge>
                      <button
                        type="button"
                        className="folder-mini-btn"
                        title="删除字幕轨"
                        onClick={(event) => {
                          event.stopPropagation();
                          void deleteTrack(track);
                        }}
                      >
                        <Trash2 size={11} />
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <div className="row" style={{ gap: 8 }}>
                <input
                  className="input"
                  style={{ height: 30, fontSize: 12, flex: 1 }}
                  value={label}
                  onChange={(event) => setLabel(event.target.value)}
                  placeholder="字幕轨名称"
                />
                <input
                  className="input"
                  style={{ height: 30, fontSize: 12, width: 72 }}
                  value={language}
                  onChange={(event) => setLanguage(event.target.value)}
                  placeholder="zh"
                />
                <Button size="sm" variant="soft" icon={<Plus size={13} />} onClick={addSegmentAtNow}>
                  在当前时间加一句
                </Button>
              </div>

              <div className="sub-seg-list">
                {segments.length === 0 ? (
                  <div className="panel-hint" style={{ padding: "24px 12px", textAlign: "center" }}>
                    暂无字幕条目。可点击「AI 语音转写」、「导入 SRT/VTT」或「在当前时间加一句」开始编辑。
                  </div>
                ) : (
                  segments.map((seg, idx) => (
                    <div className="sub-seg-row" key={idx}>
                      <button
                        type="button"
                        className="icon-btn"
                        title="跳转播放此处"
                        onClick={() => seekTo(seg.start_ms)}
                      >
                        <Play size={12} />
                      </button>
                      <SubTimeInput
                        valueMs={seg.start_ms}
                        title="开始秒数"
                        onCommit={(ms) =>
                          setSegments((current) =>
                            current.map((row, i) => (i === idx ? { ...row, start_ms: ms } : row)),
                          )
                        }
                      />
                      <span className="faint">→</span>
                      <SubTimeInput
                        valueMs={seg.end_ms}
                        title="结束秒数"
                        onCommit={(ms) =>
                          setSegments((current) =>
                            current.map((row, i) => (i === idx ? { ...row, end_ms: ms } : row)),
                          )
                        }
                      />
                      <input
                        className="input sub-text-input"
                        value={seg.text}
                        onChange={(event) =>
                          setSegments((current) =>
                            current.map((row, i) => (i === idx ? { ...row, text: event.target.value } : row)),
                          )
                        }
                        placeholder="字幕内容"
                      />
                      <button
                        type="button"
                        className="folder-mini-btn"
                        title="删除此句"
                        onClick={() => setSegments((current) => current.filter((_, i) => i !== idx))}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}

function SubTimeInput({
  valueMs,
  title,
  onCommit,
}: {
  valueMs: number;
  title: string;
  onCommit: (ms: number) => void;
}) {
  const [draft, setDraft] = useState(msToSecStr(valueMs));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) setDraft(msToSecStr(valueMs));
  }, [valueMs, focused]);

  const commit = () => {
    const next = secStrToMs(draft, valueMs);
    onCommit(next);
    setDraft(msToSecStr(next));
  };

  return (
    <input
      className="input sub-time-input"
      type="text"
      inputMode="decimal"
      value={draft}
      title={title}
      onFocus={() => setFocused(true)}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={() => {
        setFocused(false);
        commit();
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
      }}
    />
  );
}
