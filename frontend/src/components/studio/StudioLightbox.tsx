import {
  Archive,
  Brush,
  Check,
  CheckCircle2,
  Clipboard,
  Copy,
  Download,
  GitCompare,
  Grid2X2,
  Lock,
  LockOpen,
  Maximize2,
  Shuffle,
  Sparkles,
  Star,
  UserRound,
  Wand2,
  X,
} from "lucide-react";
import { api } from "../../lib/api";
import { formatRelative, useCopy, useEsc } from "../../lib/hooks";
import type { Asset, JobAsset } from "../../lib/types";
import LineagePanel from "../LineagePanel";
import VersionStrip from "../VersionStrip";
import { hasAssetRefs } from "./types";

export default function StudioLightbox({
  asset,
  onClose,
  onFavorite,
  onAdopt,
  onLock,
  onUseAsReference,
  onReuse,
  onCompare,
  onChangePose,
  onTool,
  onUpscale,
  onVersionSelect,
  onVersionCompare,
  onOpenAsset,
  onVideoMetadata,
}: {
  asset: JobAsset | Asset | null;
  onClose: () => void;
  onFavorite: (asset: JobAsset | Asset) => void;
  onAdopt?: (asset: JobAsset | Asset) => void;
  onLock?: (asset: JobAsset | Asset) => void;
  onUseAsReference?: (asset: JobAsset | Asset) => void;
  onReuse: (asset: JobAsset | Asset) => void;
  onCompare: (asset: JobAsset | Asset) => void;
  onChangePose: (asset: JobAsset | Asset) => void;
  onTool: (tool: "inpaint" | "refine" | "split" | "character", asset: JobAsset | Asset) => void;
  onUpscale: (asset: JobAsset | Asset) => void;
  onVersionSelect: (asset: Asset) => void;
  onVersionCompare: (asset: Asset) => void;
  onOpenAsset?: (assetId: string) => void;
  onVideoMetadata?: (asset: JobAsset | Asset, meta: { width?: number; height?: number; duration_ms?: number }) => void;
}) {
  const { copied, copy } = useCopy();
  useEsc(onClose, Boolean(asset));
  if (!asset) return null;
  const prompt = (asset as Asset).prompt;
  const negative = (asset as Asset).negative;
  const modelName = (asset as Asset).model_name;
  const createdAt = (asset as Asset).created_at;
  const posterUrl = (asset as Asset).poster_url || asset.poster_url || asset.thumb_url;
  const params = ((asset as Asset).params ?? {}) as Record<string, unknown>;
  const isFavorite = Boolean(asset.favorite);
  const isAdopted = Boolean(asset.adopted);
  const isLocked = Boolean(asset.locked);

  return (
    <div
      className="lightbox"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="lb-stage"
        onMouseDown={(event) => {
          if (event.target === event.currentTarget) onClose();
        }}
      >
        <button className="icon-btn lb-close" onClick={onClose} title="关闭">
          <X size={18} />
        </button>
        {asset.kind === "video" ? (
          <video
            src={asset.url}
            controls
            autoPlay
            loop
            playsInline
            poster={posterUrl}
            onLoadedMetadata={(event) => {
              if (!onVideoMetadata) return;
              const element = event.currentTarget;
              const patchBody: { width?: number; height?: number; duration_ms?: number } = {};
              if (!asset.width && element.videoWidth > 0) patchBody.width = element.videoWidth;
              if (!asset.height && element.videoHeight > 0) patchBody.height = element.videoHeight;
              if (!asset.duration_ms && Number.isFinite(element.duration) && element.duration > 0) {
                patchBody.duration_ms = Math.round(element.duration * 1000);
              }
              if (Object.keys(patchBody).length > 0) onVideoMetadata(asset, patchBody);
            }}
          />
        ) : asset.kind === "audio" ? (
          <div style={{ padding: 28, textAlign: "center" }}>
            <audio src={asset.url} controls autoPlay style={{ width: "min(460px, 80vw)" }} />
          </div>
        ) : (
          <img src={asset.url} alt="" />
        )}
      </div>
      <aside className="lb-side">
        <div>
          <h3>生成信息</h3>
          <div className="kv">
            <b>模型</b>
            <span>{modelName || "—"}</span>
            <b>尺寸</b>
            <span>{asset.width && asset.height ? `${asset.width} × ${asset.height}` : "—"}</span>
            <b>时间</b>
            <span>{formatRelative(createdAt ?? null)}</span>
            {params.aspect_ratio || params.resolution ? (
              <>
                <b>参数</b>
                <span>
                  {String(params.aspect_ratio ?? "")}
                  {params.aspect_ratio && params.resolution ? " · " : ""}
                  {String(params.resolution ?? "")}
                  {params.seed ? ` · seed ${params.seed}` : ""}
                </span>
              </>
            ) : null}
          </div>
        </div>
        {prompt && (
          <div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h3>提示词</h3>
              <button className="btn btn-ghost btn-sm" onClick={() => void copy(prompt)}>
                {copied ? <Check size={13} /> : <Clipboard size={13} />}
                {copied ? "已复制" : "复制"}
              </button>
            </div>
            <div className="lb-prompt">{prompt}</div>
          </div>
        )}
        {negative && (
          <div>
            <h3>反向词</h3>
            <div className="lb-prompt">{negative}</div>
          </div>
        )}
        <div className="lb-actions">
          <a className="btn btn-soft" href={`/api/assets/${asset.id}/file?dl=1`}>
            <Download size={15} /> 下载原文件
          </a>
          <button className="btn btn-ghost" onClick={() => onFavorite(asset)}>
            <Star size={15} fill={isFavorite ? "currentColor" : "none"} />
            {isFavorite ? "取消收藏" : "收藏"}
          </button>
          {onAdopt && (
            <button
              className={isAdopted ? "btn btn-ghost" : "btn btn-soft"}
              onClick={() => onAdopt(asset)}
            >
              <CheckCircle2 size={15} />
              {isAdopted ? "已采纳定稿" : "采纳定稿"}
            </button>
          )}
          {onLock && (
            <button
              className={isLocked ? "btn btn-ghost" : "btn btn-soft"}
              onClick={() => onLock(asset)}
            >
              {isLocked ? <LockOpen size={15} /> : <Lock size={15} />}
              {isLocked ? "解锁版本" : "锁定定稿"}
            </button>
          )}
          <button className="btn btn-ghost" onClick={() => onReuse(asset)}>
            <Wand2 size={15} /> 复用参数
          </button>
          {asset.kind === "image" && onUseAsReference && (
            <button className="btn btn-soft" onClick={() => onUseAsReference(asset)}>
              <Copy size={15} /> 作为参考继续创作
            </button>
          )}
          {asset.kind === "image" && (
            <button className="btn btn-ghost" onClick={() => onCompare(asset)}>
              <GitCompare size={15} /> 对比参考
            </button>
          )}
          {asset.kind === "image" && (
            <button className="btn btn-ghost" onClick={() => onChangePose(asset)}>
              <Shuffle size={15} /> 换个姿势
            </button>
          )}
          {asset.kind === "image" && hasAssetRefs(asset) && (
            <a className="btn btn-ghost" href={api.assets.referenceZipUrl(asset.id)}>
              <Archive size={15} /> 参考图 ZIP
            </a>
          )}
          {asset.kind === "image" && (
            <>
              <button className="btn btn-soft" onClick={() => onTool("inpaint", asset)}>
                <Brush size={15} /> 局部重绘
              </button>
              <button className="btn btn-soft" onClick={() => onTool("refine", asset)}>
                <Sparkles size={15} /> 精修
              </button>
              <button className="btn btn-ghost" onClick={() => onUpscale(asset)}>
                <Maximize2 size={15} /> 本地放大 2x
              </button>
              <button className="btn btn-ghost" onClick={() => onTool("split", asset)}>
                <Grid2X2 size={15} /> 宫格拆分
              </button>
              <button className="btn btn-ghost" onClick={() => onTool("character", asset)}>
                <UserRound size={15} /> 角色工具
              </button>
            </>
          )}
          {asset.kind === "image" && (
            <VersionStrip
              assetId={asset.id}
              currentId={asset.id}
              onSelect={onVersionSelect}
              onCompare={onVersionCompare}
            />
          )}
          <LineagePanel
            assetId={asset.id}
            onOpenAsset={onOpenAsset}
          />
        </div>
      </aside>
    </div>
  );
}
