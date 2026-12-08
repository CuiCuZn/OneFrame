import { useEffect, useRef, useState } from "react";
import { Images, Loader2 } from "lucide-react";
import { api } from "../../lib/api";
import { useStore } from "../../lib/store";
import type { LibraryFacets, LibraryItem } from "../../lib/types";
import { EmptyState, Modal } from "../ui";

export default function RefPickerModal({
  open,
  onClose,
  onPick,
}: {
  open: boolean;
  onClose: () => void;
  onPick: (item: LibraryItem, variant?: "base" | "depth") => void;
}) {
  const { toast } = useStore();
  const [items, setItems] = useState<LibraryItem[]>([]);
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
    const timer = window.setTimeout(() => setDebouncedQuery(query), 160);
    return () => window.clearTimeout(timer);
  }, [query]);

  const tree = facets?.tree.find((entry) => entry.kind === kind);
  const level1Node = tree?.children.find((entry) => entry.value === level1);
  const level1Field = tree?.fields.level1 ?? "";
  const level2Field = tree?.fields.level2 ?? "";

  useEffect(() => {
    if (!open) return;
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
  }, [open, debouncedQuery]);

  useEffect(() => {
    if (!open) return;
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
  }, [open, kind, level1, level2, debouncedQuery, level1Field, level2Field, toast]);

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
      title="从参考库选择"
      subtitle={breadcrumb || "选中后自动带入创作台"}
      onClose={onClose}
      width={860}
    >
      <div className="picker-filter">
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
      </div>

      <div className="picker-body-wrap">
        {!initialLoaded && loading ? (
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
        {initialLoaded && loading && (
          <div className="picker-loading-badge">
            <Loader2 size={12} className="spin" />
            <span>加载中…</span>
          </div>
        )}
      </div>
    </Modal>
  );
}
