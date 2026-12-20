import { useCallback, useEffect, useRef, useState } from "react";
import {
  Archive,
  Brush,
  Captions,
  Check,
  CheckCircle2,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  FolderKanban,
  GitCompare,
  Grid2X2,
  Headphones,
  ImageOff,
  Images,
  Loader2,
  Lock,
  LockOpen,
  Maximize2,
  Music,
  Play,
  Search,
  Scissors,
  Sparkles,
  Star,
  Trash2,
  UserRound,
  Wand2,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import { formatDurationMs, formatRelative, useEsc } from "../lib/hooks";
import type { Asset, AssetLineage, SubtitleTrack } from "../lib/types";
import AudioSubtitleModal from "../components/AudioSubtitleModal";
import CompareModal, { type CompareSource } from "../components/CompareModal";
import CharacterToolsModal from "../components/CharacterToolsModal";
import GridSplitModal from "../components/GridSplitModal";
import InpaintModal from "../components/InpaintModal";
import LineagePanel from "../components/LineagePanel";
import RefineModal from "../components/RefineModal";
import VersionStrip from "../components/VersionStrip";
import VideoToolsModal from "../components/VideoToolsModal";
import {
  Badge,
  Button,
  Chip,
  EmptyState,
  IconButton,
} from "../components/ui";

function hasAssetRefs(asset: Asset): boolean {
  const meta = asset.meta ?? {};
  if (typeof meta.refs === "number") return meta.refs > 0;
  if (Array.isArray(meta.refs_snapshot)) return meta.refs_snapshot.length > 0;
  return false;
}

export default function Gallery() {
  const { projects, activeProjectId, refreshProjects, toast } = useStore();
  const [kind, setKind] = useState("");
  const [favorite, setFavorite] = useState(false);
  const [adoptedOnly, setAdoptedOnly] = useState(false);
  const [lockedOnly, setLockedOnly] = useState(false);
  const [projectFilter, setProjectFilter] = useState(() => activeProjectId || "");
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [items, setItems] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [detail, setDetail] = useState<Asset | null>(null);
  const [detailLineage, setDetailLineage] = useState<AssetLineage | null>(null);
  const [lineageTick, setLineageTick] = useState(0);
  const [compare, setCompare] = useState<{
    left: CompareSource;
    right: CompareSource;
    alternatives?: CompareSource[];
    mode: "fidelity" | "selection";
  } | null>(null);
  const [comparePick, setComparePick] = useState<Asset | null>(null);
  const [inpaintAsset, setInpaintAsset] = useState<Asset | null>(null);
  const [refineAsset, setRefineAsset] = useState<Asset | null>(null);
  const [splitAsset, setSplitAsset] = useState<Asset | null>(null);
  const [characterAsset, setCharacterAsset] = useState<Asset | null>(null);
  const [videoToolsAsset, setVideoToolsAsset] = useState<Asset | null>(null);
  const [audioSubAsset, setAudioSubAsset] = useState<Asset | null>(null);
  const [detailSubtitles, setDetailSubtitles] = useState<SubtitleTrack[]>([]);

  useEffect(() => {
    if (!detail || (detail.kind !== "video" && detail.kind !== "audio")) {
      setDetailSubtitles([]);
      return;
    }
    let active = true;
    api.assets.subtitles
      .list(detail.id)
      .then((res) => {
        if (active) setDetailSubtitles(res.items);
      })
      .catch(() => {
        if (active) setDetailSubtitles([]);
      });
    return () => {
      active = false;
    };
  }, [detail?.id, detail?.kind]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query), 220);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    setSelectedIds(new Set());
  }, [kind, favorite, adoptedOnly, lockedOnly, projectFilter, debouncedQuery]);

  const toggleSelect = (asset: Asset) => {
    if (asset.locked) {
      toast("已锁定的不可变定稿不可删除，请先解锁", "info");
      return;
    }
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(asset.id)) next.delete(asset.id);
      else next.add(asset.id);
      return next;
    });
  };

  const selectableItems = items.filter((item) => !item.locked);
  const allSelected =
    selectableItems.length > 0 && selectableItems.every((item) => selectedIds.has(item.id));

  const toggleSelectAll = () => {
    if (allSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(selectableItems.map((item) => item.id)));
    }
  };

  const batchRemove = async () => {
    const ids = Array.from(selectedIds);
    if (ids.length === 0) return;
    if (!window.confirm(`确定删除已选中的 ${ids.length} 件作品？此操作会同时删除本地文件，无法撤销。`)) {
      return;
    }
    setBatchDeleting(true);
    try {
      const res = await api.assets.batchDelete(ids);
      const removed = new Set(res.deleted_ids);
      setItems((cur) => cur.filter((item) => !removed.has(item.id)));
      setTotal((cur) => Math.max(0, cur - res.deleted));
      setSelectedIds(new Set());
      if (detail && removed.has(detail.id)) setDetail(null);
      await refreshProjects();
      if (res.skipped_locked > 0) {
        toast(`已删除 ${res.deleted} 件，跳过 ${res.skipped_locked} 件已锁定定稿`, "info");
      } else {
        toast(`已删除 ${res.deleted} 件作品`, "success");
      }
      if (items.length - res.deleted <= 0) setSelectMode(false);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "批量删除失败", "error");
    } finally {
      setBatchDeleting(false);
    }
  };

  const loadReqRef = useRef(0);
  useEsc(() => setDetail(null), Boolean(detail));

  const detailIndex = detail ? items.findIndex((item) => item.id === detail.id) : -1;
  const hasPrev = detailIndex > 0;
  const hasNext = detailIndex >= 0 && detailIndex < items.length - 1;
  const goPrev = useCallback(() => {
    if (detailIndex > 0) setDetail(items[detailIndex - 1]);
  }, [detailIndex, items]);
  const goNext = useCallback(() => {
    if (detailIndex >= 0 && detailIndex < items.length - 1) setDetail(items[detailIndex + 1]);
  }, [detailIndex, items]);

  const anySubModalOpen = Boolean(
    compare || comparePick || inpaintAsset || refineAsset || splitAsset || characterAsset || videoToolsAsset || audioSubAsset,
  );
  useEffect(() => {
    if (!detail || anySubModalOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        goPrev();
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        goNext();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [detail, anySubModalOpen, goPrev, goNext]);

  const load = useCallback(
    async (nextOffset = 0) => {
      const reqId = ++loadReqRef.current;
      setLoading(true);
      try {
        const data = await api.assets.list({
          kind,
          q: debouncedQuery,
          favorite: favorite ? true : undefined,
          adopted: adoptedOnly ? true : undefined,
          locked: lockedOnly ? true : undefined,
          project_id: projectFilter || undefined,
          limit: 32,
          offset: nextOffset,
        });
        if (reqId !== loadReqRef.current) return;
        setItems((current) => (nextOffset === 0 ? data.items : [...current, ...data.items]));
        setTotal(data.total);
        setOffset(nextOffset);
      } catch (error) {
        if (reqId === loadReqRef.current) {
          toast(error instanceof ApiError ? error.message : "读取失败", "error");
        }
      } finally {
        if (reqId === loadReqRef.current) setLoading(false);
      }
    },
    [kind, debouncedQuery, favorite, adoptedOnly, lockedOnly, projectFilter, toast],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  const syncVideoMetadata = (asset: Asset, element: HTMLVideoElement) => {
    const patchBody: { width?: number; height?: number; duration_ms?: number } = {};
    if (!asset.width && element.videoWidth > 0) patchBody.width = element.videoWidth;
    if (!asset.height && element.videoHeight > 0) patchBody.height = element.videoHeight;
    if (!asset.duration_ms && Number.isFinite(element.duration) && element.duration > 0) {
      patchBody.duration_ms = Math.round(element.duration * 1000);
    }
    if (!Object.keys(patchBody).length) return;
    void api.assets
      .patch(asset.id, patchBody)
      .then((updated) => {
        setItems((current) => current.map((row) => (row.id === updated.id ? updated : row)));
        setDetail((current) => (current?.id === updated.id ? updated : current));
      })
      .catch(() => {
        /* best effort */
      });
  };

  const toggleFavorite = async (asset: Asset) => {
    const next = !asset.favorite;
    try {
      await api.assets.patch(asset.id, { favorite: next });
      setItems((current) => current.map((row) => (row.id === asset.id ? { ...row, favorite: next } : row)));
      if (detail?.id === asset.id) setDetail({ ...detail, favorite: next });
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const toggleAdopt = async (asset: Asset, addToLibrary = false) => {
    const next = addToLibrary ? true : !asset.adopted;
    try {
      const result = await api.assets.adopt(asset.id, {
        adopted: next,
        add_to_library: addToLibrary,
      });
      const updated = result.item;
      setItems((current) => {
        if (adoptedOnly && !updated.adopted) {
          return current.filter((row) => row.id !== updated.id);
        }
        return current.map((row) => (row.id === updated.id ? updated : row));
      });
      if (detail?.id === updated.id) {
        setDetail(updated);
        setLineageTick((value) => value + 1);
      }
      if (addToLibrary) {
        toast(
          result.library_created ? "已采纳定稿并加入参考库「我的作品」" : "已采纳定稿（已在参考库中）",
          "success",
        );
      } else {
        toast(next ? "已标记为采纳定稿" : "已取消采纳", "success");
      }
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "采纳操作失败", "error");
    }
  };

  const updateAssetProject = async (asset: Asset, nextProjectId: string | null, nextFolderId: string | null) => {
    try {
      const updated = await api.assets.patch(asset.id, {
        project_id: nextProjectId,
        folder_id: nextFolderId,
      });
      setItems((current) => {
        if (projectFilter === "__unassigned__" && updated.project_id) {
          return current.filter((row) => row.id !== updated.id);
        }
        if (projectFilter && projectFilter !== "__unassigned__" && updated.project_id !== projectFilter) {
          return current.filter((row) => row.id !== updated.id);
        }
        return current.map((row) => (row.id === updated.id ? updated : row));
      });
      if (detail?.id === updated.id) setDetail(updated);
      void refreshProjects();
      toast(nextProjectId ? "已更新归属项目" : "已移出项目", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "更新项目归属失败", "error");
    }
  };

  const setAsProjectCover = async (asset: Asset) => {
    if (!asset.project_id) return;
    try {
      await api.projects.patch(asset.project_id, { cover_asset_id: asset.id });
      void refreshProjects();
      toast("已设为项目封面", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "设置封面失败", "error");
    }
  };

  const toggleLock = async (asset: Asset) => {
    const next = !asset.locked;
    try {
      const updated = await api.assets.lock(asset.id, next);
      setItems((current) => {
        if (lockedOnly && !updated.locked) {
          return current.filter((row) => row.id !== updated.id);
        }
        return current.map((row) => (row.id === updated.id ? updated : row));
      });
      if (detail?.id === updated.id) setDetail(updated);
      toast(
        next ? "已锁定为不可变定稿（禁止误删与覆写）" : "已解锁该版本",
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "锁定操作失败", "error");
    }
  };

  const openAssetById = async (assetId: string) => {
    const existing = items.find((item) => item.id === assetId);
    if (existing) {
      setDetail(existing);
      return;
    }
    try {
      const fetched = await api.assets.get(assetId);
      setDetail(fetched);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "无法打开关联作品", "error");
    }
  };

  const remove = async (asset: Asset) => {
    const usedCount =
      detail?.id === asset.id ? (detailLineage?.used_by.length ?? 0) : 0;
    const childCount =
      detail?.id === asset.id ? (detailLineage?.children.length ?? 0) : 0;
    const impact =
      usedCount > 0 || childCount > 0
        ? `\n注意：仍有 ${usedCount} 件作品引用了它${childCount > 0 ? `、${childCount} 件派生作品来自它` : ""}，删除后那些作品的来源预览会显示为已移除。`
        : "";
    if (!window.confirm(`删除这张作品与本地文件？此操作不可撤销。${impact}`)) return;
    try {
      await api.assets.remove(asset.id);
      setItems((current) => current.filter((row) => row.id !== asset.id));
      setTotal((current) => Math.max(0, current - 1));
      setDetail(null);
      toast("已删除");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const reuse = async (asset: Asset, asReference: boolean) => {
    const draft = {
      prompt: asset.prompt,
      negative: asset.negative,
      model_id: asset.model_id,
      params: asset.params,
      refs: asReference ? [{ asset_id: asset.id, role: "reference", name: "上一版结果" }] : [],
    };
    window.localStorage.setItem("of.pendingDraft", JSON.stringify(draft));
    window.location.hash = "#/studio";
  };

  const addToReferences = async (asset: Asset) => {
    if (asset.kind !== "image") {
      toast("只有图片作品可以加入参考库", "error");
      return;
    }
    try {
      const result = await api.library.fromAsset(asset.id);
      toast(
        result.created ? "已加入参考库「我的作品」" : "这张作品已经在参考库里了",
        result.created ? "success" : "info",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "加入参考库失败", "error");
    }
  };

  const compareWithRefs = async (asset: Asset) => {
    try {
      const data = await api.assets.refs(asset.id);
      const refs = data.items
        .filter((item) => !item.missing)
        .map((item) => ({
          url: item.url,
          label: `参考 · ${item.name || item.role}`,
          kind: "reference" as const,
          missing: item.missing,
        }));
      if (!refs.length) {
        toast("这条作品没有可用的参考图", "error");
        return;
      }
      setCompare({
        left: { url: asset.url, label: "生成结果", kind: "generated" },
        right: refs[0],
        alternatives: refs,
        mode: "fidelity",
      });
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "读取参考图失败", "error");
    }
  };

  const markCompareA = (asset: Asset) => {
    setComparePick(asset);
    toast("已选为对比 A，去另一张作品点「与 A 对比」", "success");
  };

  const compareWithA = (asset: Asset) => {
    if (!comparePick) return;
    setCompare({
      left: { url: comparePick.url, label: "作品 A", kind: "asset" },
      right: { url: asset.url, label: "作品 B", kind: "asset" },
      mode: "selection",
    });
  };

  const upscale = async (asset: Asset) => {
    if (!window.confirm("本地放大只提升分辨率，不会补充 AI 细节。继续放大 2 倍？")) return;
    try {
      const result = await api.assets.upscale(asset.id, 2);
      toast("已生成 2x 放大版本", "success");
      await load(0);
      setDetail(result);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "放大失败", "error");
    }
  };

  return (
    <>
      <div className="filter-bar">
        <Chip
          active={!kind && !favorite && !adoptedOnly && !lockedOnly && !projectFilter}
          onClick={() => {
            setKind("");
            setFavorite(false);
            setAdoptedOnly(false);
            setLockedOnly(false);
            setProjectFilter("");
          }}
        >
          全部 <span className="faint">{total}</span>
        </Chip>
        <Chip active={kind === "image"} onClick={() => setKind(kind === "image" ? "" : "image")}>
          <Images size={12} /> 图像
        </Chip>
        <Chip active={kind === "video"} onClick={() => setKind(kind === "video" ? "" : "video")}>
          <Play size={12} /> 视频
        </Chip>
        <Chip active={kind === "audio"} onClick={() => setKind(kind === "audio" ? "" : "audio")}>
          <Music size={12} /> 音频
        </Chip>
        <Chip active={adoptedOnly} onClick={() => setAdoptedOnly((value) => !value)}>
          <CheckCircle2 size={12} /> 已采纳
        </Chip>
        <Chip active={lockedOnly} onClick={() => setLockedOnly((value) => !value)}>
          <Lock size={12} /> 已锁定
        </Chip>
        <Chip active={favorite} onClick={() => setFavorite((value) => !value)}>
          <Star size={12} /> 收藏
        </Chip>
        {projects.length > 0 && (
          <select
            className="select select-compact"
            value={projectFilter}
            onChange={(event) => setProjectFilter(event.target.value)}
            title="按项目筛选作品"
          >
            <option value="">所有项目</option>
            <option value="__unassigned__">未归类</option>
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name} ({project.asset_count})
              </option>
            ))}
          </select>
        )}
        <div className="spacer" />
        <Button
          size="sm"
          variant={selectMode ? "primary" : "soft"}
          icon={<CheckSquare size={14} />}
          onClick={() => {
            setSelectMode((prev) => {
              if (prev) setSelectedIds(new Set());
              return !prev;
            });
          }}
        >
          {selectMode ? "退出多选" : "批量选择"}
        </Button>
        <div className="search">
          <Search size={15} />
          <input
            className="input"
            placeholder="搜索提示词或标签"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      </div>

      {selectMode && (
        <div className="gallery-batch-bar">
          <span className="faint" style={{ fontSize: 12.5 }}>
            已选 <strong style={{ color: "var(--text)" }}>{selectedIds.size}</strong> 项
            {items.length > selectableItems.length
              ? `（已锁定 ${items.length - selectableItems.length} 项不可删）`
              : ""}
          </span>
          <Button size="sm" variant="ghost" onClick={toggleSelectAll} disabled={selectableItems.length === 0}>
            {allSelected ? "取消全选" : `全选当前 (${selectableItems.length})`}
          </Button>
          {selectedIds.size > 0 && (
            <Button size="sm" variant="ghost" onClick={() => setSelectedIds(new Set())}>
              清空
            </Button>
          )}
          <div className="spacer" />
          <Button
            size="sm"
            variant="danger"
            icon={<Trash2 size={14} />}
            loading={batchDeleting}
            disabled={selectedIds.size === 0}
            onClick={() => void batchRemove()}
          >
            批量删除{selectedIds.size > 0 ? ` (${selectedIds.size})` : ""}
          </Button>
        </div>
      )}

      {loading && items.length === 0 ? (
        <div className="loading-row">
          <Loader2 size={16} className="spin" /> 正在整理作品…
        </div>
      ) : items.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={<ImageOff size={20} />}
            title="还没有作品"
            description="去创作台生成第一张图，或者把已有素材上传到这里统一管理。"
            action={
              <Button variant="primary" onClick={() => (window.location.hash = "#/studio")}>
                开始创作
              </Button>
            }
          />
        </div>
      ) : (
        <div className="page-scroll">
          <div className="gallery-grid">
            {items.map((asset) => {
              const isSelected = selectedIds.has(asset.id);
              return (
              <div
                className={`asset-card ${asset.kind === "video" ? "is-video" : ""} ${selectMode ? "is-select-mode" : ""} ${isSelected ? "is-selected" : ""}`}
                key={asset.id}
                onClick={() => (selectMode ? toggleSelect(asset) : setDetail(asset))}
              >
                <div className="media">
                  {asset.kind === "audio" ? (
                    <div className="audio-tile-cover">
                      <Headphones size={28} />
                      <span>{asset.duration_ms ? formatDurationMs(asset.duration_ms) : "音频素材"}</span>
                    </div>
                  ) : (
                    <img src={asset.thumb_url} alt="" loading="lazy" />
                  )}
                  {selectMode && (
                    <span
                      className={`select-check-pill ${isSelected ? "is-checked" : ""} ${asset.locked ? "is-locked" : ""}`}
                      title={asset.locked ? "已锁定不可删" : isSelected ? "取消选中" : "选中"}
                    >
                      {isSelected ? <Check size={13} /> : asset.locked ? <Lock size={11} /> : null}
                    </span>
                  )}
                  {asset.locked ? (
                    <span className="locked-pill">
                      <Lock size={11} /> 已锁定
                    </span>
                  ) : asset.adopted ? (
                    <span className="adopted-pill">
                      <CheckCircle2 size={11} /> 已采纳
                    </span>
                  ) : null}
                </div>
                {asset.kind === "video" && (
                  <div className="tile-play">
                    <span>
                      <Play size={18} fill="currentColor" />
                    </span>
                  </div>
                )}
                <div className="asset-foot">
                  <span className="asset-prompt">{asset.prompt || "上传素材"}</span>
                  {asset.kind === "image" && (
                    <IconButton
                      label="加入参考库"
                      onClick={(event) => {
                        event.stopPropagation();
                        void addToReferences(asset);
                      }}
                    >
                      <Images size={14} />
                    </IconButton>
                  )}
                  <IconButton
                    label={asset.favorite ? "取消收藏" : "收藏"}
                    className={asset.favorite ? "is-active" : ""}
                    onClick={(event) => {
                      event.stopPropagation();
                      void toggleFavorite(asset);
                    }}
                  >
                    <Star size={14} fill={asset.favorite ? "currentColor" : "none"} />
                  </IconButton>
                  <a
                    className="icon-btn"
                    href={asset.download_url}
                    title="下载"
                    onClick={(event) => event.stopPropagation()}
                  >
                    <Download size={14} />
                  </a>
                </div>
              </div>
              );
            })}
          </div>
          {items.length < total && (
            <div style={{ display: "flex", justifyContent: "center", marginTop: 16 }}>
              <Button variant="soft" loading={loading} onClick={() => void load(offset + 32)}>
                加载更多（{items.length}/{total}）
              </Button>
            </div>
          )}
        </div>
      )}

      {detail && (
        <div
          className="lightbox"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setDetail(null);
          }}
        >
          <div
            className="lb-stage"
            onMouseDown={(event) => {
              if (event.target === event.currentTarget) setDetail(null);
            }}
          >
            <button className="icon-btn lb-close" onClick={() => setDetail(null)} title="关闭">
              <X size={18} />
            </button>
            {detailIndex >= 0 && items.length > 1 && (
              <>
                <span className="lb-counter">
                  {detailIndex + 1} / {items.length}
                </span>
                <button
                  type="button"
                  className="lb-nav prev"
                  onClick={goPrev}
                  disabled={!hasPrev}
                  title="上一张（←）"
                  aria-label="上一张"
                >
                  <ChevronLeft size={20} />
                </button>
                <button
                  type="button"
                  className="lb-nav next"
                  onClick={goNext}
                  disabled={!hasNext}
                  title="下一张（→）"
                  aria-label="下一张"
                >
                  <ChevronRight size={20} />
                </button>
              </>
            )}
            {detail.kind === "video" ? (
              <video
                key={`${detail.id}-${detailSubtitles[0]?.vtt_url ?? "none"}`}
                src={detail.url}
                controls
                autoPlay
                loop
                playsInline
                poster={detail.poster_url || detail.thumb_url}
                onLoadedMetadata={(event) => syncVideoMetadata(detail, event.currentTarget)}
              >
                {detailSubtitles[0] && (
                  <track
                    kind="subtitles"
                    src={detailSubtitles[0].vtt_url}
                    srcLang={detailSubtitles[0].language || "zh"}
                    label={detailSubtitles[0].label}
                    default
                  />
                )}
              </video>
            ) : detail.kind === "audio" ? (
              <div className="lb-audio-stage">
                <Headphones size={48} />
                <strong>{detail.prompt || "音频素材"}</strong>
                <span>{detail.duration_ms ? formatDurationMs(detail.duration_ms) : ""}</span>
                <audio src={detail.url} controls autoPlay style={{ width: "min(480px, 90%)" }} />
              </div>
            ) : (
              <img src={detail.url} alt="" />
            )}
          </div>
          <aside className="lb-side">
            <div>
              <div className="row" style={{ marginBottom: 8 }}>
                <Badge tone={detail.kind === "video" || detail.kind === "audio" ? "accent" : "neutral"}>
                  {detail.kind === "video" ? "视频" : detail.kind === "audio" ? "音频" : "图像"}
                </Badge>
                {detail.origin === "upload" && <Badge>上传</Badge>}
                {detail.origin === "url" && <Badge>远程</Badge>}
                {detail.origin === "split" && <Badge>拆分</Badge>}
                {detail.origin === "upscaled" && <Badge>放大</Badge>}
                {detail.origin === "trimmed" && <Badge>裁剪</Badge>}
                {detail.origin === "frame" && <Badge>抽帧</Badge>}
                {detail.origin === "audio" && <Badge>音轨</Badge>}
                {detail.locked && (
                  <Badge tone="warn">
                    <Lock size={11} /> 不可变定稿
                  </Badge>
                )}
                {detail.adopted && (
                  <Badge tone="ok">
                    <CheckCircle2 size={11} /> 已采纳
                  </Badge>
                )}
                {detail.favorite && <Badge tone="accent">已收藏</Badge>}
              </div>
              <div className="kv">
                <b>模型</b>
                <span>{detail.model_name || "—"}</span>
                <b>尺寸</b>
                <span>{detail.width && detail.height ? `${detail.width} × ${detail.height}` : "—"}</span>
                <b>时间</b>
                <span>{formatRelative(detail.created_at)}</span>
                <b>文件</b>
                <span>{detail.bytes ? `${(detail.bytes / 1024 / 1024).toFixed(2)} MB` : "—"}</span>
              </div>
              {projects.length > 0 && (
                <div className="lb-project-box">
                  <div className="row" style={{ gap: 6 }}>
                    <FolderKanban size={13} className="faint" />
                    <select
                      className="select select-compact"
                      style={{ flex: 1 }}
                      value={detail.project_id ?? ""}
                      onChange={(event) => {
                        const nextPid = event.target.value || null;
                        void updateAssetProject(detail, nextPid, null);
                      }}
                    >
                      <option value="">未归类</option>
                      {projects.map((project) => (
                        <option key={project.id} value={project.id}>
                          {project.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  {detail.project_id && (
                    <div className="row" style={{ gap: 6, marginTop: 6 }}>
                      <select
                        className="select select-compact"
                        style={{ flex: 1 }}
                        value={detail.folder_id ?? ""}
                        onChange={(event) =>
                          void updateAssetProject(detail, detail.project_id ?? null, event.target.value || null)
                        }
                      >
                        <option value="">项目根目录</option>
                        {(projects.find((p) => p.id === detail.project_id)?.folders ?? []).map((folder) => (
                          <option key={folder.id} value={folder.id}>
                            📁 {folder.name}
                          </option>
                        ))}
                      </select>
                      <Button size="sm" variant="ghost" onClick={() => void setAsProjectCover(detail)}>
                        设为封面
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {detail.prompt && (
              <div>
                <h3>提示词</h3>
                <div className="lb-prompt">{detail.prompt}</div>
              </div>
            )}

            {detail.negative && (
              <div>
                <h3>反向词</h3>
                <div className="lb-prompt">{detail.negative}</div>
              </div>
            )}

            <div className="lb-actions">
              <Button variant="primary" icon={<Wand2 size={15} />} onClick={() => void reuse(detail, false)}>
                复用这组参数
              </Button>
              <Button variant="soft" icon={<Copy size={15} />} onClick={() => void reuse(detail, true)}>
                作为参考继续改
              </Button>
              <Button
                variant={detail.adopted ? "ghost" : "soft"}
                icon={<CheckCircle2 size={15} />}
                onClick={() => void toggleAdopt(detail, false)}
              >
                {detail.adopted ? "取消采纳" : "采纳定稿"}
              </Button>
              {detail.kind === "image" && !detailLineage?.library_item_id && (
                <Button
                  variant="soft"
                  icon={<Images size={15} />}
                  onClick={() => void toggleAdopt(detail, true)}
                >
                  采纳并入参考库
                </Button>
              )}
              {detail.kind === "video" && (
                <Button variant="soft" icon={<Scissors size={15} />} onClick={() => setVideoToolsAsset(detail)}>
                  视频工具
                </Button>
              )}
              {(detail.kind === "video" || detail.kind === "audio") && (
                <Button variant="soft" icon={<Captions size={15} />} onClick={() => setAudioSubAsset(detail)}>
                  {detail.kind === "video" ? "音频 / 字幕" : "字幕与转写"}
                  {detailSubtitles.length > 0 ? ` (${detailSubtitles.length})` : ""}
                </Button>
              )}
              {detail.kind === "image" && (
                <Button variant="soft" icon={<Images size={15} />} onClick={() => void addToReferences(detail)}>
                  加入参考库
                </Button>
              )}
              {detail.kind === "image" && (
                <Button variant="soft" icon={<GitCompare size={15} />} onClick={() => void compareWithRefs(detail)}>
                  对比参考
                </Button>
              )}
              {detail.kind === "image" &&
                (comparePick && comparePick.id !== detail.id ? (
                  <Button variant="soft" icon={<GitCompare size={15} />} onClick={() => compareWithA(detail)}>
                    与 A 对比
                  </Button>
                ) : (
                  <Button variant="ghost" icon={<GitCompare size={15} />} onClick={() => markCompareA(detail)}>
                    设为对比 A
                  </Button>
                ))}
              {detail.kind === "image" && hasAssetRefs(detail) && (
                <a className="btn btn-ghost" href={api.assets.referenceZipUrl(detail.id)}>
                  <Archive size={15} /> 参考图 ZIP
                </a>
              )}
              {detail.kind === "image" && (
                <>
                  <Button variant="soft" icon={<Brush size={15} />} onClick={() => setInpaintAsset(detail)}>
                    局部重绘
                  </Button>
                  <Button variant="soft" icon={<Sparkles size={15} />} onClick={() => setRefineAsset(detail)}>
                    精修
                  </Button>
                  <Button variant="ghost" icon={<Maximize2 size={15} />} onClick={() => void upscale(detail)}>
                    本地放大 2x
                  </Button>
                  <Button variant="ghost" icon={<Grid2X2 size={15} />} onClick={() => setSplitAsset(detail)}>
                    宫格拆分
                  </Button>
                  <Button variant="ghost" icon={<UserRound size={15} />} onClick={() => setCharacterAsset(detail)}>
                    角色工具
                  </Button>
                </>
              )}
              <a className="btn btn-soft" href={detail.download_url}>
                <Download size={15} /> 下载原文件
              </a>
              <Button
                variant={detail.locked ? "ghost" : "soft"}
                icon={detail.locked ? <LockOpen size={15} /> : <Lock size={15} />}
                onClick={() => void toggleLock(detail)}
              >
                {detail.locked ? "解锁版本" : "锁定为不可变定稿"}
              </Button>
              <Button variant="ghost" icon={<Star size={15} />} onClick={() => void toggleFavorite(detail)}>
                {detail.favorite ? "取消收藏" : "收藏"}
              </Button>
              <Button
                variant="danger"
                icon={<Trash2 size={15} />}
                disabled={Boolean(detail.locked)}
                onClick={() => void remove(detail)}
              >
                {detail.locked ? "已锁定不可删除" : "删除"}
              </Button>
            </div>

            <VersionStrip
              assetId={detail.id}
              currentId={detail.id}
              onSelect={(item) => setDetail(item)}
              onCompare={
                detail.kind === "image"
                  ? (item) =>
                      setCompare({
                        left: { url: item.url, label: `v${item.version}`, kind: "asset" },
                        right: { url: detail.url, label: `当前 v${detail.version}`, kind: "asset" },
                        mode: "selection",
                      })
                  : undefined
              }
            />

            <LineagePanel
              assetId={detail.id}
              refreshKey={lineageTick}
              onOpenAsset={(id) => void openAssetById(id)}
              onLoaded={setDetailLineage}
            />
          </aside>
        </div>
      )}

      <CompareModal
        open={Boolean(compare)}
        onClose={() => setCompare(null)}
        left={compare?.left ?? null}
        right={compare?.right ?? null}
        alternatives={compare?.alternatives}
        initialMode={compare?.mode === "fidelity" ? "overlay" : "side"}
      />

      <InpaintModal
        open={Boolean(inpaintAsset)}
        asset={inpaintAsset}
        onClose={() => {
          setInpaintAsset(null);
          void load(0);
        }}
      />
      <RefineModal
        open={Boolean(refineAsset)}
        asset={refineAsset}
        onClose={() => {
          setRefineAsset(null);
          void load(0);
        }}
      />
      <GridSplitModal
        open={Boolean(splitAsset)}
        asset={splitAsset}
        onClose={() => setSplitAsset(null)}
        onDone={() => void load(0)}
      />
      <CharacterToolsModal
        open={Boolean(characterAsset)}
        asset={characterAsset}
        onClose={() => {
          setCharacterAsset(null);
          void load(0);
        }}
      />
      <VideoToolsModal
        open={Boolean(videoToolsAsset)}
        asset={videoToolsAsset}
        onClose={() => setVideoToolsAsset(null)}
        onChanged={(updated) => {
          void load(0);
          if (updated) {
            setVideoToolsAsset(updated);
            if (detail?.id === updated.id) setDetail(updated);
          }
        }}
      />
      <AudioSubtitleModal
        open={Boolean(audioSubAsset)}
        asset={audioSubAsset}
        onClose={() => setAudioSubAsset(null)}
        onExtracted={() => void load(0)}
        onSubtitlesChanged={(tracks) => {
          if (detail && audioSubAsset && detail.id === audioSubAsset.id) {
            setDetailSubtitles(tracks);
          }
        }}
      />
    </>
  );
}
