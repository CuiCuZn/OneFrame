"""Built-in open-source reference library pack catalog & async local sync.

OneFrame never bundles or redistributes third-party reference images.  Instead,
each preset pack points transparently to its upstream open-source GitHub
repository so users can one-click clone (or reuse an existing local checkout)
directly to their own machine and index it in place.
"""

from __future__ import annotations

import copy
import logging
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .. import config, db
from ..errors import Conflict
from . import library, net

log = logging.getLogger("oneframe.packs")

_PROGRESS_RE = re.compile(
    r"(Counting objects|Compressing objects|Receiving objects|Resolving deltas|Updating files|Filtering content):\s*(\d+)%(.*)"
)


@dataclass(frozen=True)
class PresetPack:
    id: str
    mode: str
    source_prefix: str
    dir_name: str
    marker_rel: str
    name: str
    summary: str
    repo_slug: str
    repo_url: str
    git_url: str
    author: str
    original_credit: str
    license_label: str
    license_notice: str
    estimated_size_mb: int
    estimated_items: int
    highlights: tuple[str, ...]
    sparse_paths: tuple[str, ...] = ()


PRESET_PACKS: tuple[PresetPack, ...] = (
    PresetPack(
        id="ai_pose_gallery",
        mode="pose_gallery",
        source_prefix="pose-gallery:",
        dir_name="ai-pose-gallery-zh",
        marker_rel="data/pose-zh.json",
        name="AI 角色姿势・服装・人像参考库",
        summary="收录全身/上半身/双人姿势白模与配套深度图、写实与中国历代服饰多视角，以及多发长人像参考。",
        repo_slug="anhao/ai-pose-gallery-zh",
        repo_url="https://github.com/anhao/ai-pose-gallery-zh",
        git_url="https://github.com/anhao/ai-pose-gallery-zh.git",
        author="Anhao (@anhao_ai)",
        original_credit="原图作者：ギア (@giaaibusi) 等权利人",
        license_label="代码 MIT · 图片归原作者所有，仅限个人学习与非商业使用",
        license_notice=(
            "本素材包直连开源项目 anhao/ai-pose-gallery-zh 仓库拉取至本机并本地索引。"
            "该仓库源代码采用 MIT 协议；图片与原始数据著作权归原作者 ギア (@giaaibusi) 等权利人所有，"
            "不适用 MIT，不得用于商业用途，禁止打包倒卖或再分发。"
        ),
        estimated_size_mb=1140,
        estimated_items=4572,
        highlights=(
            "1,439 姿势白模 + 深度图",
            "1,634 服装（含历代多视角）",
            "1,499 人像参考",
        ),
        sparse_paths=(),
    ),
    PresetPack(
        id="open_pose_costume",
        mode="open_pose_costume",
        source_prefix="open-pose-costume:",
        dir_name="open-pose-costume",
        marker_rel="data/custom/costume.json",
        name="Open Pose & Costume 自建扩展库",
        summary="补充男装与日常穿搭白底服饰、55 组五视角姿势与深度图及多地区人像参考（稀疏检出 custom 目录，与基础库零重复）。",
        repo_slug="hongye007/open-pose-costume",
        repo_url="https://github.com/hongye007/open-pose-costume",
        git_url="https://github.com/hongye007/open-pose-costume.git",
        author="open-pose-costume contributors (@HongyeMain)",
        original_credit="自建扩展素材归 open-pose-costume 维护者所有",
        license_label="代码 MIT · 自建图片仅限个人学习与非商业使用",
        license_notice=(
            "本素材包以稀疏检出方式直连开源项目 hongye007/open-pose-costume 仓库，仅拉取 "
            "data/custom 与 public/custom 至本机并本地索引。仓库代码采用 MIT 协议；自建图片不适用 MIT，"
            "允许个人学习与非商业个人使用，不可商用，禁止任何形式的再分发或打包提供下载。"
        ),
        estimated_size_mb=610,
        estimated_items=409,
        highlights=(
            "275 五视角姿势 + 270 深度图",
            "94 原创服饰（含男装）",
            "40 多地区人像",
        ),
        sparse_paths=("data/custom", "public/custom"),
    ),
)

