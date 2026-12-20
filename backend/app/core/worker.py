"""In-process job runner: one model, one channel, no cross-vendor fallback."""

from __future__ import annotations

import asyncio
import contextlib
import io
import traceback
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageOps

from .. import config, crypto, db
from ..errors import ProviderError, Unsupported
from ..providers import ProviderContext, RefImage
from ..providers.base import SubmitResult
from . import library, lineage, net, router, storage

POLL_TIMEOUT = {"image": 900, "video": 2400}

def _attempt(conn, job_id: str, entry: dict[str, Any]) -> None:
    job = db.one(conn, "SELECT attempts FROM jobs WHERE id = ?", (job_id,))
    attempts = db.loads(job["attempts"], []) if job else []
    attempts.append({"at": db.now(), **entry})
    conn.execute("UPDATE jobs SET attempts = ? WHERE id = ?", (db.dumps(attempts[-40:]), job_id))


def _set(conn, job_id: str, **fields: Any) -> None:
    if not fields:
        return
    columns = ", ".join(f"{key} = ?" for key in fields)
    conn.execute(f"UPDATE jobs SET {columns} WHERE id = ?", (*fields.values(), job_id))


def _refs_snapshot(refs: list[dict]) -> list[dict[str, Any]]:
    snapshot: list[dict[str, Any]] = []
    for ref in refs or []:
        entry: dict[str, Any] = {
            "role": ref.get("role") or "reference",
            "name": ref.get("name") or "",
            "variant": ref.get("variant") or "base",
        }
        if ref.get("asset_id"):
            entry.update({"source": "asset", "id": ref["asset_id"]})
        elif ref.get("library_id"):
            entry.update({"source": "library", "id": ref["library_id"]})
        else:
            continue
        snapshot.append(entry)
    return snapshot


def _load_ref(path: Path, role: str, name: str, max_side: int = 2048) -> RefImage:
    data = path.read_bytes()
    mime = storage.sniff_mime(data)
    if mime.startswith("image/"):
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                if max(image.size) > max_side or mime not in ("image/png", "image/jpeg"):
                    image = image.convert("RGB")
                    image.thumbnail((max_side, max_side), Image.LANCZOS)
                    buffer = io.BytesIO()
                    image.save(buffer, "JPEG", quality=92)
                    data, mime = buffer.getvalue(), "image/jpeg"
        except Exception:
            pass
    return RefImage(name=name, mime=mime, data=data, role=role)


def _resolve_refs(conn, refs: list[dict], modality: str) -> list[RefImage]:
    resolved: list[RefImage] = []
    total = 0
    lib_roots = [r.resolve() for r in library.allowed_roots(conn=conn)]
    for ref in refs[:16]:
        path: Path | None = None
        name = ref.get("name") or "reference"
        if ref.get("asset_id"):
            asset = db.one(conn, "SELECT * FROM assets WHERE id = ?", (ref["asset_id"],))
            if asset and asset.get("path"):
                path = storage.resolve_media(asset["path"])
                name = name if name != "reference" else (asset.get("prompt") or "reference")[:40]
        elif ref.get("library_id"):
            item = db.one(conn, "SELECT * FROM library_items WHERE id = ?", (ref["library_id"],))
            if item:
                variant = ref.get("variant") or "base"
                rel = item.get("depth_path") if variant == "depth" and item.get("depth_path") else item.get("image_path")
                path = library.resolve_item_path(rel, roots=lib_roots)
                name = name if name != "reference" else (item.get("title") or "reference")[:40]
        if not path or not path.exists():
            continue
        ref_image = _load_ref(path, ref.get("role", "reference"), name)
        total += len(ref_image.data or b"")
        if total > 30 * 1024 * 1024:
            raise Unsupported("参考图总大小超过 30MB，请先压缩")
        resolved.append(ref_image)
    return resolved


def _load_mask(request: dict) -> RefImage | None:
    rel = request.get("mask_path")
    if not rel:
        return None
    path = storage.resolve_media(rel)
    if not path:
        raise Unsupported("蒙版文件已丢失")
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Unsupported("蒙版不是 PNG")
    return RefImage(name="mask", mime="image/png", data=data, role="mask")


def _align_mask(refs: list[RefImage], mask: RefImage | None) -> RefImage | None:
    """Provider edits require image and mask to share exactly one pixel size."""

    if not mask or not refs or not refs[0].data or not mask.data:
        return mask
    try:
        with Image.open(io.BytesIO(refs[0].data)) as source:
            size = source.size
        with Image.open(io.BytesIO(mask.data)) as layer:
            layer = layer.convert("RGBA")
            if layer.size != size:
                layer = layer.resize(size, Image.NEAREST)
            buffer = io.BytesIO()
            layer.save(buffer, "PNG")
        mask.data = buffer.getvalue()
        mask.mime = "image/png"
        return mask
    except Exception as exc:
        raise Unsupported("蒙版与源图尺寸不匹配") from exc


