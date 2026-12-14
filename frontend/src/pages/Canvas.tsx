import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  FileText,
  Film,
  Image as ImageIcon,
  Link2,
  Loader2,
  Pencil,
  Play,
  Plus,
  Save,
  Sparkles,
  StickyNote,
  Trash2,
  Workflow,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useInterval } from "../lib/hooks";
import { useStore } from "../lib/store";
import type { Asset, CameraMovePreset, CanvasBoard, CanvasEdge, CanvasNode, CanvasNodeType } from "../lib/types";
import { Badge, Button, EmptyState, Field, IconButton, Modal } from "../components/ui";

const NODE_W = 246;
const NODE_H = 156;

const TYPE_META: Record<CanvasNodeType, { label: string; icon: typeof Sparkles }> = {
  note: { label: "灵感便签", icon: StickyNote },
  prompt: { label: "提示词", icon: FileText },
  asset: { label: "参考素材", icon: ImageIcon },
  generate: { label: "生成执行", icon: Sparkles },
};

export default function CanvasPage({ onGoProjects }: { onGoProjects: () => void }) {
  const { projects, activeProjectId, setActiveProjectId, models, refreshActiveJobs, toast } = useStore();
  const resolvedProjectId = useMemo(() => {
    if (activeProjectId && projects.some((p) => p.id === activeProjectId)) return activeProjectId;
    return projects.find((p) => p.status === "active")?.id ?? projects[0]?.id ?? "";
  }, [activeProjectId, projects]);

  const [list, setList] = useState<CanvasBoard[]>([]);
  const [activeId, setActiveId] = useState("");
  const [board, setBoard] = useState<CanvasBoard | null>(null);
  const [nodes, setNodes] = useState<CanvasNode[]>([]);
  const [edges, setEdges] = useState<CanvasEdge[]>([]);
  const [zoom, setZoom] = useState(1);
  const [dirty, setDirty] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [connectFrom, setConnectFrom] = useState<string | null>(null);
  const [assetPickNodeId, setAssetPickNodeId] = useState<string | null>(null);
  const [projectAssets, setProjectAssets] = useState<Asset[]>([]);
  const [runningJobs, setRunningJobs] = useState<Record<string, string>>({});
  const [cameraPresets, setCameraPresets] = useState<CameraMovePreset[]>([]);
  const [extractingNodeId, setExtractingNodeId] = useState<string | null>(null);
  const [nameModal, setNameModal] = useState<{ open: boolean; mode: "create" | "rename"; value: string }>({
    open: false,
    mode: "create",
    value: "",
  });
  const [nameBusy, setNameBusy] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const dragRef = useRef<{ nodeId: string; startX: number; startY: number; origX: number; origY: number } | null>(null);
  const availableModels = useMemo(() => models.filter((m) => m.available && m.modality !== "audio"), [models]);

  useEffect(() => {
    api.cameraPresets().then((res) => setCameraPresets(res.camera_presets)).catch(() => {});
  }, []);

  const loadAll = useCallback(
    async (preferId?: string, silent = false) => {
      if (!resolvedProjectId) {
        setList([]);
        setBoard(null);
        setNodes([]);
        setEdges([]);
        return;
      }
      if (!silent) setLoading(true);
      try {
        const [cRes, aRes] = await Promise.all([
          api.canvases.list(resolvedProjectId),
          api.assets.list({ project_id: resolvedProjectId, limit: 80 }),
        ]);
        setList(cRes.items);
        setProjectAssets(aRes.items.filter((a) => a.kind !== "audio"));
        const nextId =
          (preferId !== undefined
            ? preferId && cRes.items.some((i) => i.id === preferId)
              ? preferId
              : cRes.items[0]?.id
            : activeId && cRes.items.some((i) => i.id === activeId)
              ? activeId
              : cRes.items[0]?.id) ?? "";
        setActiveId(nextId);
        if (nextId) {
          const detail = await api.canvases.get(resolvedProjectId, nextId);
          setBoard(detail);
          setNodes(detail.nodes);
          setEdges(detail.edges);
          setZoom(Number(detail.viewport?.zoom || 1));
          setDirty(false);
        } else {
          setBoard(null);
          setNodes([]);
          setEdges([]);
        }
      } catch (error) {
        if (!silent) toast(error instanceof ApiError ? error.message : "读取画布失败", "error");
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [resolvedProjectId, activeId, toast],
  );

  useEffect(() => {
    void loadAll();
  }, [resolvedProjectId]);

  // Poll running canvas node jobs without clobbering unsaved canvas edits
  const hasRunning = Object.keys(runningJobs).length > 0;
  const pollBusyRef = useRef(false);
  useInterval(
    () => {
      if (pollBusyRef.current) return;
      void (async () => {
        const entries = Object.entries(runningJobs);
        if (!entries.length) return;
        pollBusyRef.current = true;
        try {
          const finishedNodeIds: string[] = [];
          const finishedAssets: Record<string, string> = {};
          for (const [nodeId, jobId] of entries) {
            try {
              const job = await api.jobs.get(jobId);
              if (["succeeded", "failed", "canceled", "uncertain"].includes(job.status)) {
                finishedNodeIds.push(nodeId);
                if (job.status === "succeeded") {
                  const firstAsset = job.assets?.[0]?.id;
                  if (firstAsset) finishedAssets[nodeId] = firstAsset;
                  toast("画布节点生成完成，结果已回显", "success");
                } else if (job.status === "failed") {
                  toast(`节点执行失败：${job.error || "未知错误"}`, "error");
                }
              }
            } catch {
              finishedNodeIds.push(nodeId);
            }
          }
          if (finishedNodeIds.length) {
            setRunningJobs((current) => {
              const updated = { ...current };
              for (const nodeId of finishedNodeIds) delete updated[nodeId];
              return updated;
            });
            if (resolvedProjectId && activeId) {
              try {
                const detail = await api.canvases.get(resolvedProjectId, activeId);
                setBoard((current) =>
                  current
                    ? { ...current, asset_map: { ...current.asset_map, ...detail.asset_map } }
                    : detail,
                );
                const serverOutputs = new Map<string, string>();
                for (const sn of detail.nodes) {
                  const out = sn.data?.output_asset_id;
                  if (typeof out === "string" && out) serverOutputs.set(sn.id, out);
                }
                for (const [nid, aid] of Object.entries(finishedAssets)) {
                  serverOutputs.set(nid, aid);
                }
                if (serverOutputs.size > 0) {
                  setNodes((current) =>
                    current.map((n) => {
                      const outId = serverOutputs.get(n.id);
                      if (!outId || !finishedNodeIds.includes(n.id)) return n;
                      return { ...n, data: { ...n.data, output_asset_id: outId } };
                    }),
                  );
                }
              } catch {
                /* keep local state */
              }
            }
            void refreshActiveJobs();
          }
        } finally {
          pollBusyRef.current = false;
        }
      })();
    },
    hasRunning ? 2000 : null,
  );

  const assetMap = useMemo(() => {
    const map: Record<string, { url: string; thumb_url: string; kind: string }> = {};
    if (board?.asset_map) {
      for (const [k, v] of Object.entries(board.asset_map)) {
        map[k] = { url: v.url, thumb_url: v.thumb_url, kind: v.kind };
      }
    }
    for (const a of projectAssets) {
      map[a.id] = { url: a.url, thumb_url: a.thumb_url, kind: a.kind };
    }
    return map;
  }, [board, projectAssets]);

  const openCreateCanvas = () => {
    if (!resolvedProjectId) return;
    setNameModal({ open: true, mode: "create", value: `创意画布 ${list.length + 1}` });
  };

  const openRenameCanvas = () => {
    if (!board) return;
    setNameModal({ open: true, mode: "rename", value: board.name });
  };

  const submitCanvasName = async () => {
    if (!resolvedProjectId) return;
    const trimmed = nameModal.value.trim();
    if (!trimmed) {
      toast("请输入画布名称", "error");
      return;
    }
    setNameBusy(true);
    try {
      if (nameModal.mode === "create") {
        const created = await api.canvases.create(resolvedProjectId, { name: trimmed });
        setNameModal((cur) => ({ ...cur, open: false }));
        await loadAll(created.id);
        toast(`已创建画布「${created.name}」`, "success");
      } else if (board) {
        const updated = await api.canvases.update(resolvedProjectId, board.id, { name: trimmed });
        setBoard(updated);
        setList((cur) => cur.map((item) => (item.id === updated.id ? { ...item, name: updated.name } : item)));
        setNameModal((cur) => ({ ...cur, open: false }));
        toast(`画布已重命名为「${updated.name}」`, "success");
      }
    } catch (error) {
      toast(error instanceof ApiError ? error.message : nameModal.mode === "create" ? "创建画布失败" : "重命名画布失败", "error");
    } finally {
      setNameBusy(false);
    }
  };

  const confirmDeleteCanvas = async () => {
    if (!resolvedProjectId || !board) return;
    setDeleting(true);
    try {
      const removedName = board.name;
      const fallbackId = list.find((item) => item.id !== board.id)?.id ?? "";
      await api.canvases.remove(resolvedProjectId, board.id);
      setDeleteOpen(false);
      setConnectFrom(null);
      await loadAll(fallbackId);
      toast(`已删除画布「${removedName}」`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "删除画布失败", "error");
    } finally {
      setDeleting(false);
    }
  };

  const saveCanvas = async () => {
    if (!resolvedProjectId || !board) return;
    setSaving(true);
    try {
      const updated = await api.canvases.update(resolvedProjectId, board.id, {
        nodes,
        edges,
        viewport: { x: 0, y: 0, zoom },
      });
      setBoard(updated);
      setDirty(false);
      toast("画布已保存", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "保存失败", "error");
    } finally {
      setSaving(false);
    }
  };

  const addNode = (type: CanvasNodeType) => {
    const idx = nodes.length;
    const id = `n_${type}_${Math.random().toString(36).slice(2, 8)}`;
    const defaultData: Record<string, unknown> =
      type === "generate"
        ? {
            model_id: availableModels[0]?.id ?? "",
            prompt: "",
            aspect_ratio: "16:9",
            resolution: "1K",
          }
        : type === "asset"
          ? { asset_id: "" }
          : { text: "" };
    const node: CanvasNode = {
      id,
      type,
      title: `${TYPE_META[type].label} ${idx + 1}`,
      x: 70 + (idx % 4) * 280,
      y: 70 + Math.floor(idx / 4) * 210,
      data: defaultData,
    };
    setNodes((current) => [...current, node]);
    setDirty(true);
  };

  const updateNodeData = (nodeId: string, patch: Record<string, unknown>) => {
    setNodes((current) =>
      current.map((n) => (n.id === nodeId ? { ...n, data: { ...n.data, ...patch } } : n)),
    );
    setDirty(true);
  };

  const removeNode = (nodeId: string) => {
    setNodes((current) => current.filter((n) => n.id !== nodeId));
    setEdges((current) => current.filter((e) => e.source !== nodeId && e.target !== nodeId));
    if (connectFrom === nodeId) setConnectFrom(null);
    setDirty(true);
  };

  const handleConnectClick = (nodeId: string) => {
    if (!connectFrom) {
      setConnectFrom(nodeId);
      toast("已选起点，请点击目标节点的连线按钮", "info");
      return;
    }
    if (connectFrom === nodeId) {
      setConnectFrom(null);
      return;
    }
    const exists = edges.some((e) => e.source === connectFrom && e.target === nodeId);
    if (!exists) {
      setEdges((current) => [
        ...current,
        { id: `e_${Math.random().toString(36).slice(2, 8)}`, source: connectFrom, target: nodeId },
      ]);
      setDirty(true);
      toast("已连接节点依赖", "success");
    }
    setConnectFrom(null);
  };

  const runNode = async (node: CanvasNode) => {
    if (!resolvedProjectId || !board) return;
    const modelId = String(node.data.model_id || availableModels[0]?.id || "");
    if (!modelId) {
      toast("请先为生成节点选择一个可用模型", "error");
      return;
    }
    try {
      if (dirty) {
        await api.canvases.update(resolvedProjectId, board.id, {
          nodes,
          edges,
          viewport: { x: 0, y: 0, zoom },
        });
        setDirty(false);
      }
      const res = await api.canvases.runNode(resolvedProjectId, board.id, node.id, {
        model_id: modelId,
        aspect_ratio: String(node.data.aspect_ratio || "16:9"),
        resolution: String(node.data.resolution || "1K"),
        camera_preset: String(node.data.camera_preset || ""),
      });
      setRunningJobs((current) => ({ ...current, [node.id]: res.job_id }));
      void refreshActiveJobs();
      toast(`已汇聚上游依赖（参考 ${res.ref_count} 张）并提交生成`, "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "运行节点失败", "error");
    }
  };

  const extractLastFrame = async (node: CanvasNode) => {
    if (!resolvedProjectId || !board) return;
    setExtractingNodeId(node.id);
    try {
      if (dirty) {
        await api.canvases.update(resolvedProjectId, board.id, {
          nodes,
          edges,
          viewport: { x: 0, y: 0, zoom },
        });
        setDirty(false);
      }
      const res = await api.canvases.extractLastFrame(resolvedProjectId, board.id, node.id);
      setBoard(res.canvas);
      setNodes(res.canvas.nodes);
      setEdges(res.canvas.edges);
      setDirty(false);
      toast("已抽取视频尾帧并追加到右侧参考节点，可直接连线继续生成！", "success");
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "提取尾帧失败", "error");
    } finally {
      setExtractingNodeId(null);
    }
  };

  // Dragging handlers
  const onPointerDownNode = (node: CanvasNode, event: React.PointerEvent) => {
    if ((event.target as HTMLElement).closest("input,textarea,select,button")) return;
    dragRef.current = {
      nodeId: node.id,
      startX: event.clientX,
      startY: event.clientY,
      origX: node.x,
      origY: node.y,
    };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
  };

  const onPointerMoveNode = (event: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;
    const dx = (event.clientX - drag.startX) / zoom;
    const dy = (event.clientY - drag.startY) / zoom;
    setNodes((current) =>
      current.map((n) =>
        n.id === drag.nodeId
          ? { ...n, x: Math.max(0, Math.round(drag.origX + dx)), y: Math.max(0, Math.round(drag.origY + dy)) }
          : n,
      ),
    );
    setDirty(true);
  };

  const onPointerUpNode = () => {
    dragRef.current = null;
  };

  if (projects.length === 0) {
    return (
      <div className="panel">
        <EmptyState
          icon={<Workflow size={22} />}
          title="先创建一个项目"
          description="自由画布归属于项目下管理，请先创建项目。"
          action={
            <Button variant="primary" icon={<Plus size={15} />} onClick={onGoProjects}>
              前往新建项目
            </Button>
          }
        />
      </div>
    );
  }

  return (
    <>
      <div className="page-toolbar">
        <div className="page-toolbar-left">
          <select
            className="select select-compact"
            value={resolvedProjectId}
            onChange={(event) => setActiveProjectId(event.target.value)}
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                项目：{p.name}
              </option>
            ))}
          </select>
          {list.length > 0 && (
            <>
              <select
                className="select select-compact"
                value={activeId}
                onChange={(event) => void loadAll(event.target.value)}
              >
                {list.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              {board && (
                <>
                  <IconButton label="重命名当前画布" onClick={openRenameCanvas}>
                    <Pencil size={14} />
                  </IconButton>
                  <Button
                    variant="danger"
                    size="sm"
                    icon={<Trash2 size={14} />}
                    onClick={() => setDeleteOpen(true)}
                  >
                    删除画布
                  </Button>
                </>
              )}
            </>
          )}
        </div>
        <div className="page-toolbar-right">
          <a className="btn btn-ghost btn-sm" href={api.projects.exportBundleUrl(resolvedProjectId)}>
            <Archive size={14} /> 离线打包 ZIP
          </a>
          <Button variant="primary" size="sm" icon={<Plus size={14} />} onClick={openCreateCanvas}>
            新建画布
          </Button>
        </div>
      </div>

      {loading && !board ? (
        <div className="loading-row">
          <Loader2 size={16} className="spin" /> 正在打开画布…
        </div>
      ) : !board ? (
        <div className="panel">
          <EmptyState
            icon={<Workflow size={22} />}
            title="该项目还没有创意画布"
            description="创建一张自由画布，把提示词节点和素材节点连线到生成节点，探索多分支视觉方案。"
            action={
              <Button variant="primary" icon={<Plus size={15} />} onClick={openCreateCanvas}>
                新建第一张画布
              </Button>
            }
          />
        </div>
      ) : (
        <div className="canvas-shell panel">
          <div className="canvas-toolbar">
            <Button size="sm" variant="soft" icon={<FileText size={13} />} onClick={() => addNode("prompt")}>
              + 提示词
            </Button>
            <Button size="sm" variant="soft" icon={<ImageIcon size={13} />} onClick={() => addNode("asset")}>
              + 参考素材
            </Button>
            <Button size="sm" variant="soft" icon={<Sparkles size={13} />} onClick={() => addNode("generate")}>
              + 生成节点
            </Button>
            <Button size="sm" variant="ghost" icon={<StickyNote size={13} />} onClick={() => addNode("note")}>
              + 便签
            </Button>
            {connectFrom && (
              <Badge tone="accent">
                连线中：请点目标节点连线图标（<button type="button" style={{ background: "none", border: 0, color: "inherit", cursor: "pointer", textDecoration: "underline" }} onClick={() => setConnectFrom(null)}>取消</button>）
              </Badge>
            )}
            <span className="spacer" />
            <Button size="sm" variant="ghost" icon={<ZoomOut size={13} />} onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.1).toFixed(1))))}>
              {Math.round(zoom * 100)}%
            </Button>
            <Button size="sm" variant="ghost" icon={<ZoomIn size={13} />} onClick={() => setZoom((z) => Math.min(1.5, Number((z + 0.1).toFixed(1))))}>
              放大
            </Button>
            {dirty && <Badge tone="warn">未保存</Badge>}
            <Button size="sm" variant="primary" icon={<Save size={13} />} loading={saving} onClick={() => void saveCanvas()}>
              保存画布
            </Button>
          </div>

          <div className="canvas-viewport">
            <div
              className="canvas-stage"
              style={{ transform: `scale(${zoom})`, transformOrigin: "0 0" }}
            >
              <svg className="canvas-svg" width="2400" height="1600">
                {edges.map((edge) => {
                  const src = nodes.find((n) => n.id === edge.source);
                  const dst = nodes.find((n) => n.id === edge.target);
                  if (!src || !dst) return null;
                  const x1 = src.x + NODE_W;
                  const y1 = src.y + NODE_H / 2;
                  const x2 = dst.x;
                  const y2 = dst.y + NODE_H / 2;
                  const dx = Math.max(60, Math.abs(x2 - x1) * 0.5);
                  const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
                  return (
                    <g key={edge.id} className="canvas-edge-group">
                      <title>点击断开这条依赖连线</title>
                      <path
                        d={d}
                        className="canvas-edge-path"
                        onClick={() => {
                          if (window.confirm("断开这条依赖连线？")) {
                            setEdges((cur) => cur.filter((item) => item.id !== edge.id));
                            setDirty(true);
                          }
                        }}
                      />
                    </g>
                  );
                })}
              </svg>

              {nodes.map((node) => {
                const Meta = TYPE_META[node.type] ?? TYPE_META.note;
                const Icon = Meta.icon;
                const isRunning = Boolean(runningJobs[node.id]);
                const assetId = String(node.data.asset_id || node.data.output_asset_id || "");
                const preview = assetId ? assetMap[assetId] : null;
                return (
                  <div
                    key={node.id}
                    className={`canvas-node canvas-node-${node.type} ${connectFrom === node.id ? "is-connecting" : ""}`}
                    style={{ left: node.x, top: node.y, width: NODE_W }}
                    onPointerDown={(e) => onPointerDownNode(node, e)}
                    onPointerMove={onPointerMoveNode}
                    onPointerUp={onPointerUpNode}
                    onPointerCancel={onPointerUpNode}
                  >
                    <div className="canvas-node-head">
                      <Icon size={13} />
                      <input
                        className="canvas-node-title"
                        value={node.title}
                        onChange={(e) => {
                          const val = e.target.value;
                          setNodes((cur) => cur.map((n) => (n.id === node.id ? { ...n, title: val } : n)));
                          setDirty(true);
                        }}
                      />
                      <button
                        type="button"
                        className="folder-mini-btn"
                        title={connectFrom ? "连接到此节点" : "从此节点拉出连线"}
                        onClick={() => handleConnectClick(node.id)}
                      >
                        <Link2 size={12} />
                      </button>
                      <button
                        type="button"
                        className="folder-mini-btn"
                        title="删除节点"
                        onClick={() => removeNode(node.id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>

                    <div className="canvas-node-body">
                      {(node.type === "prompt" || node.type === "note") && (
                        <textarea
                          className="textarea"
                          rows={3}
                          style={{ fontSize: 11.5 }}
                          value={String(node.data.text || "")}
                          onChange={(e) => updateNodeData(node.id, { text: e.target.value })}
                          placeholder={node.type === "prompt" ? "输入可复用的提示词片段…" : "写下创意灵感…"}
                        />
                      )}

                      {node.type === "asset" && (
                        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                          {preview ? (
                            preview.kind === "video" ? (
                              <video src={preview.url} poster={preview.thumb_url} controls muted playsInline className="canvas-node-img" />
                            ) : (
                              <img src={preview.thumb_url} alt="" className="canvas-node-img" />
                            )
                          ) : (
                            <div className="canvas-node-img-empty">未绑定图片</div>
                          )}
                          <select
                            className="select select-compact"
                            style={{ width: "100%" }}
                            value={String(node.data.ref_role || "reference")}
                            onChange={(e) => updateNodeData(node.id, { ref_role: e.target.value })}
                            title="参考图在下游节点中的角色"
                          >
                            <option value="reference">角色：参考图</option>
                            <option value="first_frame">角色：视频首帧</option>
                            <option value="last_frame">角色：视频尾帧</option>
                          </select>
                          <div className="row" style={{ gap: 6 }}>
                            <Button size="sm" variant="soft" onClick={() => setAssetPickNodeId(node.id)}>
                              {preview ? "更换素材" : "选择素材"}
                            </Button>
                            {preview?.kind === "video" && (
                              <Button
                                size="sm"
                                variant="ghost"
                                icon={<Film size={12} />}
                                loading={extractingNodeId === node.id}
                                onClick={() => void extractLastFrame(node)}
                              >
                                抽尾帧
                              </Button>
                            )}
                          </div>
                        </div>
                      )}

                      {node.type === "generate" && (
                        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                          {preview &&
                            (preview.kind === "video" ? (
                              <video src={preview.url} poster={preview.thumb_url} controls muted playsInline className="canvas-node-img" />
                            ) : (
                              <img src={preview.thumb_url} alt="" className="canvas-node-img" />
                            ))}
                          <select
                            className="select select-compact"
                            style={{ width: "100%" }}
                            value={String(node.data.model_id || availableModels[0]?.id || "")}
                            onChange={(e) => updateNodeData(node.id, { model_id: e.target.value })}
                          >
                            {availableModels.length === 0 && <option value="">无可用模型</option>}
                            {availableModels.map((m) => (
                              <option key={m.id} value={m.id}>
                                {m.name} ({m.modality === "video" ? "视频" : "图像"})
                              </option>
                            ))}
                          </select>
                          {cameraPresets.length > 0 && (
                            <select
                              className="select select-compact"
                              style={{ width: "100%" }}
                              value={String(node.data.camera_preset || "")}
                              onChange={(e) => updateNodeData(node.id, { camera_preset: e.target.value })}
                              title="影视运镜预设（可选）"
                            >
                              <option value="">运镜预设：不指定</option>
                              {cameraPresets.map((cp) => (
                                <option key={cp.id} value={cp.id}>
                                  运镜：{cp.name}
                                </option>
                              ))}
                            </select>
                          )}
                          <input
                            className="input"
                            style={{ height: 28, fontSize: 11.5 }}
                            value={String(node.data.prompt || "")}
                            onChange={(e) => updateNodeData(node.id, { prompt: e.target.value })}
                            placeholder="补充提示词（支持 @图N[节点名]）"
                          />
                          <div className="row" style={{ gap: 6 }}>
                            <Button
                              size="sm"
                              variant="primary"
                              icon={<Play size={12} />}
                              loading={isRunning}
                              onClick={() => void runNode(node)}
                            >
                              {isRunning ? "执行中…" : "运行节点"}
                            </Button>
                            {preview?.kind === "video" && (
                              <Button
                                size="sm"
                                variant="soft"
                                icon={<Film size={12} />}
                                loading={extractingNodeId === node.id}
                                onClick={() => void extractLastFrame(node)}
                              >
                                尾帧接力
                              </Button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      <Modal
        open={Boolean(assetPickNodeId)}
        title="为素材节点选择参考图"
        onClose={() => setAssetPickNodeId(null)}
        width={680}
      >
        <div className="candidate-grid">
          {projectAssets
            .filter((a) => a.kind === "image")
            .map((asset) => (
              <button
                type="button"
                key={asset.id}
                className="candidate-tile"
                onClick={() => {
                  if (assetPickNodeId) {
                    updateNodeData(assetPickNodeId, { asset_id: asset.id });
                  }
                  setAssetPickNodeId(null);
                }}
              >
                <img src={asset.thumb_url} alt="" />
                <div className="candidate-foot">
                  <span style={{ fontSize: 11, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {asset.prompt || "图片素材"}
                  </span>
                </div>
              </button>
            ))}
        </div>
      </Modal>
      <Modal
        open={nameModal.open}
        title={nameModal.mode === "create" ? "新建画布" : "重命名画布"}
        onClose={() => setNameModal((cur) => ({ ...cur, open: false }))}
        width={420}
        footer={
          <>
            <Button variant="ghost" onClick={() => setNameModal((cur) => ({ ...cur, open: false }))}>
              取消
            </Button>
            <Button variant="primary" loading={nameBusy} onClick={() => void submitCanvasName()}>
              {nameModal.mode === "create" ? "创建" : "保存"}
            </Button>
          </>
        }
      >
        <Field label="画布名称">
          <input
            className="input"
            value={nameModal.value}
            onChange={(event) => setNameModal((cur) => ({ ...cur, value: event.target.value }))}
            onKeyDown={(event) => {
              if (event.key === "Enter") void submitCanvasName();
            }}
            placeholder="例如：分镜方案 A"
            autoFocus
          />
        </Field>
      </Modal>

      <Modal
        open={deleteOpen}
        title={`删除画布「${board?.name ?? ""}」`}
        subtitle="将删除该画布上的所有节点与连线布局；已生成的图片与视频素材会继续保留在项目作品中。"
        onClose={() => setDeleteOpen(false)}
        width={440}
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleteOpen(false)}>
              取消
            </Button>
            <Button variant="danger" loading={deleting} icon={<Trash2 size={14} />} onClick={() => void confirmDeleteCanvas()}>
              确认删除
            </Button>
          </>
        }
      >
        <p className="muted" style={{ margin: 0, fontSize: 13 }}>
          确定要永久删除当前画布吗？此操作无法撤销。
        </p>
      </Modal>
    </>
  );
}