PACK_BY_ID: dict[str, PresetPack] = {pack.id: pack for pack in PRESET_PACKS}


def _sibling_roots() -> list[Path]:
    """Candidate parent directories to probe for pre-existing local checkouts."""

    return [config.BASE_DIR.parent]


def _has_marker(path: Path, pack: PresetPack) -> bool:
    try:
        return (path / pack.marker_rel).is_file()
    except OSError:
        return False


def _extract_source_path(source: str, prefix: str) -> Path | None:
    if not source.startswith(prefix):
        return None
    raw = source[len(prefix) :].strip()
    if not raw:
        return None
    try:
        return Path(raw).expanduser().resolve()
    except OSError:
        return None


def detect_local_path(conn: sqlite3.Connection, pack: PresetPack) -> Path | None:
    """Locate an existing local checkout of ``pack`` if available on disk."""

    candidates: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path | None) -> None:
        if p is None:
            return
        try:
            resolved = p.resolve()
        except OSError:
            return
        key = os.path.normcase(str(resolved))
        if key not in seen:
            seen.add(key)
            candidates.append(resolved)

    row = db.one(
        conn,
        "SELECT source FROM library_items WHERE source LIKE ? LIMIT 1",
        (f"{pack.source_prefix}%",),
    )
    if row:
        _add(_extract_source_path(str(row["source"]), pack.source_prefix))

    _add(config.PACKS_DIR / pack.dir_name)

    for root in library.allowed_roots(conn=conn):
        _add(root)
        _add(root / pack.dir_name)

    for parent in _sibling_roots():
        _add(parent / pack.dir_name)

    for candidate in candidates:
        if _has_marker(candidate, pack):
            return candidate
    return None


def _indexed_count(conn: sqlite3.Connection, pack: PresetPack) -> int:
    return int(
        db.scalar(
            conn,
            "SELECT COUNT(*) FROM library_items WHERE source LIKE ?",
            (f"{pack.source_prefix}%",),
        )
        or 0
    )


