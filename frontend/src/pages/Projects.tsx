import { useCallback, useEffect, useRef, useState } from "react";
import {
  Archive,
  ArrowLeft,
  Captions,
  Check,
  CheckCircle2,
  CheckSquare,
  Copy,
  Download,
  Folder,
  FolderKanban,
  FolderPlus,
  Headphones,
  Image as ImageIcon,
  Images,
  Loader2,
  Lock,
  LockOpen,
  Music,
  Pencil,
  Play,
  Plus,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { formatDurationMs, formatRelative, useEsc } from "../lib/hooks";
import { useStore } from "../lib/store";
import type { Asset, Project, ProjectFolder } from "../lib/types";
import AudioSubtitleModal from "../components/AudioSubtitleModal";
import LineagePanel from "../components/LineagePanel";
import VersionStrip from "../components/VersionStrip";
import {
  Badge,
  Button,
  Chip,
  EmptyState,
  Field,
  IconButton,
  Modal,
} from "../components/ui";

export default function Projects({ onGoStudio }: { onGoStudio: () => void }) {
  const { projects, activeProjectId, setActiveProjectId, refreshProjects, toast } = useStore();
  const [statusFilter, setStatusFilter] = useState<"active" | "archived" | "all">("active");
  const [unassignedCount, setUnassignedCount] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [projectModal, setProjectModal] = useState<{ open: boolean; project?: Project }>({ open: false });

  const loadList = useCallback(async () => {
    const data = await refreshProjects();
    if (data) setUnassignedCount(data.unassigned_assets);
  }, [refreshProjects]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  const selectedProject = selectedId ? projects.find((item) => item.id === selectedId) ?? null : null;

  const visibleProjects = projects.filter((item) =>
    statusFilter === "all" ? true : item.status === statusFilter,
  );

  const startInProject = (project: Project) => {
    setActiveProjectId(project.id);
    toast(`已切换至项目「${project.name}」`, "success");
    onGoStudio();
  };

  const toggleArchive = async (project: Project) => {
    const next = project.status === "archived" ? "active" : "archived";
    try {
      await api.projects.patch(project.id, { status: next });
      await loadList();
      toast(next === "archived" ? "项目已归档" : "项目已恢复", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const removeProject = async (project: Project) => {
    if (
      !window.confirm(
        `删除项目「${project.name}」？\n项目内的文件夹会被移除，但全部 ${project.asset_count} 件作品文件会安全保留在「未归类」中，不会删除本地文件。`,
      )
    ) {
      return;
    }
    try {
      await api.projects.remove(project.id);
      if (selectedId === project.id) setSelectedId(null);
      if (activeProjectId === project.id) setActiveProjectId("");
      await loadList();
      toast("项目已删除，作品已保留在未归类中", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  if (selectedProject) {
    return (
      <>
        <ProjectWorkspace
          project={selectedProject}
          onBack={() => setSelectedId(null)}
          onStartStudio={() => startInProject(selectedProject)}
          onEditProject={() => setProjectModal({ open: true, project: selectedProject })}
          onRefreshProjects={loadList}
        />
        <ProjectFormModal
          open={projectModal.open}
          project={projectModal.project}
          onClose={() => setProjectModal({ open: false })}
          onSaved={async () => {
            setProjectModal({ open: false });
            await loadList();
          }}
        />
      </>
    );
  }

  return (
    <>
      <div className="filter-bar">
        <Chip active={statusFilter === "active"} onClick={() => setStatusFilter("active")}>
          进行中 <span className="faint">{projects.filter((p) => p.status === "active").length}</span>
        </Chip>
        <Chip active={statusFilter === "archived"} onClick={() => setStatusFilter("archived")}>
          <Archive size={12} /> 已归档{" "}
          <span className="faint">{projects.filter((p) => p.status === "archived").length}</span>
        </Chip>
        <Chip active={statusFilter === "all"} onClick={() => setStatusFilter("all")}>
          全部 <span className="faint">{projects.length}</span>
        </Chip>
        <div className="spacer" />
        {unassignedCount > 0 && (
          <span className="panel-hint">
            未归类 {unassignedCount} 件
          </span>
        )}
        <Button
          variant="primary"
          size="sm"
          icon={<Plus size={14} />}
          onClick={() => setProjectModal({ open: true })}
        >
          新建项目
        </Button>
      </div>

      {visibleProjects.length === 0 ? (
        <div className="panel">
          <EmptyState
            icon={<FolderKanban size={22} />}
            title={statusFilter === "archived" ? "没有已归档的项目" : "还没有创建项目"}
            description="新建一个项目（例如短片角色设定、服装系列、分镜素材），之后在创作台生成的结果会自动归档到该项目下。"
            action={
              statusFilter !== "archived" ? (
                <Button
                  variant="primary"
                  icon={<Plus size={15} />}
                  onClick={() => setProjectModal({ open: true })}
                >
                  新建第一个项目
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="page-scroll">
          <div className="project-grid">
            {visibleProjects.map((project) => {
              const isCurrent = activeProjectId === project.id;
              return (
                <article
                  className={`project-card ${isCurrent ? "is-current" : ""}`}
                  key={project.id}
                  onClick={() => setSelectedId(project.id)}
                >
                  <div className="project-cover">
                    {project.cover_url ? (
                      <img src={project.cover_url} alt="" loading="lazy" />
                    ) : (
                      <div className="project-cover-empty">
                        <FolderKanban size={28} />
                      </div>
                    )}
                    <div className="project-cover-badges">
                      {isCurrent && <Badge tone="accent">当前创作项目</Badge>}
                      {project.status === "archived" && <Badge tone="warn">已归档</Badge>}
                    </div>
                  </div>
                  <div className="project-body">
                    <div className="project-title-row">
                      <strong>{project.name}</strong>
                      <span className="faint" style={{ fontSize: 11 }}>
                        {formatRelative(project.updated_at)}
                      </span>
                    </div>
                    <p className="project-desc">{project.description || "暂无简介"}</p>
                    <div className="project-stats">
                      <span>{project.asset_count} 作品</span>
                      <span>·</span>
                      <span>{project.adopted_count} 已采纳</span>
                      <span>·</span>
                      <span>{project.folder_count} 文件夹</span>
                      <span>·</span>
                      <span>{project.job_count} 任务</span>
                    </div>
                  </div>
                  <div className="project-foot" onClick={(event) => event.stopPropagation()}>
                    <Button
                      size="sm"
                      variant="soft"
                      icon={<Sparkles size={13} />}
                      onClick={() => startInProject(project)}
                    >
                      在此创作
                    </Button>
                    <span className="spacer" />
                    <IconButton label="编辑项目" onClick={() => setProjectModal({ open: true, project })}>
                      <Pencil size={14} />
                    </IconButton>
                    <IconButton
                      label={project.status === "archived" ? "恢复项目" : "归档项目"}
                      onClick={() => void toggleArchive(project)}
                    >
                      <Archive size={14} />
                    </IconButton>
                    <IconButton label="删除项目" onClick={() => void removeProject(project)}>
                      <Trash2 size={14} />
                    </IconButton>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      )}

      <ProjectFormModal
        open={projectModal.open}
        project={projectModal.project}
        onClose={() => setProjectModal({ open: false })}
        onSaved={async (created) => {
          setProjectModal({ open: false });
          await loadList();
          if (created && !projectModal.project) {
            setSelectedId(created.id);
          }
        }}
      />
    </>
  );
}

function ProjectWorkspace({
  project,
  onBack,
  onStartStudio,
  onEditProject,
  onRefreshProjects,
}: {
  project: Project;
  onBack: () => void;
  onStartStudio: () => void;
  onEditProject: () => void;
  onRefreshProjects: () => Promise<void>;
}) {
  const { toast } = useStore();
  const [folders, setFolders] = useState<ProjectFolder[]>(project.folders ?? []);
  const [folderFilter, setFolderFilter] = useState<string>(""); // "" = all, "__root__" = root, or folder_id
  const [kind, setKind] = useState("");
  const [adoptedOnly, setAdoptedOnly] = useState(false);
  const [items, setItems] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [detail, setDetail] = useState<Asset | null>(null);
  const [audioSubAsset, setAudioSubAsset] = useState<Asset | null>(null);
  const [newFolderName, setNewFolderName] = useState("");
  const [folderBusy, setFolderBusy] = useState(false);
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const uploadInput = useRef<HTMLInputElement>(null);

  const loadDetail = useCallback(async () => {
    try {
      const fresh = await api.projects.get(project.id);
      setFolders(fresh.folders ?? []);
    } catch {
      /* ignore */
    }
  }, [project.id]);

  const assetReqRef = useRef(0);
  const [offset, setOffset] = useState(0);

  useEsc(() => setDetail(null), Boolean(detail));

  const loadAssets = useCallback(
    async (nextOffset = 0) => {
      const reqId = ++assetReqRef.current;
      setLoading(true);
      try {
        const data = await api.assets.list({
          project_id: project.id,
          folder_id: folderFilter || undefined,
          kind: kind || undefined,
          adopted: adoptedOnly ? true : undefined,
          limit: 60,
          offset: nextOffset,
        });
        if (reqId !== assetReqRef.current) return;
        setItems((current) => (nextOffset === 0 ? data.items : [...current, ...data.items]));
        setTotal(data.total);
        setOffset(nextOffset);
      } catch (error) {
        if (reqId === assetReqRef.current) {
          toast(error instanceof ApiError ? error.message : "读取项目作品失败", "error");
        }
      } finally {
        if (reqId === assetReqRef.current) setLoading(false);
      }
    },
    [project.id, folderFilter, kind, adoptedOnly, toast],
  );

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  useEffect(() => {
    void loadAssets(0);
  }, [loadAssets]);

  const createFolder = async () => {
    const trimmed = newFolderName.trim();
    if (!trimmed) return;
    setFolderBusy(true);
    try {
      const created = await api.projects.createFolder(project.id, { name: trimmed });
      setNewFolderName("");
      await Promise.all([loadDetail(), onRefreshProjects()]);
      setFolderFilter(created.id);
      toast(`已创建文件夹「${created.name}」`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "创建文件夹失败", "error");
    } finally {
      setFolderBusy(false);
    }
  };

  const renameFolder = async (folder: ProjectFolder) => {
    const next = window.prompt("重命名文件夹", folder.name);
    if (!next || !next.trim() || next.trim() === folder.name) return;
    try {
      await api.projects.patchFolder(project.id, folder.id, { name: next.trim() });
      await Promise.all([loadDetail(), onRefreshProjects()]);
      toast("已重命名", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "重命名失败", "error");
    }
  };

  const removeFolder = async (folder: ProjectFolder) => {
    if (!window.confirm(`删除文件夹「${folder.name}」？其中的作品会回到项目根目录，不会删除文件。`)) {
      return;
    }
    try {
      await api.projects.removeFolder(project.id, folder.id);
      if (folderFilter === folder.id) setFolderFilter("");
      await Promise.all([loadDetail(), loadAssets(), onRefreshProjects()]);
      toast("文件夹已删除", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除失败", "error");
    }
  };

  const handleUpload = async (files: FileList | null) => {
    if (!files?.length) return;
    setUploading(true);
    try {
      const targetFolder = folderFilter && folderFilter !== "__root__" ? folderFilter : null;
      const result = await api.assets.upload(Array.from(files), {
        project_id: project.id,
        folder_id: targetFolder,
      });
      toast(`已上传 ${result.items.length} 个素材到本项目`, "success");
      await Promise.all([loadAssets(), loadDetail(), onRefreshProjects()]);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "上传失败", "error");
    } finally {
      setUploading(false);
      if (uploadInput.current) uploadInput.current.value = "";
    }
  };

  const toggleSelect = (assetId: string) => {
    setSelectedIds((current) =>
      current.includes(assetId) ? current.filter((id) => id !== assetId) : [...current, assetId],
    );
  };

  const batchAssign = async (targetProjectId: string | null, targetFolderId: string | null) => {
    if (!selectedIds.length) return;
    try {
      const res = await api.assets.assign({
        asset_ids: selectedIds,
        project_id: targetProjectId,
        folder_id: targetFolderId,
      });
      setSelectedIds([]);
      setSelectMode(false);
      await Promise.all([loadAssets(), loadDetail(), onRefreshProjects()]);
      toast(
        targetProjectId
          ? `已移动 ${res.updated} 件作品`
          : `已将 ${res.updated} 件作品移出项目`,
        "success",
      );
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "批量整理失败", "error");
    }
  };

  const setProjectCover = async (asset: Asset) => {
    try {
      await api.projects.patch(project.id, { cover_asset_id: asset.id });
      await onRefreshProjects();
      toast("已设为项目封面", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "设置封面失败", "error");
    }
  };

  const setFolderCover = async (asset: Asset, folderId: string) => {
    try {
      await api.projects.patchFolder(project.id, folderId, { cover_asset_id: asset.id });
      await loadDetail();
      toast("已设为文件夹封面", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "设置封面失败", "error");
    }
  };

  const moveSingle = async (asset: Asset, nextProjectId: string | null, nextFolderId: string | null) => {
    try {
      const updated = await api.assets.patch(asset.id, {
        project_id: nextProjectId,
        folder_id: nextFolderId,
      });
      if (!nextProjectId) {
        setDetail(null);
      } else {
        setDetail(updated);
      }
      await Promise.all([loadAssets(), loadDetail(), onRefreshProjects()]);
      toast(nextProjectId ? "已更新文件夹" : "已移出项目", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const toggleAdopt = async (asset: Asset) => {
    try {
      const res = await api.assets.adopt(asset.id, { adopted: !asset.adopted, add_to_library: false });
      setItems((current) => current.map((row) => (row.id === res.item.id ? res.item : row)));
      if (detail?.id === res.item.id) setDetail(res.item);
      await onRefreshProjects();
      toast(res.item.adopted ? "已采纳定稿" : "已取消采纳", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "操作失败", "error");
    }
  };

  const toggleLock = async (asset: Asset) => {
    try {
      const updated = await api.assets.lock(asset.id, !asset.locked);
      setItems((current) => current.map((row) => (row.id === updated.id ? updated : row)));
      if (detail?.id === updated.id) setDetail(updated);
      toast(updated.locked ? "已锁定为不可变定稿" : "已解锁版本", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "锁定失败", "error");
    }
  };

  const reuseToStudio = (asset: Asset, asRef: boolean) => {
    const draft = {
      prompt: asset.prompt,
      negative: asset.negative,
      model_id: asset.model_id,
      params: asset.params,
      refs: asRef ? [{ asset_id: asset.id, role: "reference", name: "项目参考" }] : [],
    };
    window.localStorage.setItem("of.pendingDraft", JSON.stringify(draft));
    onStartStudio();
  };

  const activeFolderObj = folders.find((f) => f.id === folderFilter) ?? null;

  return (
    <>
      <div className="page-toolbar">
        <div className="page-toolbar-left">
          <Button variant="ghost" size="sm" icon={<ArrowLeft size={14} />} onClick={onBack}>
            返回列表
          </Button>
          <span className="page-toolbar-sep" />
          <h2 className="page-toolbar-title">{project.name}</h2>
          {project.description && (
            <span className="page-toolbar-meta" title={project.description}>
              {project.description}
            </span>
          )}
        </div>
        <div className="page-toolbar-right">
          <Button variant="ghost" size="sm" icon={<Pencil size={14} />} onClick={onEditProject}>
            编辑
          </Button>
          <a className="btn btn-ghost btn-sm" href={api.projects.exportBundleUrl(project.id)}>
            <Archive size={14} /> 离线打包
          </a>
          <Button
            variant="soft"
            size="sm"
            icon={<Upload size={14} />}
            loading={uploading}
            onClick={() => uploadInput.current?.click()}
          >
            上传素材
          </Button>
          <input
            ref={uploadInput}
            type="file"
            accept="image/*,video/*,audio/*"
            multiple
            hidden
            onChange={(event) => void handleUpload(event.target.files)}
          />
          <Button variant="primary" size="sm" icon={<Sparkles size={14} />} onClick={onStartStudio}>
            在此创作
          </Button>
        </div>
      </div>

      <div className="project-workspace">
        <aside className="project-folders-pane panel">
          <div className="section-bar" style={{ marginBottom: 10 }}>
            <strong style={{ fontSize: 12.5 }}>文件夹</strong>
            <span className="faint" style={{ fontSize: 11 }}>{folders.length} 个</span>
          </div>

          <div className="folder-list">
            <button
              type="button"
              className={`folder-item ${folderFilter === "" ? "is-active" : ""}`}
              onClick={() => setFolderFilter("")}
            >
              <FolderKanban size={15} />
              <span className="folder-name">全部作品</span>
              <span className="folder-count">{project.asset_count}</span>
            </button>

            <button
              type="button"
              className={`folder-item ${folderFilter === "__root__" ? "is-active" : ""}`}
              onClick={() => setFolderFilter("__root__")}
            >
              <Folder size={15} />
              <span className="folder-name">未分文件夹</span>
            </button>

            {folders.map((folder) => (
              <div
                key={folder.id}
                className={`folder-item ${folderFilter === folder.id ? "is-active" : ""}`}
                onClick={() => setFolderFilter(folder.id)}
              >
                {folder.cover_url ? (
                  <img className="folder-thumb" src={folder.cover_url} alt="" />
                ) : (
                  <Folder size={15} />
                )}
                <span className="folder-name">{folder.name}</span>
                <span className="folder-count">{folder.asset_count}</span>
                <span className="folder-actions" onClick={(event) => event.stopPropagation()}>
                  <button
                    type="button"
                    className="folder-mini-btn"
                    title="重命名"
                    onClick={() => void renameFolder(folder)}
                  >
                    <Pencil size={11} />
                  </button>
                  <button
                    type="button"
                    className="folder-mini-btn"
                    title="删除文件夹"
                    onClick={() => void removeFolder(folder)}
                  >
                    <Trash2 size={11} />
                  </button>
                </span>
              </div>
            ))}
          </div>

          <div className="folder-create">
            <input
              className="input"
              placeholder="新建文件夹名称…"
              value={newFolderName}
              onChange={(event) => setNewFolderName(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") void createFolder();
              }}
            />
            <Button
              size="sm"
              variant="soft"
              icon={<FolderPlus size={14} />}
              loading={folderBusy}
              disabled={!newFolderName.trim()}
              onClick={() => void createFolder()}
            >
              添加
            </Button>
          </div>
        </aside>

        <section className="project-content">
          <div className="filter-bar">
            <Chip active={!kind && !adoptedOnly} onClick={() => { setKind(""); setAdoptedOnly(false); }}>
              {activeFolderObj ? activeFolderObj.name : folderFilter === "__root__" ? "未分文件夹" : "全部"}{" "}
              <span className="faint">{total}</span>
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
            <div className="spacer" />
            <Button
              size="sm"
              variant={selectMode ? "primary" : "ghost"}
              icon={<CheckSquare size={14} />}
              onClick={() => {
                setSelectMode((value) => !value);
                setSelectedIds([]);
              }}
            >
              {selectMode ? `已选 ${selectedIds.length}` : "批量整理"}
            </Button>
          </div>

          {selectMode && selectedIds.length > 0 && (
            <div className="batch-bar">
              <span>已选择 {selectedIds.length} 件作品</span>
              <select
                className="select select-compact"
                defaultValue=""
                onChange={(event) => {
                  const val = event.target.value;
                  if (!val) return;
                  void batchAssign(project.id, val === "__root__" ? null : val);
                  event.target.value = "";
                }}
              >
                <option value="">移动到文件夹…</option>
                <option value="__root__">项目根目录（未分文件夹）</option>
                {folders.map((folder) => (
                  <option key={folder.id} value={folder.id}>
                    📁 {folder.name}
                  </option>
                ))}
              </select>
              <Button size="sm" variant="ghost" onClick={() => void batchAssign(null, null)}>
                移出本项目
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setSelectedIds([])}>
                清空选择
              </Button>
            </div>
          )}

          {loading && items.length === 0 ? (
            <div className="loading-row">
              <Loader2 size={16} className="spin" /> 正在读取项目作品…
            </div>
          ) : items.length === 0 ? (
            <div className="panel">
              <EmptyState
                icon={<ImageIcon size={20} />}
                title="这里还没有作品"
                description="点击右上角「在此创作」生成的内容会自动归属到这里，也可以上传素材或在作品库中将已有作品归入本项目。"
                action={
                  <Button variant="primary" icon={<Sparkles size={15} />} onClick={onStartStudio}>
                    去创作台生成
                  </Button>
                }
              />
            </div>
          ) : (
            <>
              <div className="gallery-grid">
              {items.map((asset) => {
                const picked = selectedIds.includes(asset.id);
                const folderName = folders.find((f) => f.id === asset.folder_id)?.name;
                return (
                  <div
                    key={asset.id}
                    className={`asset-card ${asset.kind === "video" ? "is-video" : ""} ${picked ? "is-selected" : ""}`}
                    onClick={() => (selectMode ? toggleSelect(asset.id) : setDetail(asset))}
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
                      {asset.locked ? (
                        <span className="locked-pill">
                          <Lock size={11} /> 已锁定
                        </span>
                      ) : asset.adopted ? (
                        <span className="adopted-pill">
                          <CheckCircle2 size={11} /> 已采纳
                        </span>
                      ) : null}
                      {selectMode && (
                        <span className={`select-pill ${picked ? "is-checked" : ""}`}>
                          {picked ? <Check size={12} /> : null}
                        </span>
                      )}
                    </div>
                    {asset.kind === "video" && (
                      <div className="tile-play">
                        <span>
                          <Play size={18} fill="currentColor" />
                        </span>
                      </div>
                    )}
                    <div className="asset-foot">
                      <span className="asset-prompt">
                        {folderName ? `[${folderName}] ` : ""}
                        {asset.prompt || "上传素材"}
                      </span>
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
              <div style={{ display: "flex", justifyContent: "center", marginTop: 18 }}>
                <Button variant="soft" loading={loading} onClick={() => void loadAssets(offset + 60)}>
                  加载更多（{items.length}/{total}）
                </Button>
              </div>
            )}
            </>
          )}
        </section>
      </div>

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
            {detail.kind === "video" ? (
              <video
                src={detail.url}
                controls
                autoPlay
                loop
                playsInline
                poster={detail.poster_url || detail.thumb_url}
              />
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
                {detail.adopted && (
                  <Badge tone="ok">
                    <CheckCircle2 size={11} /> 已采纳
                  </Badge>
                )}
              </div>
              <div className="kv">
                <b>模型</b>
                <span>{detail.model_name || "—"}</span>
                <b>尺寸</b>
                <span>{detail.width && detail.height ? `${detail.width} × ${detail.height}` : "—"}</span>
                <b>时间</b>
                <span>{formatRelative(detail.created_at)}</span>
              </div>
              <div className="lb-project-box">
                <div className="row" style={{ gap: 6 }}>
                  <Folder size={13} className="faint" />
                  <select
                    className="select select-compact"
                    style={{ flex: 1 }}
                    value={detail.folder_id ?? ""}
                    onChange={(event) =>
                      void moveSingle(detail, project.id, event.target.value || null)
                    }
                  >
                    <option value="">项目根目录</option>
                    {folders.map((folder) => (
                      <option key={folder.id} value={folder.id}>
                        📁 {folder.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="row" style={{ gap: 6, marginTop: 6 }}>
                  <Button size="sm" variant="ghost" onClick={() => void setProjectCover(detail)}>
                    设为项目封面
                  </Button>
                  {detail.folder_id && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void setFolderCover(detail, detail.folder_id!)}
                    >
                      设为文件夹封面
                    </Button>
                  )}
                </div>
              </div>
            </div>

            {detail.prompt && (
              <div>
                <h3>提示词</h3>
                <div className="lb-prompt">{detail.prompt}</div>
              </div>
            )}

            <div className="lb-actions">
              <Button variant="primary" icon={<Wand2 size={15} />} onClick={() => reuseToStudio(detail, false)}>
                复用参数创作
              </Button>
              {detail.kind === "image" && (
                <Button variant="soft" icon={<Copy size={15} />} onClick={() => reuseToStudio(detail, true)}>
                  作为参考继续改
                </Button>
              )}
              {(detail.kind === "video" || detail.kind === "audio") && (
                <Button variant="soft" icon={<Captions size={15} />} onClick={() => setAudioSubAsset(detail)}>
                  {detail.kind === "video" ? "音频 / 字幕" : "字幕与转写"}
                </Button>
              )}
              <Button
                variant={detail.adopted ? "ghost" : "soft"}
                icon={<CheckCircle2 size={15} />}
                onClick={() => void toggleAdopt(detail)}
              >
                {detail.adopted ? "取消采纳" : "采纳定稿"}
              </Button>
              <Button
                variant={detail.locked ? "ghost" : "soft"}
                icon={detail.locked ? <LockOpen size={15} /> : <Lock size={15} />}
                onClick={() => void toggleLock(detail)}
              >
                {detail.locked ? "解锁版本" : "锁定为不可变定稿"}
              </Button>
              <Button variant="ghost" onClick={() => void moveSingle(detail, null, null)}>
                移出本项目
              </Button>
              <a className="btn btn-soft" href={detail.download_url}>
                <Download size={15} /> 下载原文件
              </a>
            </div>

            <VersionStrip
              assetId={detail.id}
              currentId={detail.id}
              onSelect={(item) => setDetail(item)}
            />
            <LineagePanel
              assetId={detail.id}
              onOpenAsset={(id) => {
                void api.assets
                  .get(id)
                  .then((fetched) => setDetail(fetched))
                  .catch(() => toast("无法打开关联作品", "error"));
              }}
            />
          </aside>
        </div>
      )}

      <AudioSubtitleModal
        open={Boolean(audioSubAsset)}
        asset={audioSubAsset}
        onClose={() => setAudioSubAsset(null)}
        onExtracted={() => {
          void loadAssets();
          void onRefreshProjects();
        }}
      />
    </>
  );
}

function ProjectFormModal({
  open,
  project,
  onClose,
  onSaved,
}: {
  open: boolean;
  project?: Project;
  onClose: () => void;
  onSaved: (created?: Project) => Promise<void>;
}) {
  const { toast } = useStore();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(project?.name ?? "");
    setDescription(project?.description ?? "");
  }, [open, project]);

  const save = async () => {
    if (!name.trim()) {
      toast("请填写项目名称", "error");
      return;
    }
    setSaving(true);
    try {
      let created: Project | undefined;
      if (project) {
        await api.projects.patch(project.id, {
          name: name.trim(),
          description: description.trim(),
        });
        toast("项目已更新", "success");
      } else {
        created = await api.projects.create({
          name: name.trim(),
          description: description.trim(),
        });
        toast(`已创建项目「${created.name}」`, "success");
      }
      await onSaved(created);
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={project ? "编辑项目" : "新建项目"}
      subtitle="按项目组织素材、任务与文件夹，后续生成和后期派生都会自动归类"
      onClose={onClose}
      width={500}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button variant="primary" loading={saving} onClick={() => void save()}>
            {project ? "保存" : "创建"}
          </Button>
        </>
      }
    >
      <Field label="项目名称">
        <input
          className="input"
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="例如：霓虹侦探短片 / 夏季服装企划"
          autoFocus
        />
      </Field>
      <Field label="项目简介（可选）">
        <textarea
          className="textarea"
          rows={3}
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          placeholder="世界观、美术风格、交付目标等备忘"
        />
      </Field>
    </Modal>
  );
}
