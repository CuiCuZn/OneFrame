import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  ExternalLink,
  FolderCheck,
  GitBranch,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useStore } from "../lib/store";
import type { LibraryPack, LibraryPacksData } from "../lib/types";
import { Badge, Button, Field, Modal } from "./ui";

function formatSizeMb(mb: number): string {
  if (mb >= 1000) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb} MB`;
}

const TASK_PACK_LABEL: Record<string, string> = {
  pending: "等待中",
  downloading: "拉取中",
  updating: "更新中",
  indexing: "索引中",
  done: "已完成",
  failed: "失败",
  canceled: "已取消",
};

export default function LibraryPacksModal({
  open,
  data,
  loading,
  onClose,
  onRefresh,
  onStartSync,
}: {
  open: boolean;
  data: LibraryPacksData | null;
  loading: boolean;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onStartSync: (payload: {
    pack_ids: string[];
    proxy_url?: string;
    mirror_prefix?: string;
    target_dir?: string;
    update_existing?: boolean;
  }) => Promise<void>;
}) {
  const { toast } = useStore();
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [showOptions, setShowOptions] = useState(false);
  const [proxyUrl, setProxyUrl] = useState("");
  const [mirrorPrefix, setMirrorPrefix] = useState("");
  const [targetDir, setTargetDir] = useState("");
  const [updateExisting, setUpdateExisting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [canceling, setCanceling] = useState(false);
  const [initializedForOpen, setInitializedForOpen] = useState(false);

  const packs = data?.packs ?? [];
  const task = data?.task ?? null;
  const isRunning = task?.status === "running";

  useEffect(() => {
    if (!open) {
      setInitializedForOpen(false);
      return;
    }
    if (!initializedForOpen && packs.length > 0) {
      const missing = packs.filter((pack) => pack.status !== "indexed").map((pack) => pack.id);
      setSelectedIds(missing.length > 0 ? missing : packs.map((pack) => pack.id));
      setInitializedForOpen(true);
    }
  }, [open, packs, initializedForOpen]);

  const selectedPacks = useMemo(
    () => packs.filter((pack) => selectedIds.includes(pack.id)),
    [packs, selectedIds],
  );

  const downloadSizeMb = useMemo(
    () =>
      selectedPacks
        .filter((pack) => pack.status === "not_installed")
        .reduce((sum, pack) => sum + pack.estimated_size_mb, 0),
    [selectedPacks],
  );

  const anyNeedsDownload = selectedPacks.some((pack) => pack.status === "not_installed");
  const anyHasGit = selectedPacks.some((pack) => pack.has_git_dir);

  const togglePack = (id: string) => {
    if (isRunning) return;
    setSelectedIds((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  };

  const runSync = async (ids: string[]) => {
    if (!ids.length) {
      toast("请至少选择一个预设素材库", "error");
      return;
    }
    setSubmitting(true);
    try {
      await onStartSync({
        pack_ids: ids,
        proxy_url: proxyUrl.trim(),
        mirror_prefix: mirrorPrefix.trim(),
        target_dir: targetDir.trim(),
        update_existing: updateExisting,
      });
    } finally {
      setSubmitting(false);
    }
  };

  const cancelSync = async () => {
    setCanceling(true);
    try {
      await api.library.cancelPacks();
      toast("已发送取消请求");
      await onRefresh();
    } catch (error) {
      toast(error instanceof ApiError ? error.message : "取消失败", "error");
    } finally {
      setCanceling(false);
    }
  };

  const primaryLabel = useMemo(() => {
    if (!selectedPacks.length) return "请选择素材库";
    if (anyNeedsDownload) {
      return `一键下载并导入已选（约 ${formatSizeMb(downloadSizeMb)}）`;
    }
    if (updateExisting && anyHasGit) {
      return `更新并重新索引已选（${selectedPacks.length} 套）`;
    }
    const allIndexed = selectedPacks.every((pack) => pack.status === "indexed");
    return allIndexed
      ? `重新索引已选（${selectedPacks.length} 套）`
      : `一键索引本地已选（免下载）`;
  }, [selectedPacks, anyNeedsDownload, downloadSizeMb, updateExisting, anyHasGit]);

  const packActionLabel = (pack: LibraryPack) => {
    if (pack.status === "indexed") return updateExisting && pack.has_git_dir ? "更新并重索引" : "重新索引";
    if (pack.status === "downloaded") return "本地索引";
    return "单独下载导入";
  };

  return (
    <Modal
      open={open}
      title="预设开源素材库 · 一键同步"
      subtitle="直连原作者 GitHub 仓库拉取至本机并建立分类索引；OneFrame 不托管、不再分发任何第三方图片"
      onClose={onClose}
      width={760}
      footer={
        <>
          <Button
            variant="ghost"
            size="sm"
            icon={<RefreshCw size={14} />}
            loading={loading}
            onClick={() => void onRefresh()}
          >
            刷新状态
          </Button>
          <span className="grow" />
          {isRunning ? (
            <>
              <Button variant="ghost" onClick={onClose}>
                后台继续
              </Button>
              <Button
                variant="danger"
                icon={<Ban size={14} />}
                loading={canceling}
                onClick={() => void cancelSync()}
              >
                取消同步
              </Button>
            </>
          ) : (
            <>
              <Button variant="ghost" onClick={onClose}>
                关闭
              </Button>
              <Button
                variant="primary"
                icon={<Download size={14} />}
                loading={submitting}
                disabled={selectedIds.length === 0 || (anyNeedsDownload && data?.git_available === false)}
                onClick={() => void runSync(selectedIds)}
              >
                {primaryLabel}
              </Button>
            </>
          )}
        </>
      }
    >
      {task && (
        <div className={`pack-task-box is-${task.status}`}>
          <div className="pack-task-head">
            <div className="pack-task-title">
              {task.status === "running" && <Loader2 size={15} className="spin" />}
              {task.status === "succeeded" && <CheckCircle2 size={15} className="pack-icon-ok" />}
              {task.status === "failed" && <AlertTriangle size={15} className="pack-icon-err" />}
              {task.status === "canceled" && <Ban size={15} className="pack-icon-muted" />}
              <strong>{task.message}</strong>
            </div>
            <Badge
              tone={
                task.status === "succeeded"
                  ? "ok"
                  : task.status === "failed"
                    ? "error"
                    : task.status === "running"
                      ? "accent"
                      : "neutral"
              }
            >
              {Math.round(task.progress * 100)}%
            </Badge>
          </div>
          <div className="task-progress">
            <i style={{ width: `${Math.max(2, Math.round(task.progress * 100))}%` }} />
          </div>
          {task.log_line && <div className="pack-task-log mono">{task.log_line}</div>}
          <div className="pack-task-items">
            {task.packs.map((entry) => (
              <div className="pack-task-item" key={entry.id}>
                <span className="pack-task-item-name">
                  <b>{entry.name}</b>
                  <span className="mono faint">{entry.repo_slug}</span>
                </span>
                <span className={`pack-task-item-detail is-${entry.status}`}>
                  {entry.detail || TASK_PACK_LABEL[entry.status] || entry.status}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {data && !data.git_available && anyNeedsDownload && (
        <div className="pack-warn-box">
          <AlertTriangle size={15} />
          <div>
            <strong>本机未检测到 Git 命令</strong>
            <p>
              在线拉取仓库需要本机安装 Git（安装后重启 OneFrame 即可）。如果已从其他电脑拷贝好素材目录，请直接放入{" "}
              <span className="mono">{data.default_dir}</span> 后点击「刷新状态」，即可免下载直接索引。
            </p>
          </div>
        </div>
      )}

      <div className="pack-list">
        {packs.map((pack) => {
          const checked = selectedIds.includes(pack.id);
          return (
            <div
              key={pack.id}
              className={`pack-card ${checked ? "is-selected" : ""}`}
              onClick={() => togglePack(pack.id)}
            >
              <div className="pack-card-top">
                <label className="pack-check" onClick={(event) => event.stopPropagation()}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={isRunning}
                    onChange={() => togglePack(pack.id)}
                  />
                  <span className="pack-card-title">{pack.name}</span>
                </label>
                <div className="pack-card-badges">
                  {pack.status === "indexed" ? (
                    <Badge tone="ok" dot>
                      已导入 {pack.indexed_count} 项
                    </Badge>
                  ) : pack.status === "downloaded" ? (
                    <Badge tone="accent" dot>
                      已检测到本地目录
                    </Badge>
                  ) : (
                    <Badge tone="neutral">未导入 · 约 {formatSizeMb(pack.estimated_size_mb)}</Badge>
                  )}
                </div>
              </div>

              <p className="pack-card-summary">{pack.summary}</p>

              <div className="pack-highlights">
                {pack.highlights.map((text) => (
                  <span key={text} className="pack-pill">
                    {text}
                  </span>
                ))}
                {pack.sparse && <span className="pack-pill is-subtle">稀疏检出（仅拉取自建目录）</span>}
              </div>

              <div className="pack-attrib" onClick={(event) => event.stopPropagation()}>
                <div className="pack-attrib-row">
                  <span className="pack-attrib-label">引用开源项目</span>
                  <a
                    className="pack-repo-link"
                    href={pack.repo_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <GitBranch size={12} />
                    <span>{pack.repo_slug}</span>
                    <ExternalLink size={11} />
                  </a>
                </div>
                <div className="pack-attrib-meta">
                  <span>维护：{pack.author}</span>
                  <span>·</span>
                  <span>{pack.original_credit}</span>
                </div>
                <div className="pack-attrib-license">
                  <ShieldAlert size={12} />
                  <span>{pack.license_label}</span>
                </div>
                {pack.local_path && (
                  <div className="pack-attrib-path">
                    <FolderCheck size={12} />
                    <span className="mono">{pack.local_path}</span>
                  </div>
                )}
              </div>

              {!isRunning && (
                <div className="pack-card-actions" onClick={(event) => event.stopPropagation()}>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={submitting || (pack.status === "not_installed" && data?.git_available === false)}
                    onClick={() => void runSync([pack.id])}
                  >
                    {packActionLabel(pack)}
                  </Button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="pack-advanced">
        <button
          type="button"
          className="pack-advanced-toggle"
          onClick={() => setShowOptions((value) => !value)}
        >
          <SlidersHorizontal size={13} />
          <span>网络代理 / 镜像加速 / 存放目录（可选）</span>
          {showOptions ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>

        {showOptions && (
          <div className="pack-advanced-body">
            <div className="pack-options-grid">
              <Field label="HTTP / SOCKS5 代理" hint="留空则沿用系统代理">
                <input
                  className="input"
                  value={proxyUrl}
                  disabled={isRunning}
                  onChange={(event) => setProxyUrl(event.target.value)}
                  placeholder="http://127.0.0.1:7890"
                />
              </Field>
              <Field label="GitHub 镜像加速前缀" hint="国内直连慢时可填，自动拼在仓库地址前">
                <input
                  className="input"
                  value={mirrorPrefix}
                  disabled={isRunning}
                  onChange={(event) => setMirrorPrefix(event.target.value)}
                  placeholder="https://gh-proxy.com/"
                />
              </Field>
            </div>
            <Field
              label="自定义存放目录"
              hint="留空默认存放在 data/packs/；若项目同级目录已有仓库会自动复用免下载"
            >
              <input
                className="input"
                value={targetDir}
                disabled={isRunning}
                onChange={(event) => setTargetDir(event.target.value)}
                placeholder={data?.default_dir || "data/packs"}
              />
            </Field>
            <label className="pack-checkbox-row">
              <input
                type="checkbox"
                checked={updateExisting}
                disabled={isRunning || !anyHasGit}
                onChange={(event) => setUpdateExisting(event.target.checked)}
              />
              <span>若本地已有 Git 仓库，先执行 git pull 检查上游更新再重新索引</span>
            </label>
          </div>
        )}
      </div>

      <div className="hint-block pack-footer-notice">
        <div className="pack-footer-notice-head">
          <HardDrive size={13} />
          <strong>开源致谢与使用边界说明</strong>
        </div>
        <p>
          以上预设参考库分别来自开源项目{" "}
          <a href="https://github.com/anhao/ai-pose-gallery-zh" target="_blank" rel="noopener noreferrer">
            anhao/ai-pose-gallery-zh
          </a>{" "}
          与{" "}
          <a href="https://github.com/hongye007/open-pose-costume" target="_blank" rel="noopener noreferrer">
            hongye007/open-pose-costume
          </a>
          。本按钮仅帮你在本机直连原作者仓库拉取并建立本地索引，OneFrame
          <strong> 不内置、不托管、不再分发</strong>
          任何第三方图片；素材图片版权归各自原作者所有，不适用代码 MIT 协议，仅限个人学习与非商业创作使用，商用前请自行确认授权。
        </p>
      </div>
    </Modal>
  );
}
