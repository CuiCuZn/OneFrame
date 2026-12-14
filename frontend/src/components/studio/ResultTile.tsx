import { Clapperboard, Download, Expand, Headphones, Star } from "lucide-react";
import { formatDurationMs } from "../../lib/hooks";
import type { JobAsset } from "../../lib/types";

export default function ResultTile({
  asset,
  onOpen,
  onFavorite,
}: {
  asset: JobAsset;
  onOpen: () => void;
  onFavorite: () => void;
}) {
  return (
    <div className={`tile ${asset.kind === "video" ? "is-video" : ""}`} onClick={onOpen}>
      {asset.kind === "audio" ? (
        <div className="audio-tile-cover" style={{ width: "100%", height: "100%", minHeight: 160 }}>
          <Headphones size={26} />
          <span>{asset.duration_ms ? formatDurationMs(asset.duration_ms) : "配音音频"}</span>
        </div>
      ) : (
        <img src={asset.thumb_url} alt="" loading="lazy" />
      )}
      {asset.kind === "video" && (
        <div className="tile-play">
          <span>
            <Clapperboard size={18} />
          </span>
        </div>
      )}
      <div className="tile-overlay">
        <div className="tile-actions">
          <button
            className="tile-action"
            title={asset.favorite ? "取消收藏" : "收藏"}
            onClick={(event) => {
              event.stopPropagation();
              onFavorite();
            }}
          >
            <Star size={14} fill={asset.favorite ? "currentColor" : "none"} />
          </button>
          <a
            className="tile-action"
            title="下载"
            href={`/api/assets/${asset.id}/file?dl=1`}
            onClick={(event) => event.stopPropagation()}
          >
            <Download size={14} />
          </a>
          <button
            className="tile-action"
            title="查看"
            onClick={(event) => {
              event.stopPropagation();
              onOpen();
            }}
          >
            <Expand size={14} />
          </button>
        </div>
        <span className="tile-caption">
          {asset.width && asset.height ? `${asset.width} × ${asset.height}` : ""}
        </span>
      </div>
    </div>
  );
}
