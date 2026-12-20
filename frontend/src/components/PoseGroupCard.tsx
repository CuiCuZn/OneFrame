import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, Bookmark, Layers, PersonStanding, Plus } from "lucide-react";
import type { LibraryItem } from "../lib/types";

const GENDER_LABEL: Record<string, string> = {
  female: "女性",
  male: "男性",
  couple: "双人",
};

function cleanPoseTitle(title: string, angleLabel: string): string {
  const raw = (title || "").trim();
  if (!raw) return "未命名姿势";
  const angle = (angleLabel || "").trim();
  if (!angle) return raw;
  for (const sep of [" · ", "・", " - ", " / ", " "]) {
    const suffix = `${sep}${angle}`;
    if (raw.endsWith(suffix) && raw.length > suffix.length) {
      return raw.slice(0, -suffix.length).trim();
    }
  }
  return raw;
}

function buildPoseTags(item: LibraryItem): string[] {
  const tags: string[] = [];
  const push = (val: unknown) => {
    const text = typeof val === "string" ? val.trim() : "";
    if (!text || tags.includes(text)) return;
    tags.push(text);
  };

  const metaTags = Array.isArray(item.meta?.tags) ? item.meta.tags : [];
  if (metaTags.length > 0) {
    for (const tag of metaTags) push(tag);
  } else {
    const composition = item.facets?.["构图"]?.[0] || item.meta?.series;
    if (typeof composition === "string" && composition.trim()) {
      push(composition.trim());
    }
    const genderText = item.gender ? GENDER_LABEL[item.gender] : "";
    if (genderText && !tags.some((t) => t.includes(genderText))) {
      push(genderText);
    }
    if (item.has_depth) {
      push("含深度图");
    }
  }
  return tags.slice(0, 3);
}

export interface PoseGroupCardProps {
  item: LibraryItem;
  onOpenDetail: (activeItem: LibraryItem, variants: LibraryItem[], showDepth: boolean) => void;
  onToggleFavorite: (activeItem: LibraryItem) => void;
  onUse: (activeItem: LibraryItem, role: string, variant: "base" | "depth") => void;
}

