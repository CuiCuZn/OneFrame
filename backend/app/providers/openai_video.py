"""OpenAI Videos compatible protocol (``/videos`` task + content download)."""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from ..errors import ProviderError, Unsupported
from .base import (
    Adapter,
    GenRequest,
    Output,
    PollResult,
    ProviderContext,
    SubmitResult,
    mime_for,
    parse_json,
    pick,
    raise_for_status,
)

VIDEO_SIZES = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080)}


def _absolute(base_url: str, url: str) -> str:
    if url.startswith(("http://", "https://")):
        return url
    parts = urlsplit(base_url)
    if url.startswith("/"):
        return f"{parts.scheme}://{parts.netloc}{url}"
    return f"{base_url.rstrip('/')}/{url.lstrip('/')}"


def _video_url(payload: dict) -> str:
    for path in (
        "result.url",
        "video.url",
        "output.url",
        "data.0.url",
        "outputs.0.url",
        "url",
        "video_url",
        "result.video_url",
    ):
        value = pick(payload, path)
        if isinstance(value, str) and value:
            return value
    return ""


def _video_size(params: dict) -> str | None:
    size = params.get("size")
    if size:
        return str(size)
    aspect = str(params.get("aspect_ratio") or "")
    resolution = str(params.get("resolution") or "").lower()
    if not resolution and aspect:
        resolution = "720p"
    if resolution in VIDEO_SIZES:
        width, height = VIDEO_SIZES[resolution]
        if aspect == "1:1":
            side = min(width, height)
            return f"{side}x{side}"
        if aspect in ("9:16", "3:4"):
            width, height = height, width
        return f"{width}x{height}"
    return None


DONE = {"completed", "succeeded", "success", "done"}
FAILED = {"failed", "error", "cancelled", "canceled", "expired"}
RUNNING = {"queued", "pending", "in_progress", "processing", "running", "submitted"}


class OpenAIVideoAdapter(Adapter):
    protocol = "openai_video"
    label = "OpenAI Videos 兼容"
    modalities = {"video"}
    supports_reference = True
    supports_video = True
    param_keys = ("size", "seconds", "duration", "resolution", "aspect_ratio", "seed")
    about = (
        "标准 /v1/videos 异步任务协议：提交后返回任务 id，轮询状态，完成后从 "
        "/v1/videos/{id}/content 下载。支持一张首帧参考图（multipart input_reference）。"
    )

    def validate(self, req: GenRequest) -> None:
        super().validate(req)
        if req.count != 1:
            raise Unsupported("视频任务每次只能生成一个")
        if len(req.refs) > 1:
            raise Unsupported("OpenAI Videos 协议一次只接受一张首帧参考图")

    async def submit(self, ctx: ProviderContext) -> SubmitResult:
        req = ctx.request
        headers = {**ctx.headers, "Authorization": f"Bearer {ctx.api_key}"}
        seconds = req.params.get("seconds") or req.params.get("duration")
        size = _video_size(req.params)
        base = {"model": req.model, "prompt": req.prompt}
        if seconds:
            base["seconds"] = str(seconds)
        if size:
            base["size"] = str(size)
        if req.params.get("seed") not in (None, ""):
            base["seed"] = str(req.params["seed"])
        if req.negative:
            base["negative_prompt"] = req.negative

        if req.refs:
            ref = req.refs[0]
            if not ref.data:
                raise ProviderError("首帧参考图内容为空", kind="params", retryable=False)
            form = {k: v for k, v in base.items()}
            ref_mime = ref.mime or "image/png"
            ext = ".jpg" if ref_mime == "image/jpeg" else ".webp" if ref_mime == "image/webp" else ".png"
            resp = await ctx.client.post(
                ctx.url("/videos"),
                headers=headers,
                data=form,
                files={"input_reference": (f"reference{ext}", ref.data, ref_mime)},
                timeout=ctx.timeout,
            )
        else:
            resp = await ctx.client.post(
                ctx.url("/videos"), headers=headers, json=base, timeout=ctx.timeout
            )
        raise_for_status(resp, "视频提交")
        payload = parse_json(resp, "解析视频任务")
        job_id = payload.get("id") or payload.get("task_id") or payload.get("video_id")
        status = str(payload.get("status", "queued")).lower()
        if status in FAILED:
            err = payload.get("error")
            message = err.get("message") if isinstance(err, dict) else err
            raise ProviderError(str(message) if message else f"视频任务被上游拒绝（{status}）", kind="upstream", retryable=False)
        if status in DONE:
            output, external = await self._output_from_payload(ctx, payload, job_id)
            return SubmitResult(outputs=[output], raw=payload, external_url=external)
        if not job_id:
            raise ProviderError("视频服务没有返回任务编号", kind="upstream")
        return SubmitResult(upstream_id=str(job_id), poll_after=4.0, raw=payload)

    async def poll(self, ctx: ProviderContext, handle: SubmitResult) -> PollResult:
        headers = {**ctx.headers, "Authorization": f"Bearer {ctx.api_key}"}
        try:
            resp = await ctx.client.get(
                ctx.url(f"/videos/{handle.upstream_id}"), headers=headers, timeout=60
            )
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"查询视频任务网络异常：{type(exc).__name__}", kind="network", retryable=True
            ) from exc
        raise_for_status(resp, "查询视频任务")
        payload = parse_json(resp, "解析视频任务")
        status = str(payload.get("status", "")).lower()
        raw_progress = payload.get("progress")
        progress = float(raw_progress) / 100 if isinstance(raw_progress, (int, float)) else 0.0
        if status in FAILED:
            err = payload.get("error")
            message = err.get("message") if isinstance(err, dict) else err
            return PollResult(failed=True, error=str(message) if message else f"上游视频任务状态：{status}")
        if status in DONE:
            output, external = await self._output_from_payload(ctx, payload, handle.upstream_id)
            return PollResult(
                done=True, outputs=[output], progress=1.0, raw=payload, external_url=external
            )
        if status and status not in RUNNING:
            raise ProviderError(f"视频服务返回未知状态：{status}", kind="upstream", retryable=False)
        return PollResult(progress=max(0.05, progress), raw=payload)

    async def _output_from_payload(
        self, ctx: ProviderContext, payload: dict, video_id: str | None
    ) -> tuple[Output, str | None]:
        """Prefer an explicit result URL from the task; fall back to /content."""

        url = _video_url(payload)
        if url:
            absolute = _absolute(ctx.base_url, url)
            try:
                return await self._fetch_media(ctx, absolute), absolute
            except ProviderError:
                # Some relays return a URL that still needs the content endpoint.
                pass
        return await self._download(ctx, video_id), None

    async def _fetch_media(self, ctx: ProviderContext, url: str) -> Output:
        auth_headers = {**ctx.headers}
        if ctx.api_key:
            auth_headers["Authorization"] = f"Bearer {ctx.api_key}"
        data = await self.fetch_bytes(
            ctx,
            url,
            auth_headers=auth_headers,
            auth_origin=ctx.base_url,
        )
        return Output(data=data, kind="video", mime="video/mp4")

    async def _download(self, ctx: ProviderContext, video_id: str | None) -> Output:
        if not video_id:
            raise ProviderError("视频任务缺少编号，无法下载结果", kind="upstream")
        auth_headers = {**ctx.headers}
        if ctx.api_key:
            auth_headers["Authorization"] = f"Bearer {ctx.api_key}"
        data = await self.fetch_bytes(
            ctx,
            ctx.url(f"/videos/{video_id}/content"),
            auth_headers=auth_headers,
            auth_origin=ctx.base_url,
        )
        return Output(data=data, kind="video", mime=mime_for("video"))