def _transport_error(exc: Exception) -> ProviderError:
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return ProviderError("无法连接上游服务，请检查地址与网络", kind="connect", retryable=True)
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError)):
        return ProviderError(
            "上游长时间无响应，请求可能已提交；为避免重复扣费已停止自动重试",
            kind="network",
            ambiguous=True,
            retryable=False,
        )
    if isinstance(exc, httpx.HTTPError):
        return ProviderError(f"网络异常：{type(exc).__name__}", kind="network", retryable=True)
    return ProviderError(str(exc) or "上游调用失败", kind="upstream")


class JobRunner:
    def __init__(self) -> None:
        self._scheduler: asyncio.Task | None = None
        self._running: dict[str, asyncio.Task] = {}
        self._running_modality: dict[str, str] = {}
        self._running_channel: dict[str, str] = {}
        self._channel_gates: dict[str, tuple[int, asyncio.Semaphore]] = {}
        self._image_gate = asyncio.Semaphore(config.IMAGE_WORKERS)
        self._video_gate = asyncio.Semaphore(config.VIDEO_WORKERS)
        self._stopping = False
        self._client: httpx.AsyncClient | None = None

    @staticmethod
    def _channel_limit(protocol: str | None, max_concurrency: Any) -> int | None:
        """Resolve per-channel concurrency cap.

        Priority: channel ``max_concurrency`` -> ``comfyui`` protocol default 1 ->
        None (fall back to global image/video worker limits).
        """
        if max_concurrency not in (None, ""):
            try:
                value = int(max_concurrency)
                if value > 0:
                    return max(1, min(16, value))
            except (TypeError, ValueError):
                pass
        if protocol == "comfyui":
            return 1
        return None

    def _get_channel_gate(self, channel_id: str, limit: int) -> asyncio.Semaphore:
        existing = self._channel_gates.get(channel_id)
        if existing is not None:
            prev_limit, gate = existing
            if prev_limit == limit:
                return gate
            # Recreate only when idle so in-flight jobs release the same semaphore they acquired.
            if not any(ch == channel_id for ch in self._running_channel.values()):
                gate = asyncio.Semaphore(limit)
                self._channel_gates[channel_id] = (limit, gate)
            return gate
        gate = asyncio.Semaphore(limit)
        self._channel_gates[channel_id] = (limit, gate)
        return gate

    # ── lifecycle ──────────────────────────────────────────────────────────
    async def start(self) -> None:
        self._stopping = False
        self._running.clear()
        self._running_modality.clear()
        self._running_channel.clear()
        self._channel_gates.clear()
        self._image_gate = asyncio.Semaphore(config.IMAGE_WORKERS)
        self._video_gate = asyncio.Semaphore(config.VIDEO_WORKERS)
        self._client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(180.0, connect=30.0))
        with db.connect() as conn:
            stale = db.rows(
                conn,
                "SELECT id FROM jobs WHERE status IN ('submitting','downloading','polling')",
            )
            for job in stale:
                _set(
                    conn,
                    job["id"],
                    status="failed",
                    error="应用在生成过程中退出，请检查上游任务后再决定是否重试",
                    finished_at=db.now(),
                )
            resumable = db.rows(
                conn,
                "SELECT id FROM jobs WHERE status = 'running' AND upstream_job_id IS NOT NULL",
            )
            for job in resumable:
                _set(conn, job["id"], status="queued", stage="恢复轮询")
        self._scheduler = asyncio.create_task(self._loop(), name="oneframe-scheduler")

    async def stop(self) -> None:
        self._stopping = True
        if self._scheduler:
            self._scheduler.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._scheduler
        for task in list(self._running.values()):
            task.cancel()
        if self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)
        if self._client:
            await self._client.aclose()

    async def _loop(self) -> None:
        while not self._stopping:
            try:
                await self._tick()
            except Exception:  # pragma: no cover - keep the loop alive
                traceback.print_exc()
            await asyncio.sleep(0.7)

    async def _tick(self) -> None:
        running_image = sum(1 for m in self._running_modality.values() if m != "video")
        running_video = sum(1 for m in self._running_modality.values() if m == "video")
        running_by_channel: dict[str, int] = {}
        for ch_id in self._running_channel.values():
            if ch_id:
                running_by_channel[ch_id] = running_by_channel.get(ch_id, 0) + 1
        with db.connect() as conn:
            def _limit(key: str, default: int) -> int:
                raw = db.scalar(conn, "SELECT v FROM settings WHERE k = ?", (key,))
                try:
                    return max(1, min(16, int(str(raw).strip())))
                except (TypeError, ValueError):
                    return default

            max_img = _limit("max_parallel_image", config.IMAGE_WORKERS)
            max_vid = _limit("max_parallel_video", config.VIDEO_WORKERS)
            img_cap = max(0, max_img - running_image)
            vid_cap = max(0, max_vid - running_video)
            if img_cap <= 0 and vid_cap <= 0:
                return
            rows: list[dict] = []
            select_sql = (
                "SELECT j.id, j.modality, j.created_at, "
                "COALESCE(NULLIF(j.channel_id, ''), m.channel_id, '') AS eff_channel_id, "
                "c.protocol AS channel_protocol, "
                "c.max_concurrency AS channel_max_concurrency "
                "FROM jobs j "
                "LEFT JOIN models m ON m.id = j.model_id "
                "LEFT JOIN channels c ON c.id = COALESCE(NULLIF(j.channel_id, ''), m.channel_id) "
            )
            if img_cap > 0:
                rows.extend(
                    db.rows(
                        conn,
                        select_sql
                        + "WHERE j.status = 'queued' AND j.modality != 'video' "
                        "ORDER BY j.created_at LIMIT ?",
                        (max(16, img_cap * 4),),
                    )
                )
            if vid_cap > 0:
                rows.extend(
                    db.rows(
                        conn,
                        select_sql
                        + "WHERE j.status = 'queued' AND j.modality = 'video' "
                        "ORDER BY j.created_at LIMIT ?",
                        (max(16, vid_cap * 4),),
                    )
                )
        # Preserve strict chronological FIFO across image & video jobs sharing a serial channel.
        rows.sort(key=lambda r: (r.get("created_at") or "", r["id"]))
        for row in rows:
            job_id = row["id"]
            modality = row.get("modality") or "image"
            if job_id in self._running:
                continue
            if modality == "video":
                if vid_cap <= 0:
                    continue
            else:
                if img_cap <= 0:
                    continue
            ch_id = str(row.get("eff_channel_id") or "")
            ch_limit = self._channel_limit(
                row.get("channel_protocol"), row.get("channel_max_concurrency")
            )
            if ch_id and ch_limit is not None and running_by_channel.get(ch_id, 0) >= ch_limit:
                continue
            if modality == "video":
                vid_cap -= 1
            else:
                img_cap -= 1
            if ch_id:
                running_by_channel[ch_id] = running_by_channel.get(ch_id, 0) + 1
            task = asyncio.create_task(self._run(job_id), name=f"job-{job_id}")
            self._running[job_id] = task
            self._running_modality[job_id] = modality
            self._running_channel[job_id] = ch_id

            def _cleanup(_task, jid=job_id) -> None:
                self._running.pop(jid, None)
                self._running_modality.pop(jid, None)
                self._running_channel.pop(jid, None)

            task.add_done_callback(_cleanup)

    # ── execution ──────────────────────────────────────────────────────────
    async def _run(self, job_id: str) -> None:
        with db.connect() as conn:
            job = db.one(
                conn,
                "SELECT j.modality, "
                "COALESCE(NULLIF(j.channel_id, ''), m.channel_id, '') AS eff_channel_id, "
                "c.protocol AS channel_protocol, "
                "c.max_concurrency AS channel_max_concurrency "
                "FROM jobs j "
                "LEFT JOIN models m ON m.id = j.model_id "
                "LEFT JOIN channels c ON c.id = COALESCE(NULLIF(j.channel_id, ''), m.channel_id) "
                "WHERE j.id = ?",
                (job_id,),
            )
        if not job:
            return
        gate = self._video_gate if job["modality"] == "video" else self._image_gate
        ch_id = str(job.get("eff_channel_id") or "")
        ch_limit = self._channel_limit(
            job.get("channel_protocol"), job.get("channel_max_concurrency")
        )
        async with contextlib.AsyncExitStack() as stack:
            if ch_id and ch_limit is not None:
                await stack.enter_async_context(self._get_channel_gate(ch_id, ch_limit))
            await stack.enter_async_context(gate)
            try:
                await self._execute(job_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - defensive
                with db.connect() as conn:
                    _set(
                        conn,
                        job_id,
                        status="failed",
                        error=f"内部错误：{exc}",
                        finished_at=db.now(),
                    )
                traceback.print_exc()

    async def _execute(self, job_id: str) -> None:
        with db.connect() as conn:
            job = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
            if not job or job["status"] != "queued":
                return
            claimed = conn.execute(
                "UPDATE jobs SET status='submitting', started_at=COALESCE(started_at, ?), stage='准备请求' "
                "WHERE id = ? AND status = 'queued'",
                (db.now(), job_id),
            ).rowcount
            if not claimed:
                return
            request = db.loads(job["request"], {})
            request.setdefault("modality", job["modality"])
            model = router.load_model(conn, job["model_id"])

        check_refs = [
            RefImage(
                name=str(ref.get("name") or "reference"),
                role=str(ref.get("role") or "reference"),
            )
            for ref in (request.get("refs") or [])
            if isinstance(ref, dict)
        ]
        req = router.build_request(
            upstream_model=model["upstream_model"],
            prompt=request.get("prompt", ""),
            negative=request.get("negative", ""),
            refs=check_refs,
            count=int(request.get("count", 1)),
            params=request.get("params", {}),
        )
        if job["upstream_job_id"]:
            await self._resume_poll(job_id, job, model, req, request)
            return

        try:
            with db.connect() as conn:
                router.check(conn, model, req)
        except Unsupported as exc:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=exc.message, finished_at=db.now())
            return

        def _prep_refs_and_key():
            with db.connect() as conn:
                refs_local = _resolve_refs(conn, request.get("refs", []), job["modality"])
                key_local = router.pick_key(conn, model["channel_id"]) if router.needs_key(model) else None
            return refs_local, key_local

        try:
            refs, key = await asyncio.to_thread(_prep_refs_and_key)
        except (Unsupported, OSError) as exc:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=str(exc), finished_at=db.now())
            return

        if router.needs_key(model) and not key:
            with db.connect() as conn:
                _set(
                    conn,
                    job_id,
                    status="failed",
                    stage="失败",
                    error="该渠道没有可用密钥（缺失或全部冷却中）",
                    finished_at=db.now(),
                )
            return

        try:
            req.mask = await asyncio.to_thread(_load_mask, request)
        except (Unsupported, OSError) as exc:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=str(exc), finished_at=db.now())
            return
        if req.mask and len(refs) != 1:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error="局部重绘需要且只需要一张源图", finished_at=db.now())
            return
        req.mask = await asyncio.to_thread(_align_mask, refs, req.mask)
        req.refs = refs
        try:
            with db.connect() as conn:
                router.check(conn, model, req)
        except Unsupported as exc:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=exc.message, finished_at=db.now())
            return

        if self._canceled(job_id):
            with db.connect() as conn:
                _set(conn, job_id, status="canceled", stage="已取消", finished_at=db.now())
            return

        target = router.target(model)
        await self._attempt_once(job_id, target, req, refs, request, key)

    async def _attempt_once(
        self,
        job_id: str,
        target: router.Target,
        req,
        refs: list[RefImage],
        request: dict[str, Any],
        key: dict | None,
    ) -> str | ProviderError:
        provider_req = router.build_request(
            upstream_model=target.upstream_model,
            prompt=req.prompt,
            negative=req.negative,
            refs=refs,
            count=req.count,
            params=req.params,
            mask=req.mask,
        )
        await self._set_async(job_id, stage=f"提交到 {target.channel_name}", progress=0.05)
        key_secret = crypto.decrypt(key["secret"]) if key else ""
        key_id = key["id"] if key else None
        with db.connect() as conn:
            _set(conn, job_id, channel_id=target.channel_id, channel_name=target.channel_name, key_id=key_id)
            _attempt(
                conn,
                job_id,
                {
                    "phase": "submit",
                    "channel": target.channel_name,
                    "model": target.upstream_model,
                    "key": key["label"] if key else "",
                },
            )

        ctx = ProviderContext(
            client=self._client,  # type: ignore[arg-type]
            base_url=target.base_url,
            api_key=key_secret,
            headers=target.headers,
            request=provider_req,
            overrides=target.overrides,
            modality=request.get("modality", "image"),
            timeout=float(target.overrides.get("timeout", 600 if request.get("modality") == "video" else 240)),
        )
        try:
            result = await target.adapter.submit(ctx)
        except ProviderError as exc:
            with db.connect() as conn:
                _attempt(
                    conn,
                    job_id,
                    {
                        "phase": "error",
                        "channel": target.channel_name,
                        "kind": exc.kind,
                        "message": exc.message,
                    },
                )
                if exc.kind in {"auth", "quota"}:
                    router.record_key_failure(conn, key_id, exc)
            if exc.ambiguous:
                with db.connect() as conn:
                    _set(
                        conn,
                        job_id,
                        status="uncertain",
                        stage="待核对",
                        error=exc.message,
                        finished_at=db.now(),
                    )
                return "stop"
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=exc.message, finished_at=db.now())
            return "stop"
        except Exception as exc:  # unexpected adapter bug or transport error
            error = _transport_error(exc)
            with db.connect() as conn:
                _attempt(
                    conn,
                    job_id,
                    {"phase": "error", "channel": target.channel_name, "kind": error.kind, "message": error.message},
                )
            if error.ambiguous:
                with db.connect() as conn:
                    _set(conn, job_id, status="uncertain", stage="待核对", error=error.message, finished_at=db.now())
                return "stop"
            with db.connect() as conn:
                _set(conn, job_id, status="failed", stage="失败", error=error.message, finished_at=db.now())
            return "stop"

        with db.connect() as conn:
            router.record_key_success(conn, key_id)
        if result.outputs:
            await self._finish(job_id, target, request, result.outputs, result.external_url)
            return "done"
        if not result.upstream_id:
            with db.connect() as conn:
                _set(conn, job_id, status="failed", error="上游没有返回任务编号", finished_at=db.now())
            return "stop"
        with db.connect() as conn:
            raw_progress = result.raw.get("progress")
            progress = raw_progress / 100 if isinstance(raw_progress, (int, float)) else 0.15
            _set(
                conn,
                job_id,
                status="running",
                stage="上游生成中",
                progress=max(0.15, progress),
                upstream_job_id=result.upstream_id,
                external_url=result.external_url,
            )
        await self._poll_until_done(job_id, target, request, result)
        return "done"

    # ── polling ────────────────────────────────────────────────────────────
    async def _resume_poll(self, job_id, job, model, req, request) -> None:
        with db.connect() as conn:
            key = db.one(conn, "SELECT * FROM channel_keys WHERE id = ?", (job["key_id"],)) if job["key_id"] else None
        target = router.target(model)
        ctx = ProviderContext(
            client=self._client,  # type: ignore[arg-type]
            base_url=target.base_url,
            api_key=crypto.decrypt(key["secret"]) if key else "",
            headers=target.headers,
            request=req,
            overrides=target.overrides,
            modality=job["modality"],
            timeout=300.0,
        )
        handle = SubmitResult(upstream_id=job["upstream_job_id"])
        await self._poll_loop(job_id, target, request, handle, ctx)

    async def _poll_until_done(self, job_id, target, request, result) -> None:
        with db.connect() as conn:
            job = db.one(conn, "SELECT modality FROM jobs WHERE id = ?", (job_id,))
            key = db.one(conn, "SELECT * FROM channel_keys WHERE id = (SELECT key_id FROM jobs WHERE id=?)", (job_id,))
        modality = job["modality"] if job else "image"
        req = router.build_request(
            upstream_model=target.upstream_model,
            prompt=request.get("prompt", ""),
            negative=request.get("negative", ""),
            refs=[],
            count=int(request.get("count", 1)),
            params=request.get("params", {}),
        )
        ctx = ProviderContext(
            client=self._client,  # type: ignore[arg-type]
            base_url=target.base_url,
            api_key=crypto.decrypt(key["secret"]) if key else "",
            headers=target.headers,
            request=req,
            overrides=target.overrides,
            modality=modality,
            timeout=300.0,
        )
        await self._poll_loop(job_id, target, request, result, ctx)

    async def _poll_loop(self, job_id, target, request, handle, ctx) -> None:
        started = asyncio.get_event_loop().time()
        interval = max(2.0, float(handle.poll_after or 3.0))
        timeout = POLL_TIMEOUT.get(request.get("modality", "image"), 1800)
        consecutive_errors = 0
        while True:
            if self._canceled(job_id):
                with contextlib.suppress(Exception):
                    await target.adapter.cancel(ctx, handle)
                with db.connect() as conn:
                    _set(conn, job_id, status="canceled", stage="已取消", finished_at=db.now())
                return
            if asyncio.get_event_loop().time() - started > timeout:
                with db.connect() as conn:
                    _set(
                        conn,
                        job_id,
                        status="uncertain",
                        stage="超时",
                        error="上游长时间未完成，任务编号已保留，可稍后继续查询",
                        finished_at=db.now(),
                    )
                return
            await asyncio.sleep(interval)
            try:
                polled = await target.adapter.poll(ctx, handle)
                consecutive_errors = 0
            except Exception as raw_exc:
                exc = raw_exc if isinstance(raw_exc, ProviderError) else _transport_error(raw_exc)
                consecutive_errors += 1
                with db.connect() as conn:
                    _attempt(conn, job_id, {"phase": "poll_error", "message": exc.message, "kind": exc.kind})
                retryable_poll = exc.kind in ("network", "connect", "quota") or exc.status in (
                    429, 500, 502, 503, 504
                )
                if retryable_poll and consecutive_errors < 12:
                    interval = min(interval * 1.4, 20.0)
                    continue
                with db.connect() as conn:
                    _set(
                        conn,
                        job_id,
                        status="uncertain" if retryable_poll else "failed",
                        stage="待核对" if retryable_poll else "失败",
                        error=exc.message,
                        finished_at=db.now(),
                    )
                return
            if polled.failed:
                with db.connect() as conn:
                    _set(
                        conn,
                        job_id,
                        status="failed",
                        stage="上游失败",
                        error=polled.error or "上游任务失败",
                        finished_at=db.now(),
                    )
                return
            if polled.done:
                await self._finish(job_id, target, request, polled.outputs, polled.external_url)
                return
            with db.connect() as conn:
                _set(conn, job_id, stage="上游生成中", progress=min(0.95, max(0.15, polled.progress or 0.2)))
            interval = min(interval * 1.15, 8.0)

    # ── finishing ──────────────────────────────────────────────────────────
    async def _finish(self, job_id, target, request, outputs, external_url=None) -> None:
        with db.connect() as conn:
            existing_assets = [
                r["id"] for r in db.rows(conn, "SELECT id FROM assets WHERE job_id = ?", (job_id,))
            ]
            if existing_assets:
                _set(
                    conn,
                    job_id,
                    status="succeeded",
                    stage="完成",
                    progress=1.0,
                    finished_at=db.now(),
                    error=None,
                )
                return
            _set(conn, job_id, status="downloading", stage="保存结果中", progress=0.96)
        assets: list[str] = []
        refs_snapshot = _refs_snapshot(request.get("refs", []))
        source_id = (request.get("options") or {}).get("source_asset_id")
        parent_id = root_id = None
        source_base_version = 0
        if source_id:
            with db.connect() as conn:
                source = db.one(conn, "SELECT * FROM assets WHERE id = ?", (source_id,))
                if source:
                    parent_id = source["id"]
                    root_id = source.get("root_id") or source["id"]
                    source_base_version = int(source.get("version") or 1) if root_id == source["id"] else 0
        allow_private = config.ALLOW_LOCAL_UPSTREAMS and net.is_local_or_private_url(target.base_url)
        download_errors: list[str] = []
        for index, output in enumerate(outputs):
            data = output.data
            if not data and output.url:
                try:
                    client = self._client or httpx.AsyncClient(timeout=180, follow_redirects=False)
                    owns_client = self._client is None
                    try:
                        data, _mime, _final = await net.stream_download(
                            client,
                            output.url,
                            max_bytes=config.MAX_ASSET_BYTES,
                            timeout=180.0,
                            allow_private=allow_private,
                            error_cls=ProviderError,
                            label="生成结果",
                        )
                    finally:
                        if owns_client:
                            await client.aclose()
                except ProviderError as exc:
                    download_errors.append(exc.message)
                    continue
            if not data:
                continue
            kind = output.kind
            record = await asyncio.to_thread(storage.save_output, data, kind, output.mime)
            if kind == "video" and not record.get("duration_ms"):
                try:
                    seconds = float(str(request.get("params", {}).get("duration") or 0))
                except (TypeError, ValueError):
                    seconds = 0
                if seconds > 0:
                    record["duration_ms"] = int(seconds * 1000)
            asset_id = db.new_id()
            asset_root = root_id or asset_id
            asset_project_id = request.get("project_id") or None
            asset_folder_id = request.get("folder_id") or None
            created_at = db.now()
            try:
                with db.connect() as conn:
                    if root_id:
                        conn.execute("BEGIN IMMEDIATE")
                        existing_max = int(
                            db.scalar(
                                conn,
                                "SELECT COALESCE(MAX(version), 0) FROM assets WHERE root_id = ?",
                                (root_id,),
                            )
                            or 0
                        )
                        asset_version = max(existing_max, source_base_version) + 1
                    else:
                        asset_version = 1
                    if not asset_project_id and parent_id:
                        parent_row = db.one(
                            conn, "SELECT project_id, folder_id FROM assets WHERE id = ?", (parent_id,)
                        )
                        if parent_row:
                            asset_project_id = parent_row.get("project_id")
                            asset_folder_id = parent_row.get("folder_id")
                    conn.execute(
                        """
                        INSERT INTO assets
                          (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
                           job_id, prompt, negative, model_id, model_name, channel_name, params, origin, meta,
                           parent_id, root_id, tool, version, project_id, folder_id, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'generated', ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            asset_id,
                            kind,
                            record["path"],
                            record.get("thumb_path"),
                            record.get("thumb_path") if kind == "video" else None,
                            record.get("width"),
                            record.get("height"),
                            record.get("duration_ms"),
                            record.get("bytes"),
                            job_id,
                            request.get("prompt", ""),
                            request.get("negative", ""),
                            request.get("model_id"),
                            request.get("model_name", ""),
                            target.channel_name,
                            db.dumps(request.get("params", {})),
                            db.dumps(
                                {
                                    "ratio": request.get("params", {}).get("aspect_ratio"),
                                    "refs": len(refs_snapshot),
                                    "refs_snapshot": refs_snapshot,
                                    "channel": target.channel_name,
                                    "upstream_model": target.upstream_model,
                                    "tool": request.get("tool", ""),
                                    "options": request.get("options", {}),
                                    "source_asset_id": source_id,
                                }
                            ),
                            parent_id,
                            asset_root,
                            request.get("tool", ""),
                            asset_version,
                            asset_project_id,
                            asset_folder_id,
                            created_at,
                        ),
                    )
                    if asset_project_id:
                        conn.execute(
                            "UPDATE projects SET updated_at = ? WHERE id = ?",
                            (created_at, asset_project_id),
                        )
                    shot_id = request.get("shot_id")
                    if shot_id:
                        shot_row = db.one(
                            conn, "SELECT id, hero_asset_id FROM storyboard_shots WHERE id = ?", (shot_id,)
                        )
                        if shot_row:
                            if kind == "audio":
                                role = "audio"
                            elif kind == "video":
                                role = "video"
                            else:
                                role = "keyframe"
                            conn.execute(
                                """
                                INSERT INTO shot_assets(shot_id, asset_id, role, created_at)
                                VALUES (?, ?, ?, ?)
                                ON CONFLICT(shot_id, asset_id) DO UPDATE SET role = excluded.role
                                """,
                                (shot_id, asset_id, role, created_at),
                            )
                            if kind == "audio":
                                conn.execute(
                                    "UPDATE storyboard_shots SET audio_asset_id = ?, updated_at = ? WHERE id = ?",
                                    (asset_id, created_at, shot_id),
                                )
                            elif not shot_row.get("hero_asset_id") or kind == "video":
                                conn.execute(
                                    "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
                                    (asset_id, created_at, shot_id),
                                )
                    entity_id = request.get("entity_id")
                    entity_slot = request.get("entity_slot") or "primary"
                    if entity_id and kind == "image":
                        col = "sheet_asset_id" if entity_slot == "sheet" else "primary_asset_id"
                        conn.execute(
                            f"UPDATE project_entities SET {col} = ?, updated_at = ? WHERE id = ?",
                            (asset_id, created_at, entity_id),
                        )
                    grid_split = request.get("grid_split")
                    if isinstance(grid_split, dict) and kind == "image":
                        g_rows = int(grid_split.get("rows") or 0)
                        g_cols = int(grid_split.get("cols") or 0)
                        g_shot_ids = [str(x) for x in (grid_split.get("shot_ids") or []) if x]
                        src_path = storage.resolve_media(record["path"])
                        if src_path and 1 <= g_rows <= 3 and 1 <= g_cols <= 3 and g_shot_ids:
                            try:
                                cells = list(range(min(len(g_shot_ids), g_rows * g_cols)))
                                crops = storage.split_image(
                                    src_path, g_rows, g_cols, cells, trim_borders=True
                                )
                                for cell_idx, cell_bytes in crops:
                                    target_sid = g_shot_ids[cell_idx]
                                    shot_row = db.one(
                                        conn,
                                        "SELECT id, hero_asset_id FROM storyboard_shots WHERE id = ?",
                                        (target_sid,),
                                    )
                                    if not shot_row:
                                        continue
                                    cell_rec = storage.save_output(cell_bytes, "image")
                                    cell_asset_id = db.new_id()
                                    r_i, c_i = divmod(cell_idx, g_cols)
                                    conn.execute(
                                        """
                                        INSERT INTO assets
                                          (id, kind, path, thumb_path, width, height, bytes, job_id, prompt,
                                           model_id, model_name, channel_name, params, origin, meta,
                                           parent_id, root_id, tool, version, project_id, folder_id, created_at)
                                        VALUES (?, 'image', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'split', ?, ?, ?, 'storyboard_grid_split', 1, ?, ?, ?)
                                        """,
                                        (
                                            cell_asset_id,
                                            cell_rec["path"],
                                            cell_rec.get("thumb_path"),
                                            cell_rec.get("width"),
                                            cell_rec.get("height"),
                                            cell_rec.get("bytes"),
                                            job_id,
                                            request.get("prompt", ""),
                                            request.get("model_id"),
                                            request.get("model_name", ""),
                                            target.channel_name,
                                            db.dumps(request.get("params", {})),
                                            db.dumps(
                                                {
                                                    "source_asset_id": asset_id,
                                                    "grid": {
                                                        "rows": g_rows,
                                                        "columns": g_cols,
                                                        "row": r_i,
                                                        "col": c_i,
                                                        "index": cell_idx,
                                                    },
                                                    "shot_id": target_sid,
                                                }
                                            ),
                                            asset_id,
                                            asset_id,
                                            asset_project_id,
                                            asset_folder_id,
                                            created_at,
                                        ),
                                    )
                                    conn.execute(
                                        """
                                        INSERT INTO shot_assets(shot_id, asset_id, role, created_at)
                                        VALUES (?, ?, 'keyframe', ?)
                                        ON CONFLICT(shot_id, asset_id) DO UPDATE SET role = excluded.role
                                        """,
                                        (target_sid, cell_asset_id, created_at),
                                    )
                                    hero_row = (
                                        db.one(conn, "SELECT kind FROM assets WHERE id = ?", (shot_row["hero_asset_id"],))
                                        if shot_row.get("hero_asset_id")
                                        else None
                                    )
                                    if not hero_row or hero_row.get("kind") != "video":
                                        conn.execute(
                                            "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
                                            (cell_asset_id, created_at, target_sid),
                                        )
                            except Exception:
                                # Keep the full grid image even if automatic split fails
                                pass
                    canvas_id = request.get("canvas_id")
                    canvas_node_id = request.get("canvas_node_id")
                    if canvas_id and canvas_node_id:
                        c_row = db.one(conn, "SELECT nodes FROM canvases WHERE id = ?", (canvas_id,))
                        if c_row:
                            c_nodes = db.loads(c_row.get("nodes"), [])
                            changed = False
                            for node in c_nodes:
                                if isinstance(node, dict) and node.get("id") == canvas_node_id:
                                    nd = dict(node.get("data") or {})
                                    nd["output_asset_id"] = asset_id
                                    node["data"] = nd
                                    changed = True
                                    break
                            if changed:
                                conn.execute(
                                    "UPDATE canvases SET nodes = ?, updated_at = ? WHERE id = ?",
                                    (db.dumps(c_nodes), created_at, canvas_id),
                                )
                    if refs_snapshot:
                        lineage.record_refs(conn, asset_id, refs_snapshot, created_at=created_at)
            except Exception:
                storage.delete_files(record.get("path"), record.get("thumb_path"))
                raise
            assets.append(asset_id)

        req = router.build_request(
            upstream_model=target.upstream_model,
            prompt=request.get("prompt", ""),
            negative=request.get("negative", ""),
            refs=[],
            count=len(assets) if assets else int(request.get("count", 1)),
            params=request.get("params", {}),
        )
        amount = router.quote_price(target.price, req) or 0.0
        currency = str(target.price.get("currency", "CNY"))
        with db.connect() as conn:
            if download_errors:
                _attempt(conn, job_id, {"phase": "download_error", "errors": download_errors[:5]})
            if assets:
                _set(
                    conn,
                    job_id,
                    status="succeeded",
                    stage="完成",
                    progress=1.0,
                    price=amount,
                    currency=currency,
                    external_url=external_url,
                    finished_at=db.now(),
                    error=None,
                )
                _attempt(conn, job_id, {"phase": "succeeded", "assets": len(assets)})
            else:
                reason = download_errors[0] if download_errors else "没有可保存的生成结果"
                _set(
                    conn,
                    job_id,
                    status="failed",
                    stage="失败",
                    error=reason,
                    finished_at=db.now(),
                )

    # ── helpers ────────────────────────────────────────────────────────────
    def _canceled(self, job_id: str) -> bool:
        with db.connect() as conn:
            row = db.one(conn, "SELECT canceled, status FROM jobs WHERE id = ?", (job_id,))
        return bool(row and row["canceled"])

    async def _set_async(self, job_id: str, **fields: Any) -> None:
        with db.connect() as conn:
            _set(conn, job_id, **fields)

    async def retry(self, job_id: str) -> None:
        if job_id in self._running:
            raise ValueError("任务正在运行中，无法重试")
        with db.connect() as conn:
            updated = conn.execute(
                """
                UPDATE jobs
                SET status='queued', stage='重新排队', progress=0, error=NULL,
                    canceled=0, upstream_job_id=NULL, started_at=NULL, finished_at=NULL
                WHERE id = ? AND status IN ('failed', 'canceled', 'uncertain')
                """,
                (job_id,),
            ).rowcount
            if not updated:
                row = db.one(conn, "SELECT id FROM jobs WHERE id = ?", (job_id,))
                if not row:
                    raise KeyError(job_id)
                raise ValueError("当前任务状态不允许重试")
            _attempt(conn, job_id, {"phase": "requeued", "message": "手动重试"})

    async def resume(self, job_id: str) -> None:
        """Resume polling an uncertain job without re-submitting upstream."""
        if job_id in self._running:
            raise ValueError("任务正在运行中，无需恢复")
        with db.connect() as conn:
            updated = conn.execute(
                """
                UPDATE jobs
                SET status='queued', stage='恢复轮询', error=NULL, canceled=0, finished_at=NULL
                WHERE id = ? AND status = 'uncertain' AND upstream_job_id IS NOT NULL
                """,
                (job_id,),
            ).rowcount
            if not updated:
                row = db.one(conn, "SELECT id FROM jobs WHERE id = ?", (job_id,))
                if not row:
                    raise KeyError(job_id)
                raise ValueError("当前任务状态不允许恢复轮询")
            _attempt(conn, job_id, {"phase": "resumed", "message": "手动恢复查询"})


runner = JobRunner()
