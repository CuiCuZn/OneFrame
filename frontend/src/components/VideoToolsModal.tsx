import { useEffect, useRef, useState } from "react";
import { Camera, Image as ImageIcon, Scissors } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import type { Asset } from "../lib/types";
import { Button, Modal, Segmented, Toggle } from "./ui";

type VideoTab = "trim" | "frame" | "cover";

const MIN_CLIP_MS = 200;

function seconds(ms: number): string {
  return `${(Math.max(0, ms) / 1000).toFixed(1)}s`;
}

export default function VideoToolsModal({
  open,
  asset,
  onClose,
  onChanged,
}: {
  open: boolean;
  asset: Asset | null;
  onClose: () => void;
  onChanged: (updated?: Asset) => void;
}) {
  const { toast } = useStore();
  const [tab, setTab] = useState<VideoTab>("trim");
  const [startMs, setStartMs] = useState(0);
  const [endMs, setEndMs] = useState(0);
  const [atMs, setAtMs] = useState(0);
  const [precise, setPrecise] = useState(false);
  const [busy, setBusy] = useState(false);
  const [frame, setFrame] = useState<Asset | null>(null);
  const [probedDuration, setProbedDuration] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);

  const duration = Math.max(0, asset?.duration_ms ?? 0, probedDuration);

  useEffect(() => {
    if (!open || !asset) return;
    const known = Math.max(0, asset.duration_ms ?? 0);
    setTab("trim");
    setProbedDuration(known);
    setStartMs(0);
    setEndMs(known);
    setAtMs(Math.min(1000, Math.floor(known / 2)));
    setPrecise(false);
    setFrame(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, asset?.id]);

  const handleLoadedMetadata = (element: HTMLVideoElement) => {
    if (!asset) return;
    const mediaDuration =
      Number.isFinite(element.duration) && element.duration > 0
        ? Math.round(element.duration * 1000)
        : 0;
    const effective = Math.max(duration, mediaDuration);
    if (mediaDuration > 0 && duration <= 0) {
      setProbedDuration(mediaDuration);
      setStartMs(0);
      setEndMs(mediaDuration);
      setAtMs(Math.min(1000, Math.floor(mediaDuration / 2)));
    }
    if (effective > 0) {
      element.currentTime =
        Math.min(atMs || Math.min(1000, Math.floor(effective / 2)), Math.max(0, effective - 100)) /
        1000;
    }
    const patchBody: { width?: number; height?: number; duration_ms?: number } = {};
    if (!asset.width && element.videoWidth > 0) patchBody.width = element.videoWidth;
    if (!asset.height && element.videoHeight > 0) patchBody.height = element.videoHeight;
    if (!asset.duration_ms && mediaDuration > 0) patchBody.duration_ms = mediaDuration;
    if (Object.keys(patchBody).length > 0) {
      void api.assets
        .patch(asset.id, patchBody)
        .then((updated) => onChanged(updated))
        .catch(() => {
          /* best effort */
        });
    }
  };

  const seek = (ms: number) => {
    const next = Math.max(0, Math.min(ms, duration));
    setAtMs(next);
    if (videoRef.current) videoRef.current.currentTime = next / 1000;
  };

  const changeStart = (raw: number) => {
    const next = Math.max(0, Math.min(raw, endMs - MIN_CLIP_MS, duration));
    setStartMs(next);
    if (endMs - next < MIN_CLIP_MS) setEndMs(Math.min(duration, next + MIN_CLIP_MS));
    if (videoRef.current) videoRef.current.currentTime = next / 1000;
  };

  const changeEnd = (raw: number) => {
    const next = Math.max(startMs + MIN_CLIP_MS, Math.min(raw, duration));
    setEndMs(next);
    if (videoRef.current) videoRef.current.currentTime = Math.max(0, next - 50) / 1000;
  };

  const syncFromPlayer = (element: HTMLVideoElement) => {
    if (tab === "trim" || !Number.isFinite(element.currentTime)) return;
    const ms = Math.round(element.currentTime * 1000);
    const clamped = Math.max(0, Math.min(ms, Math.max(0, duration - 100)));
    setAtMs(clamped);
  };

  const submit = async () => {
    if (!asset) return;
    setBusy(true);
    try {
      if (tab === "trim") {
        if (endMs - startMs < MIN_CLIP_MS) {
          toast("裁剪片段不能短于 0.2 秒", "error");
          return;
        }
        await api.assets.trim(asset.id, {
          start_ms: startMs,
          end_ms: endMs,
          precise,
        });
        toast("已生成裁剪片段");
        onChanged();
        onClose();
      } else if (tab === "frame") {
        const { item } = await api.assets.extractFrame(asset.id, { at_ms: atMs });
        setFrame(item);
        onChanged();
        toast("已抽出一帧");
      } else {
        const updated = await api.assets.setCover(asset.id, { at_ms: atMs });
        onChanged(updated);
        toast("封面已更新");
      }
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    } finally {
      setBusy(false);
    }
  };

  const actionLabel =
    tab === "trim" ? "生成片段" : tab === "frame" ? "截取当前帧" : "设为封面";

  return (
    <Modal
      open={open}
      title="视频工具"
      subtitle="裁剪片段、抽取画面、设置封面；结果会写入作品库并保留来源"
      onClose={onClose}
      width={820}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            关闭
          </Button>
          <span className="grow" />
          <Button
            variant="primary"
            loading={busy}
            disabled={!asset || duration <= 0}
            onClick={() => void submit()}
          >
            {actionLabel}
          </Button>
        </>
      }
    >
      {!asset ? null : (
        <div className="video-tools">
          <div className="video-tools-stage">
            <video
              key={asset.id}
              ref={videoRef}
              src={asset.url}
              poster={asset.poster_url || asset.thumb_url}
              controls
              playsInline
              onLoadedMetadata={(event) => handleLoadedMetadata(event.currentTarget)}
              onTimeUpdate={(event) => syncFromPlayer(event.currentTarget)}
              onSeeked={(event) => syncFromPlayer(event.currentTarget)}
            />
          </div>

          {duration <= 0 ? (
            <p className="hint-block">正在从视频播放器读取时长与尺寸…若长时间未读取，请先点一下播放。</p>
          ) : (
            <>
              <Segmented<VideoTab>
                value={tab}
                onChange={setTab}
                options={[
                  { value: "trim", label: <><Scissors size={13} /> 裁剪</> },
                  { value: "frame", label: <><Camera size={13} /> 抽帧</> },
                  { value: "cover", label: <><ImageIcon size={13} /> 封面</> },
                ]}
              />

              {tab === "trim" && (
                <div className="tool-panel">
                  <div className="video-tools-range">
                    <div className="video-tools-time">
                      <span>起点</span>
                      <b>{seconds(startMs)}</b>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={Math.max(0, endMs - MIN_CLIP_MS)}
                      step={100}
                      value={startMs}
                      onChange={(event) => changeStart(Number(event.target.value))}
                    />
                  </div>
                  <div className="video-tools-range">
                    <div className="video-tools-time">
                      <span>终点</span>
                      <b>{seconds(endMs)}</b>
                    </div>
                    <input
                      type="range"
                      min={Math.min(duration, startMs + MIN_CLIP_MS)}
                      max={duration}
                      step={100}
                      value={endMs}
                      onChange={(event) => changeEnd(Number(event.target.value))}
                    />
                  </div>
                  <div className="video-tools-time">
                    <span>片段时长</span>
                    <b>{seconds(endMs - startMs)}</b>
                  </div>
                  <div className="row">
                    <Toggle checked={precise} onChange={setPrecise} label="精确裁剪" />
                    <span className="tool-label">精确裁剪（重新编码，较慢；默认流复制更快）</span>
                  </div>
                </div>
              )}

              {tab !== "trim" && (
                <div className="tool-panel">
                  <div className="video-tools-range">
                    <div className="video-tools-time">
                      <span>画面时间</span>
                      <b>{seconds(atMs)}</b>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={Math.max(0, duration - 100)}
                      step={100}
                      value={Math.min(atMs, Math.max(0, duration - 100))}
                      onChange={(event) => seek(Number(event.target.value))}
                    />
                  </div>
                  <span className="tool-hint">
                    拖动滑块或播放视频后再选时间；抽帧会生成一张新的图片素材。
                  </span>
                </div>
              )}

              {tab === "frame" && frame && (
                <div className="tool-result">
                  <img src={frame.thumb_url} alt="" />
                  <a className="btn btn-soft btn-sm" href={frame.download_url}>
                    下载这一帧
                  </a>
                </div>
              )}

              {tab === "cover" && asset.poster_url && (
                <div className="tool-result">
                  <img src={asset.poster_url} alt="" />
                  <span className="tool-hint">当前封面已生成，可在作品库和播放器中看到。</span>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </Modal>
  );
}