export default function PoseGroupCard({
  item,
  onOpenDetail,
  onToggleFavorite,
  onUse,
}: PoseGroupCardProps) {
  const variants = useMemo(
    () => (item.variants && item.variants.length > 0 ? item.variants : [item]),
    [item],
  );

  const [activeId, setActiveId] = useState(item.id);
  const [showDepth, setShowDepth] = useState(false);

  // Sync active angle when backend picks a new representative (e.g. facet 角度: 侧面 changed).
  useEffect(() => {
    setActiveId(item.id);
  }, [item.id]);

  const active = useMemo(
    () => variants.find((variant) => variant.id === activeId) ?? variants[0] ?? item,
    [variants, activeId, item],
  );

  useEffect(() => {
    if (showDepth && !active.has_depth) setShowDepth(false);
  }, [showDepth, active.has_depth]);

  const baseTitle = cleanPoseTitle(active.title, active.variant_label);
  const categoryLabel =
    active.facets?.["姿势分类"]?.[0] || active.category || "姿势";
  const code =
    typeof active.meta?.code === "string" && active.meta.code.trim()
      ? active.meta.code.trim()
      : "";
  const tags = useMemo(() => buildPoseTags(active), [active]);

  const activeDepthAvailable = Boolean(active.has_depth && active.depth_thumb_url);
  const previewSrc =
    showDepth && activeDepthAvailable && active.depth_thumb_url
      ? active.depth_thumb_url
      : active.thumb_url;
  const activeAngleText = active.variant_label || "默认视角";

  return (
    <article
      className={`pose-card ${showDepth && activeDepthAvailable ? "is-depth" : ""}`}
      onClick={() => onOpenDetail(active, variants, showDepth && activeDepthAvailable)}
    >
      <div className="pose-stage">
        <div className="pose-stage-top">
          <span className="pose-kind-tag">
            <PersonStanding size={12} />
            <span>POSE</span>
          </span>
          <div className="pose-stage-actions">
            {activeDepthAvailable && (
              <button
                type="button"
                className={`pose-depth-toggle ${showDepth ? "is-on" : ""}`}
                onClick={(event) => {
                  event.stopPropagation();
                  setShowDepth((current) => !current);
                }}
                title={showDepth ? "切回白模预览" : "切换为深度图预览"}
              >
                <Layers size={11} />
                <span>{showDepth ? "深度" : "白模"}</span>
              </button>
            )}
            <button
              type="button"
              className={`pose-fav-btn ${active.favorite ? "is-on" : ""}`}
              onClick={(event) => {
                event.stopPropagation();
                onToggleFavorite(active);
              }}
              title={active.favorite ? `取消收藏「${activeAngleText}」` : `收藏「${activeAngleText}」`}
              aria-label={active.favorite ? "取消收藏" : "收藏"}
            >
              <Bookmark size={14} fill={active.favorite ? "currentColor" : "none"} />
            </button>
          </div>
        </div>

        <div className="pose-preview-box">
          <img
            className="pose-preview-img"
            src={previewSrc}
            alt={`${baseTitle} ${active.variant_label || ""}`.trim()}
            loading="lazy"
          />
          <button
            type="button"
            className="pose-open-fab"
            onClick={(event) => {
              event.stopPropagation();
              onOpenDetail(active, variants, showDepth && activeDepthAvailable);
            }}
            title="查看大图与详情"
            aria-label="查看大图与详情"
          >
            <ArrowUpRight size={15} />
          </button>
        </div>

        {variants.length > 1 && (
          <div
            className="pose-angle-dock"
            role="tablist"
            aria-label="切换姿势方位视角"
            style={{ ["--angle-cols" as string]: Math.min(variants.length, 5) }}
            onClick={(event) => event.stopPropagation()}
          >
            {variants.map((variant) => {
              const isActive = variant.id === active.id;
              const vThumb =
                showDepth && variant.depth_thumb_url ? variant.depth_thumb_url : variant.thumb_url;
              const vLabel = variant.variant_label || "视角";
              return (
                <button
                  key={variant.id}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  className={`pose-angle-btn ${isActive ? "is-active" : ""}`}
                  onClick={(event) => {
                    event.stopPropagation();
                    setActiveId(variant.id);
                    if (showDepth && !variant.has_depth) setShowDepth(false);
                  }}
                  title={`切换到「${vLabel}」`}
                >
                  <span className="pose-angle-thumb">
                    <img src={vThumb} alt={vLabel} loading="lazy" />
                    {Boolean(variant.favorite) && <i className="pose-angle-fav-dot" />}
                  </span>
                  <span className="pose-angle-label">{vLabel}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="pose-meta">
        <div className="pose-meta-head">
          <span className="pose-cat" title={active.category_path || categoryLabel}>
            {categoryLabel}
          </span>
          {code && <span className="pose-code mono">{code}</span>}
        </div>
        <h3 className="pose-title" title={baseTitle}>
          {baseTitle}
        </h3>
        {tags.length > 0 && (
          <div className="pose-tags">
            {tags.map((tag) => (
              <span className="pose-tag" key={tag}>
                {tag}
              </span>
            ))}
          </div>
        )}
        <div className="pose-foot">
          <span className="pose-active-angle">
            {activeAngleText}
            {showDepth && activeDepthAvailable ? " · 深度图" : ""}
            {variants.length > 1 && (
              <em className="pose-angle-count"> · {variants.length}视角</em>
            )}
          </span>
          <button
            type="button"
            className="pose-add-btn"
            onClick={(event) => {
              event.stopPropagation();
              onUse(active, "pose", showDepth && active.depth_url ? "depth" : "base");
            }}
            title={`将「${activeAngleText}」${showDepth && activeDepthAvailable ? "深度图" : ""}作为姿势参考带入创作台`}
            aria-label={`将${activeAngleText}作为姿势参考`}
          >
            <Plus size={14} />
          </button>
        </div>
      </div>
    </article>
  );
}
