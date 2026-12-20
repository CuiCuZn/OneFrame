import { useEffect, useRef, useState } from "react";
import { Images, Loader2, Sparkles } from "lucide-react";
import { api } from "../../lib/api";
import { useStore } from "../../lib/store";
import type { Asset, LibraryFacets, LibraryItem } from "../../lib/types";
import { EmptyState, Modal } from "../ui";

export default function RefPickerModal({
  open,
  initialSource = "library",
  onClose,
  onPick,
  onPickAsset,
}: {
  open: boolean;
  initialSource?: "library" | "assets";
  onClose: () => void;
  onPick: (item: LibraryItem, variant?: "base" | "depth") => void;
  onPickAsset?: (asset: Asset) => void;
}) {
  const { activeProjectId, toast } = useStore();
  const [source, setSource] = useState<"library" | "assets">(initialSource);
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [assetItems, setAssetItems] = useState<Asset[]>([]);
  const [assetScope, setAssetScope] = useState<"project" | "all">(activeProjectId ? "project" : "all");
  const [assetFav, setAssetFav] = useState(false);
  const [assetAdopted, setAssetAdopted] = useState(false);
  const [assetsLoaded, setAssetsLoaded] = useState(false);
  const [facets, setFacets] = useState<LibraryFacets | null>(null);
  const [kind, setKind] = useState("");
  const [level1, setLevel1] = useState("");
  const [level2, setLevel2] = useState("");
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [initialLoaded, setInitialLoaded] = useState(false);
  const gridRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setSource(onPickAsset ? initialSource : "library");
    setAssetScope(activeProjectId ? "project" : "all");
  }, [open, initialSource, activeProjectId, onPickAsset]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query), 160);
    return () => window.clearTimeout(timer);
  }, [query]);

  const tree = facets?.tree.find((entry) => entry.kind === kind);
  const level1Node = tree?.children.find((entry) => entry.value === level1);
  const level1Field = tree?.fields.level1 ?? "";
  const level2Field = tree?.fields.level2 ?? "";

  useEffect(() => {
    if (!open || source !== "library") return;
    let alive = true;
    api.library
      .facets({ q: debouncedQuery })
      .then((data) => {
        if (alive) setFacets(data);
      })
      .catch(() => {
        /* the grid still works without facets */
      });
    return () => {
      alive = false;
    };
  }, [open, source, debouncedQuery]);

  useEffect(() => {
    if (!open || source !== "library") return;
    const filters: string[] = [];
    if (level1Field && level1) filters.push(`${level1Field}:${level1}`);
    if (level2Field && level2) filters.push(`${level2Field}:${level2}`);
    let alive = true;
    setLoading(true);
    api.library
      .list({ kind, q: debouncedQuery, facets: filters, limit: 60 })
      .then((data) => {
        if (alive) {
          setItems(data.items);
          setInitialLoaded(true);
        }
      })
      .catch(() => toast("参考库读取失败", "error"))
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, source, kind, level1, level2, debouncedQuery, level1Field, level2Field, toast]);

  useEffect(() => {
    if (!open || source !== "assets" || !onPickAsset) return;
    let alive = true;
    setLoading(true);
    api.assets
      .list({
        kind: "image",
        project_id: assetScope === "project" && activeProjectId ? activeProjectId : undefined,
        favorite: assetFav ? true : undefined,
        adopted: assetAdopted ? true : undefined,
        q: debouncedQuery,
        limit: 60,
      })
      .then((data) => {
        if (alive) {
          setAssetItems(data.items);
          setAssetsLoaded(true);
        }
      })
      .catch(() => toast("作品库读取失败", "error"))
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, source, assetScope, activeProjectId, assetFav, assetAdopted, debouncedQuery, onPickAsset, toast]);

  const pickKind = (value: string) => {
    setKind(value);
    setLevel1("");
    setLevel2("");
    if (gridRef.current) gridRef.current.scrollTop = 0;
  };

  const breadcrumb = [tree?.label, level1, level2].filter(Boolean).join(" · ");

  return (
    <Modal
      open={open}
      title={source === "assets" ? "从已生成作品选择参考图" : "从参考库选择"}
      subtitle={
        source === "assets"
          ? "直接复用作品库中的角色定妆图、场景图或任意生成结果"
          : breadcrumb || "选中后自动带入创作台"
      }
      onClose={onClose}
      width={860}
    >
      <div className="picker-filter">
        {onPickAsset && (
          <div className="picker-filter-row" style={{ marginBottom: 4 }}>
            <span className="facet-label">来源</span>
            <div className="facet-values">
              <button
                type="button"
                className={`chip ${source === "library" ? "is-active" : ""}`}
                onClick={() => setSource("library")}
              >
                <Images size={12} /> 参考库
              </button>
              <button
                type="button"
                className={`chip ${source === "assets" ? "is-active" : ""}`}
                onClick={() => setSource("assets")}
              >
                <Sparkles size={12} /> 已生成作品
              </button>
            </div>
          </div>
        )}

        {source === "library" ? (
          <>
            <div className="picker-filter-row picker-filter-row-top">
              <span className="facet-label">类型</span>
              <div className="facet-values">
                <button className={`chip ${!kind ? "is-active" : ""}`} onClick={() => pickKind("")}>
                  全部 {facets ? <span className="faint">{facets.total}</span> : null}
                </button>
                {(facets?.tree ?? []).map((entry) => (
                  <button
                    key={entry.kind}
                    className={`chip ${kind === entry.kind ? "is-active" : ""}`}
                    onClick={() => pickKind(entry.kind)}
                  >
                    {entry.label} <span className="faint">{entry.count}</span>
                  </button>
                ))}
              </div>
              <div className="picker-search-wrap">
                <input
                  className="input picker-search-input"
                  placeholder="搜索素材"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </div>
            </div>

            {tree && (
              <div className="picker-filter-row">
                <span className="facet-label">{level1Field}</span>
                <div className="facet-values">
                  {tree.children.map((entry) => (
                    <button
                      key={entry.value}
                      className={`chip ${level1 === entry.value ? "is-active" : ""}`}
                      onClick={() => {
                        setLevel1(level1 === entry.value ? "" : entry.value);
                        setLevel2("");
                        if (gridRef.current) gridRef.current.scrollTop = 0;
                      }}
                    >
                      {entry.value} <span className="faint">{entry.count}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {level1Node && level1Node.children.length > 0 && (
              <div className="picker-filter-row">
                <span className="facet-label">{level2Field}</span>
                <div className="facet-values">
                  {level1Node.children.map((entry) => (
                    <button
                      key={entry.value}
                      className={`chip ${level2 === entry.value ? "is-active" : ""}`}
                      onClick={() => {
                        setLevel2(level2 === entry.value ? "" : entry.value);
                        if (gridRef.current) gridRef.current.scrollTop = 0;
                      }}
                    >
                      {entry.value} <span className="faint">{entry.count}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </>
        ) : (
          <div className="picker-filter-row picker-filter-row-top">
            <span className="facet-label">筛选</span>
            <div className="facet-values">
              {activeProjectId && (
                <button
                  type="button"
                  className={`chip ${assetScope === "project" ? "is-active" : ""}`}
                  onClick={() => setAssetScope("project")}
                >
                  当前项目
                </button>
              )}
              <button
                type="button"
                className={`chip ${assetScope === "all" ? "is-active" : ""}`}
                onClick={() => setAssetScope("all")}
              >
                全部作品
              </button>
              <button
                type="button"
                className={`chip ${assetAdopted ? "is-active" : ""}`}
                onClick={() => setAssetAdopted((v) => !v)}
              >
                已采纳
              </button>
              <button
                type="button"
                className={`chip ${assetFav ? "is-active" : ""}`}
                onClick={() => setAssetFav((v) => !v)}
              >
                收藏
              </button>
            </div>
            <div className="picker-search-wrap">
              <input
                className="input picker-search-input"
                placeholder="搜索提示词或标签"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
          </div>
        )}
      </div>

      <div className="picker-body-wrap">
        {source === "assets" ? (
          !assetsLoaded && loading ? (
            <div className="loading-row picker-loading-placeholder">
              <Loader2 size={16} className="spin" /> 正在读取作品库…
            </div>
          ) : assetItems.length === 0 ? (
            <EmptyState
              compact
              icon={<Sparkles size={18} />}
              title="没有匹配的已生成图片"
              description="试试切换「全部作品」或清空搜索词。"
            />
          ) : (
            <div ref={gridRef} className={`picker-grid ${loading ? "is-loading" : ""}`}>
              {assetItems.map((asset) => (
                <div className="picker-item-wrap" key={asset.id}>
                  <button className="picker-item" onClick={() => onPickAsset?.(asset)}>
                    <img src={asset.thumb_url || asset.url} alt="" loading="lazy" />
                    <span>{asset.prompt?.slice(0, 24) || "已生成图片"}</span>
                  </button>
                </div>
              ))}
            </div>
          )
        ) : !initialLoaded && loading ? (
          <div className="loading-row picker-loading-placeholder">
            <Loader2 size={16} className="spin" /> 正在读取素材库…
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            compact
            icon={<Images size={18} />}
            title="没有匹配的素材"
            description="换个分类或关键词；也可以去「参考库」导入本地文件夹。"
          />
        ) : (
          <div ref={gridRef} className={`picker-grid ${loading ? "is-loading" : ""}`}>
            {items.map((item) => (
              <div className="picker-item-wrap" key={item.id}>
                <button className="picker-item" onClick={() => onPick(item)}>
                  <img src={item.thumb_url} alt="" loading="lazy" />
                  {Boolean(item.has_depth) && <span className="picker-depth-badge">深度</span>}
                  <span>{item.title || item.category_path || item.category}</span>
                </button>
                {Boolean(item.has_depth) && (
                  <button
                    type="button"
                    className="picker-depth-use"
                    title="以深度图作为参考"
                    onClick={() => onPick(item, "depth")}
                  >
                    用深度图
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
        {(source === "assets" ? assetsLoaded : initialLoaded) && loading && (
          <div className="picker-loading-badge">
            <Loader2 size={12} className="spin" />
            <span>加载中…</span>
          </div>
        )}
      </div>
    </Modal>
  );
}
