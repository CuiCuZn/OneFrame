import { useEffect, useState } from "react";
import { ArrowDownRight, ArrowUpRight, CheckCircle2, GitBranch, Link2, Loader2, Music } from "lucide-react";
import { api } from "../lib/api";
import type { AssetLineage } from "../lib/types";
import { Badge } from "./ui";

const ROLE_LABELS: Record<string, string> = {
  character: "人物",
  costume: "服装",
  pose: "姿势",
  style: "风格",
  reference: "参考",
};

const TOOL_LABELS: Record<string, string> = {
  extract_costume: "服饰提取",
  refine: "精修",
  inpaint: "局部重绘",
  character: "角色设定",
  split: "宫格拆分",
  upscale: "放大",
  trim: "裁剪",
  frame: "抽帧",
  extract_audio: "提取音轨",
};

export default function LineagePanel({
  assetId,
  refreshKey = 0,
  onOpenAsset,
  onLoaded,
}: {
  assetId: string;
  refreshKey?: number;
  onOpenAsset?: (assetId: string) => void;
  onLoaded?: (lineage: AssetLineage | null) => void;
}) {
  const [data, setData] = useState<AssetLineage | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    api.assets
      .lineage(assetId)
      .then((result) => {
        if (!active) return;
        setData(result);
        onLoaded?.(result);
      })
      .catch(() => {
        if (!active) return;
        setData(null);
        onLoaded?.(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [assetId, refreshKey]);

  if (loading && !data) {
    return (
      <div className="lineage-box">
        <div className="lineage-head">
          <Link2 size={13} /> <span>来源与引用</span>
          <Loader2 size={12} className="spin" />
        </div>
      </div>
    );
  }

  if (!data) return null;
  const hasAny =
    Boolean(data.parent) ||
    data.uses.length > 0 ||
    data.used_by.length > 0 ||
    data.children.length > 0 ||
    Boolean(data.library_item_id);

  if (!hasAny) return null;

  return (
    <div className="lineage-box">
      <div className="lineage-head">
        <Link2 size={13} />
        <span>来源与引用</span>
        {data.library_item_id && (
          <span style={{ marginLeft: "auto" }}>
            <Badge tone="ok">
              <CheckCircle2 size={10} /> 已入参考库
            </Badge>
          </span>
        )}
      </div>

      {data.parent && (
        <div className="lineage-section">
          <div className="lineage-label">
            <ArrowUpRight size={12} /> 派生自原作品
          </div>
          <button
            type="button"
            className="lineage-row"
            onClick={() => onOpenAsset?.(data.parent!.id)}
          >
            <img src={data.parent.thumb_url} alt="" />
            <div className="lineage-info">
              <strong>{data.parent.prompt || data.parent.model_name || "源作品"}</strong>
              <span>
                v{data.parent.version}
                {data.parent.adopted ? " · 已采纳" : ""}
              </span>
            </div>
          </button>
        </div>
      )}

      {data.uses.length > 0 && (
        <div className="lineage-section">
          <div className="lineage-label">
            <ArrowUpRight size={12} /> 参考来源（{data.uses.length}）
          </div>
          <div className="lineage-list">
            {data.uses.map((item, index) => {
              const clickable = item.source === "asset" && !item.missing && Boolean(onOpenAsset);
              return (
                <button
                  type="button"
                  key={`${item.source}-${item.id}-${index}`}
                  className={`lineage-row ${clickable ? "" : "is-static"}`}
                  disabled={!clickable}
                  onClick={() => clickable && onOpenAsset?.(item.id)}
                >
                  {item.missing ? (
                    <div className="lineage-missing">已删</div>
                  ) : (
                    <img src={item.thumb_url || item.url} alt="" />
                  )}
                  <div className="lineage-info">
                    <strong>{item.name || (item.source === "asset" ? "作品参考" : "参考库素材")}</strong>
                    <span>
                      {ROLE_LABELS[item.role] || item.role}
                      {item.variant === "depth" ? " · 深度图" : ""}
                      {item.source === "asset" ? " · 作品" : " · 参考库"}
                      {item.adopted ? " · 已采纳" : ""}
                      {item.missing ? " · 文件已移除" : ""}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {data.used_by.length > 0 && (
        <div className="lineage-section">
          <div className="lineage-label">
            <ArrowDownRight size={12} /> 被以下作品引用（{data.used_by.length}）
          </div>
          <div className="lineage-list">
            {data.used_by.map((item) => (
              <button
                type="button"
                key={item.id}
                className="lineage-row"
                onClick={() => onOpenAsset?.(item.id)}
              >
                <img src={item.thumb_url} alt="" />
                <div className="lineage-info">
                  <strong>{item.prompt || item.model_name || "生成作品"}</strong>
                  <span>
                    用作 {ROLE_LABELS[item.role || "reference"] || item.role || "参考"}
                    {item.adopted ? " · 已采纳" : ""}
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}

      {data.children.length > 0 && (
        <div className="lineage-section">
          <div className="lineage-label">
            <GitBranch size={12} /> 派生作品（{data.children.length}）
          </div>
          <div className="lineage-list">
            {data.children.map((item) => (
              <button
                type="button"
                key={item.id}
                className="lineage-row"
                onClick={() => onOpenAsset?.(item.id)}
              >
                {item.kind === "audio" ? (
                  <div className="lineage-missing">
                    <Music size={14} />
                  </div>
                ) : (
                  <img src={item.thumb_url} alt="" />
                )}
                <div className="lineage-info">
                  <strong>{TOOL_LABELS[item.tool] || item.origin || "派生作品"}</strong>
                  <span>
                    {item.kind === "video" ? "视频" : item.kind === "audio" ? "音频" : "图像"} · v{item.version}
                    {item.adopted ? " · 已采纳" : ""}
                  </span>
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