def _normalize_proxy(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    if value.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise Conflict("代理地址格式无效，不能包含空格或控制字符")
    parsed = urlparse(value)
    if parsed.scheme.lower() not in {"http", "https", "socks5", "socks5h"} or not parsed.hostname:
        raise Conflict("代理地址需以 http://、https:// 或 socks5:// 开头")
    return value


def _normalize_mirror(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    if value.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise Conflict("镜像加速地址格式无效")
    net.validate_url(value, allow_private=config.ALLOW_LOCAL_UPSTREAMS, error_cls=Conflict)
    return value if value.endswith("/") else f"{value}/"


def _resolve_target_base(raw: str) -> Path:
    value = raw.strip()
    if not value:
        config.PACKS_DIR.mkdir(parents=True, exist_ok=True)
        return config.PACKS_DIR.resolve()
    base = Path(value).expanduser().resolve()
    if base == config.DATA_DIR.resolve():
        raise Conflict("存放目录不能直接指向 data 根目录，请留空使用 data/packs 或选择其他目录")
    if base.exists() and not base.is_dir():
        raise Conflict(f"存放路径不是有效目录：{base}")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _ensure_library_root(pack_dir: Path) -> None:
    resolved = pack_dir.resolve()
    with db.connect() as conn:
        if library.is_allowed(resolved, conn=conn):
            return
        raw = db.setting(conn, "library_roots", "")
        existing = [part.strip() for part in raw.split(";") if part.strip()]
        norm_target = os.path.normcase(str(resolved))
        norm_existing = {os.path.normcase(str(Path(p).expanduser().resolve())) for p in existing}
        if norm_target not in norm_existing:
            existing.append(str(resolved))
            db.set_setting(conn, "library_roots", ";".join(existing))


def _rmtree_force(path: Path) -> None:
    """Remove a directory tree even when Windows marks .git pack files read-only."""

    if not path.exists():
        return

    def _on_error(func: Callable[..., Any], target: str, _exc: Any) -> None:
        try:
            os.chmod(target, stat.S_IWRITE | stat.S_IREAD)
            func(target)
        except OSError:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_error)
    else:  # pragma: no cover - Python 3.11 fallback
        shutil.rmtree(path, onerror=_on_error)


def _friendly_git_error(stderr_tail: list[str], fallback: str) -> str:
    joined = "\n".join(stderr_tail[-6:]).strip()
    low = joined.lower()
    if any(
        hint in low
        for hint in (
            "unable to access",
            "could not resolve host",
            "failed to connect",
            "timed out",
            "connection reset",
            "recv failure",
            "ssl",
            "tls",
            "empty reply",
        )
    ):
        return f"连接 GitHub 失败，请在「网络与目录选项」填写代理或镜像加速地址后重试。详情：{joined[-240:]}"
    if "not possible to fast-forward" in low or "local changes" in low:
        return f"本地仓库存在未合并改动，无法自动更新；可取消勾选「检查更新」直接重建索引。详情：{joined[-240:]}"
    return joined[-300:] if joined else fallback


class _CanceledError(RuntimeError):
    """Raised internally when the user cancels a running pack sync."""


class PackSyncManager:
    """Single-flight background manager for cloning/updating & indexing preset packs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._task: dict[str, Any] | None = None
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None

    def snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._task) if self._task is not None else None

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def start(
        self,
        pack_ids: list[str],
        *,
        proxy_url: str = "",
        mirror_prefix: str = "",
        target_dir: str = "",
        update_existing: bool = False,
    ) -> dict[str, Any]:
        selected: list[PresetPack] = []
        seen: set[str] = set()
        for raw_id in pack_ids:
            pid = raw_id.strip()
            if not pid or pid in seen:
                continue
            pack = PACK_BY_ID.get(pid)
            if not pack:
                raise Conflict(f"未知的预设素材库：{pid}")
            seen.add(pid)
            selected.append(pack)
        if not selected:
            raise Conflict("请至少选择一个预设素材库")

        clean_proxy = _normalize_proxy(proxy_url)
        clean_mirror = _normalize_mirror(mirror_prefix)
        explicit_target = bool(target_dir.strip())
        target_base = _resolve_target_base(target_dir)

        with self._lock:
            if self._thread and self._thread.is_alive():
                raise Conflict("已有预设素材库同步任务正在进行，请等待完成或先取消")

            task_id = db.new_id()
            self._cancel.clear()
            self._proc = None
            self._task = {
                "id": task_id,
                "status": "running",
                "stage": "checking",
                "progress": 0.0,
                "message": "正在准备同步预设素材库…",
                "log_line": "",
                "error": None,
                "started_at": db.now(),
                "finished_at": None,
                "packs": [
                    {
                        "id": pack.id,
                        "name": pack.name,
                        "repo_slug": pack.repo_slug,
                        "status": "pending",
                        "progress": 0.0,
                        "detail": "等待中",
                        "local_path": None,
                        "report": None,
                        "error": None,
                    }
                    for pack in selected
                ],
            }
            thread = threading.Thread(
                target=self._run_worker,
                args=(selected, clean_proxy, clean_mirror, target_base, explicit_target, update_existing),
                name=f"oneframe-pack-sync-{task_id[:8]}",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return copy.deepcopy(self._task)

    def cancel(self) -> dict[str, Any]:
        proc: subprocess.Popen[bytes] | None = None
        with self._lock:
            if not self._task or self._task["status"] != "running":
                return {"ok": True, "canceled": False, "task": copy.deepcopy(self._task)}
            self._cancel.set()
            self._task["message"] = "正在取消同步并清理临时文件…"
            proc = self._proc
        if proc is not None:
            self._terminate_proc(proc)
        return {"ok": True, "canceled": True, "task": self.snapshot()}

    def shutdown(self) -> None:
        self.cancel()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)

    def _terminate_proc(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass

    def _update_task(self, **fields: Any) -> None:
        with self._lock:
            if self._task is not None:
                self._task.update(fields)

    def _update_pack(self, index: int, total: int, **fields: Any) -> None:
        with self._lock:
            if self._task is None:
                return
            entry = self._task["packs"][index]
            entry.update(fields)
            pack_progress = float(entry.get("progress") or 0.0)
            overall = (index + max(0.0, min(1.0, pack_progress))) / max(total, 1)
            self._task["progress"] = round(min(1.0, overall), 4)

    def _run_git(
        self,
        git_bin: str,
        args: list[str],
        *,
        proxy_url: str,
        on_progress: Callable[[float, str], None],
    ) -> None:
        if self._cancel.is_set():
            raise _CanceledError("已取消同步")

        cmd = [git_bin]
        if proxy_url:
            cmd.extend(["-c", f"http.proxy={proxy_url}", "-c", f"https.proxy={proxy_url}"])
        cmd.extend(args)

        env = os.environ.copy()
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["LC_ALL"] = "C"

        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "env": env,
            "shell": False,
        }
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        proc = subprocess.Popen(cmd, **popen_kwargs)
        with self._lock:
            self._proc = proc

        tail: list[str] = []
        buf = bytearray()
        try:
            assert proc.stderr is not None
            while True:
                if self._cancel.is_set():
                    self._terminate_proc(proc)
                    raise _CanceledError("已取消同步")
                chunk = proc.stderr.read(256)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    idx_r = buf.find(b"\r")
                    idx_n = buf.find(b"\n")
                    cuts = [i for i in (idx_r, idx_n) if i != -1]
                    if not cuts:
                        break
                    cut = min(cuts)
                    raw_line = bytes(buf[:cut])
                    del buf[: cut + 1]
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    tail.append(line)
                    if len(tail) > 20:
                        tail.pop(0)
                    match = _PROGRESS_RE.search(line)
                    if match:
                        pct = max(0.0, min(1.0, int(match.group(2)) / 100.0))
                        on_progress(pct, line)
                    else:
                        on_progress(-1.0, line)
            if buf:
                line = bytes(buf).decode("utf-8", errors="replace").strip()
                if line:
                    tail.append(line)
                    on_progress(-1.0, line)
            rc = proc.wait()
            if self._cancel.is_set():
                raise _CanceledError("已取消同步")
            if rc != 0:
                raise RuntimeError(_friendly_git_error(tail, f"git 执行失败（退出码 {rc}）"))
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None

    def _clone_pack(
        self,
        pack: PresetPack,
        dest_dir: Path,
        *,
        git_bin: str,
        proxy_url: str,
        mirror_prefix: str,
        index: int,
        total: int,
    ) -> Path:
        clone_url = f"{mirror_prefix}{pack.git_url}" if mirror_prefix else pack.git_url
        if dest_dir.exists() and not _has_marker(dest_dir, pack):
            raise RuntimeError(
                f"目标目录已存在但不是有效的 {pack.repo_slug} 仓库：{dest_dir}，请先移除或更换存放目录。"
            )
        staging = dest_dir.parent / f".staging-{pack.id}-{int(time.time())}"
        if staging.exists():
            _rmtree_force(staging)

        try:
            if pack.sparse_paths:
                self._update_task(
                    stage="downloading",
                    message=f"正在拉取 {pack.repo_slug}（稀疏检出 custom 目录）…",
                )
                self._update_pack(
                    index,
                    total,
                    status="downloading",
                    progress=0.05,
                    detail=f"克隆元数据 {pack.repo_slug}…",
                )

                def _on_meta(pct: float, line: str) -> None:
                    prog = 0.05 + (pct * 0.15 if pct >= 0 else 0.0)
                    self._update_task(log_line=line)
                    if pct >= 0:
                        self._update_pack(index, total, progress=prog, detail=line)

                self._run_git(
                    git_bin,
                    ["clone", "--depth", "1", "--filter=blob:none", "--sparse", "--progress", "--", clone_url, str(staging)],
                    proxy_url=proxy_url,
                    on_progress=_on_meta,
                )

                self._update_pack(
                    index,
                    total,
                    status="downloading",
                    progress=0.2,
                    detail="正在下载自建素材文件（data/custom + public/custom）…",
                )

                def _on_sparse(pct: float, line: str) -> None:
                    prog = 0.2 + (pct * 0.6 if pct >= 0 else 0.0)
                    self._update_task(log_line=line)
                    if pct >= 0:
                        self._update_pack(index, total, progress=prog, detail=line)

                self._run_git(
                    git_bin,
                    ["-C", str(staging), "sparse-checkout", "set", "--progress", *pack.sparse_paths],
                    proxy_url=proxy_url,
                    on_progress=_on_sparse,
                )
            else:
                self._update_task(
                    stage="downloading",
                    message=f"正在从 GitHub 拉取 {pack.repo_slug}（约 {pack.estimated_size_mb} MB）…",
                )
                self._update_pack(
                    index,
                    total,
                    status="downloading",
                    progress=0.05,
                    detail=f"正在克隆 {pack.repo_slug}…",
                )

                def _on_clone(pct: float, line: str) -> None:
                    prog = 0.05 + (pct * 0.75 if pct >= 0 else 0.0)
                    self._update_task(log_line=line)
                    if pct >= 0:
                        self._update_pack(index, total, progress=prog, detail=line)

                self._run_git(
                    git_bin,
                    ["clone", "--depth", "1", "--progress", "--", clone_url, str(staging)],
                    proxy_url=proxy_url,
                    on_progress=_on_clone,
                )

            if not _has_marker(staging, pack):
                raise RuntimeError(
                    f"拉取完成但未找到预期索引文件 {pack.marker_rel}，请检查网络或镜像源是否完整。"
                )
            if dest_dir.exists():
                _rmtree_force(dest_dir)
            staging.replace(dest_dir)
            return dest_dir
        except BaseException:
            _rmtree_force(staging)
            raise

    def _run_worker(
        self,
        packs: list[PresetPack],
        proxy_url: str,
        mirror_prefix: str,
        target_base: Path,
        explicit_target: bool,
        update_existing: bool,
    ) -> None:
        total = len(packs)
        try:
            for idx, pack in enumerate(packs):
                if self._cancel.is_set():
                    raise _CanceledError("已取消同步")

                self._update_task(
                    stage="checking",
                    message=f"正在检查本地目录：{pack.name}…",
                    log_line="",
                )
                self._update_pack(idx, total, status="downloading", progress=0.02, detail="检查本地目录…")

                dest_dir = target_base / pack.dir_name
                if explicit_target:
                    local_path = dest_dir if _has_marker(dest_dir, pack) else None
                else:
                    with db.connect() as conn:
                        local_path = detect_local_path(conn, pack)

                if local_path is not None:
                    if update_existing and (local_path / ".git").exists():
                        git_bin = shutil.which("git")
                        if not git_bin:
                            raise RuntimeError("未检测到 git 命令，无法拉取更新；可先取消勾选「检查更新」直接索引本地目录。")
                        self._update_task(
                            stage="updating",
                            message=f"正在更新本地仓库 {pack.repo_slug}…",
                        )
                        self._update_pack(idx, total, status="updating", progress=0.15, detail="正在 git pull 更新…")

                        def _on_pull(pct: float, line: str) -> None:
                            prog = 0.15 + (pct * 0.6 if pct >= 0 else 0.0)
                            self._update_task(log_line=line)
                            if pct >= 0:
                                self._update_pack(idx, total, progress=prog, detail=line)

                        self._run_git(
                            git_bin,
                            ["-C", str(local_path), "pull", "--ff-only", "--progress"],
                            proxy_url=proxy_url,
                            on_progress=_on_pull,
                        )
                    else:
                        self._update_pack(
                            idx,
                            total,
                            status="indexing",
                            progress=0.75,
                            detail=f"已检测到本地目录，免下载直接索引：{local_path}",
                            local_path=str(local_path),
                        )
                else:
                    git_bin = shutil.which("git")
                    if not git_bin:
                        raise RuntimeError(
                            "本机未检测到 git 命令，无法自动拉取仓库。请先安装 Git 后重试，或将已下载的素材目录放到 data/packs/ 后再点击同步。"
                        )
                    local_path = self._clone_pack(
                        pack,
                        dest_dir,
                        git_bin=git_bin,
                        proxy_url=proxy_url,
                        mirror_prefix=mirror_prefix,
                        index=idx,
                        total=total,
                    )

                if self._cancel.is_set():
                    raise _CanceledError("已取消同步")

                self._update_task(
                    stage="indexing",
                    message=f"正在索引 {pack.name}（生成分类与深度图关联）…",
                    log_line=str(local_path),
                )
                self._update_pack(
                    idx,
                    total,
                    status="indexing",
                    progress=0.82,
                    detail="正在写入本地索引数据库…",
                    local_path=str(local_path),
                )

                _ensure_library_root(local_path)
                if pack.mode == "pose_gallery":
                    report = library.import_pose_gallery(str(local_path))
                elif pack.mode == "open_pose_costume":
                    report = library.import_open_pose_costume(str(local_path))
                else:  # pragma: no cover - defensive
                    report = library.import_folder(str(local_path), "other")

                summary_detail = (
                    f"完成：新增 {report.get('added', 0)} 项"
                    + (f" · 更新 {report.get('updated', 0)} 项" if report.get("updated") else "")
                    + (f" · 深度图 {report.get('depth_added', 0)} 张" if report.get("depth_added") else "")
                )
                self._update_pack(
                    idx,
                    total,
                    status="done",
                    progress=1.0,
                    detail=summary_detail,
                    local_path=str(local_path),
                    report=report,
                )

            self._update_task(
                status="succeeded",
                stage="done",
                progress=1.0,
                message="预设素材库同步与索引已全部完成！",
                finished_at=db.now(),
            )
        except _CanceledError:
            with self._lock:
                if self._task is not None:
                    for entry in self._task["packs"]:
                        if entry["status"] not in ("done", "failed"):
                            entry["status"] = "canceled"
                            entry["detail"] = "已取消"
            self._update_task(
                status="canceled",
                stage="canceled",
                message="已取消同步",
                finished_at=db.now(),
            )
        except Exception as exc:
            err = str(exc) or "同步失败"
            log.warning("library pack sync failed: %s", err)
            with self._lock:
                if self._task is not None:
                    for entry in self._task["packs"]:
                        if entry["status"] in ("downloading", "updating", "indexing"):
                            entry["status"] = "failed"
                            entry["error"] = err
                            entry["detail"] = err
                            break
            self._update_task(
                status="failed",
                stage="failed",
                error=err,
                message=f"同步失败：{err}",
                finished_at=db.now(),
            )


manager = PackSyncManager()


def list_packs(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return preset library pack catalog, local status, attribution and active task."""

    items: list[dict[str, Any]] = []
    for pack in PRESET_PACKS:
        local_path = detect_local_path(conn, pack)
        indexed = _indexed_count(conn, pack)
        if indexed > 0:
            status = "indexed"
        elif local_path is not None:
            status = "downloaded"
        else:
            status = "not_installed"
        items.append(
            {
                "id": pack.id,
                "mode": pack.mode,
                "name": pack.name,
                "summary": pack.summary,
                "repo_slug": pack.repo_slug,
                "repo_url": pack.repo_url,
                "author": pack.author,
                "original_credit": pack.original_credit,
                "license_label": pack.license_label,
                "license_notice": pack.license_notice,
                "estimated_size_mb": pack.estimated_size_mb,
                "estimated_items": pack.estimated_items,
                "highlights": list(pack.highlights),
                "sparse": bool(pack.sparse_paths),
                "status": status,
                "indexed_count": indexed,
                "local_path": str(local_path) if local_path else None,
                "has_git_dir": bool(local_path and (local_path / ".git").exists()),
            }
        )
    return {
        "git_available": bool(shutil.which("git")),
        "default_dir": str(config.PACKS_DIR),
        "packs": items,
        "task": manager.snapshot(),
    }
