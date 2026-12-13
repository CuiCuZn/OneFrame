"""Unit tests for D4 Phase 1 (M1): native ComfyUI adapter, presets, probe, and channel concurrency lock."""

from __future__ import annotations

import asyncio
import copy
import io
import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.core import worker
from app.errors import ProviderError, Unsupported
from app.main import app
from app.providers.base import GenRequest, Output, ProviderContext, RefImage, SubmitResult
from app.providers.comfyui import (
    COMFYUI_TELA_H3_I2V_TEMPLATE,
    COMFYUI_TELA_H3_REF2VA_UPSCALE_TEMPLATE,
    COMFYUI_TELA_H3_T2V_TEMPLATE,
    COMFYUI_WAN22_TI2V_TEMPLATE,
    COMFYUI_Z_IMAGE_TURBO_TEMPLATE,
    ComfyUIAdapter,
    resolve_dimensions,
    resolve_frames,
    resolve_megapixels,
)


def _png_bytes(size=(64, 64), color=(80, 140, 210)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def test_comfyui_dimensions_and_frames_alignment():
    # Image alignment to 32px
    assert resolve_dimensions("image", {"aspect_ratio": "1:1", "resolution": "1K"}, {"align": 32}) == (1024, 1024)
    assert resolve_dimensions("image", {"aspect_ratio": "16:9", "resolution": "1K"}, {"align": 32}) == (1024, 576)
    assert resolve_dimensions("image", {"aspect_ratio": "9:16", "resolution": "1K"}, {"align": 32}) == (576, 1024)
    assert resolve_dimensions(
        "image", {"aspect_ratio": "16:9", "resolution": "2K"}, {"align": 32, "max_side": 1024}
    ) == (1024, 576)

    # Video alignment to 32px
    assert resolve_dimensions("video", {"aspect_ratio": "16:9", "resolution": "480p"}, {"align": 32}) == (832, 480)
    assert resolve_dimensions("video", {"aspect_ratio": "9:16", "resolution": "480p"}, {"align": 32}) == (480, 832)
    assert resolve_dimensions("video", {"aspect_ratio": "16:9", "resolution": "720p"}, {"align": 32}) == (1280, 704)

    # Video frames 4k+1 alignment + safety cap
    cfg = {"fps": 24, "default_frames": 49, "min_frames": 17, "max_frames": 81}
    assert resolve_frames({}, cfg) == (49, 24)
    assert resolve_frames({"duration": "2"}, cfg) == (49, 24)
    assert resolve_frames({"duration": "3"}, cfg) == (73, 24)
    assert resolve_frames({"duration": "5"}, cfg) == (81, 24)
    assert resolve_frames({"duration": "0.2"}, cfg) == (17, 24)
    frames, fps = resolve_frames({"duration": "4"}, {**cfg, "max_frames": 121})
    assert fps == 24
    assert (frames - 1) % 4 == 0
    assert frames == 97


@pytest.mark.asyncio
async def test_comfyui_z_image_turbo_submit_poll_and_free_after():
    adapter = ComfyUIAdapter()
    img_bytes = _png_bytes((128, 128), (120, 40, 200))
    captured: dict[str, Any] = {"polls": 0, "freed": False}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/prompt":
            captured["submit"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"prompt_id": "pid-zimg-001", "number": 1})
        if request.method == "GET" and path == "/history/pid-zimg-001":
            captured["polls"] += 1
            if captured["polls"] == 1:
                return httpx.Response(200, json={})
            return httpx.Response(
                200,
                json={
                    "pid-zimg-001": {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "9": {
                                "images": [
                                    {
                                        "filename": "ZImageTurbo_00001_.png",
                                        "subfolder": "OneFrame",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if request.method == "GET" and path == "/queue":
            return httpx.Response(
                200,
                json={"queue_running": [[1, "pid-zimg-001", {}, {}, []]], "queue_pending": []},
            )
        if request.method == "GET" and path == "/view":
            captured["view_params"] = dict(request.url.params)
            return httpx.Response(200, content=img_bytes, headers={"content-type": "image/png"})
        if request.method == "POST" and path == "/free":
            captured["freed"] = True
            return httpx.Response(200, json={})
        return httpx.Response(404)

    cfg = copy.deepcopy(COMFYUI_Z_IMAGE_TURBO_TEMPLATE)
    cfg["free_memory_after"] = True
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="image",
            overrides={"comfyui": cfg},
            request=GenRequest(
                model="z_image_turbo_int8_convrot.safetensors",
                prompt="一只坐在窗台上的橘猫，胶片质感",
                count=2,
                params={"aspect_ratio": "16:9", "resolution": "1K", "seed": 42},
            ),
        )
        sub = await adapter.submit(ctx)
        assert sub.upstream_id == "pid-zimg-001"
        wf = captured["submit"]["prompt"]
        assert wf["28"]["inputs"]["unet_name"] == "z_image_turbo_int8_convrot.safetensors"
        assert wf["27"]["inputs"]["text"] == "一只坐在窗台上的橘猫，胶片质感"
        assert wf["13"]["inputs"]["width"] == 1024
        assert wf["13"]["inputs"]["height"] == 576
        assert wf["13"]["inputs"]["batch_size"] == 2
        assert wf["3"]["inputs"]["seed"] == 42

        # Poll 1: still running in queue
        p1 = await adapter.poll(ctx, sub)
        assert p1.done is False
        assert p1.failed is False
        assert p1.progress >= 0.4

        # Poll 2: finished & downloaded
        p2 = await adapter.poll(ctx, sub)
        assert p2.done is True
        assert len(p2.outputs) == 1
        assert p2.outputs[0].kind == "image"
        assert p2.outputs[0].mime == "image/png"
        assert p2.outputs[0].data == img_bytes
        assert captured["view_params"]["filename"] == "ZImageTurbo_00001_.png"
        assert captured["view_params"]["subfolder"] == "OneFrame"
        assert captured["freed"] is True


@pytest.mark.asyncio
async def test_comfyui_wan22_text_to_video_prunes_load_image_and_detects_mp4():
    adapter = ComfyUIAdapter()
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42fake-video-bytes"
    submitted: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/prompt":
            submitted["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"prompt_id": "pid-wan-t2v"})
        if request.method == "GET" and path == "/history/pid-wan-t2v":
            # Matches ComfyUI v0.42 SaveVideo PreviewVideo output format (images + animated)
            return httpx.Response(
                200,
                json={
                    "pid-wan-t2v": {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "58": {
                                "images": [
                                    {
                                        "filename": "OneFrame_Wan22_00001_.mp4",
                                        "subfolder": "video",
                                        "type": "output",
                                    }
                                ],
                                "animated": [True],
                            }
                        },
                    }
                },
            )
        if request.method == "GET" and path == "/view":
            return httpx.Response(200, content=fake_mp4, headers={"content-type": "video/mp4"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_WAN22_TI2V_TEMPLATE)},
            request=GenRequest(
                model="Wan2.2-TI2V-5B-Q6_K.gguf",
                prompt="黄昏海边悬崖公路，红色敞篷车疾驰",
                count=1,
                params={"duration": "3", "resolution": "480p", "aspect_ratio": "16:9"},
            ),
        )
        sub = await adapter.submit(ctx)
        wf = submitted["body"]["prompt"]
        # Pure T2V must prune LoadImage (56) and unlink start_image on Wan22ImageToVideoLatent (55)
        assert "56" not in wf
        assert "start_image" not in wf["55"]["inputs"]
        assert wf["55"]["inputs"]["width"] == 832
        assert wf["55"]["inputs"]["height"] == 480
        assert wf["55"]["inputs"]["length"] == 73
        assert wf["57"]["inputs"]["fps"] == 24
        assert wf["7"]["inputs"]["text"]  # default_negative populated

        polled = await adapter.poll(ctx, sub)
        assert polled.done is True
        assert len(polled.outputs) == 1
        assert polled.outputs[0].kind == "video"
        assert polled.outputs[0].mime == "video/mp4"
        assert polled.outputs[0].data == fake_mp4


@pytest.mark.asyncio
async def test_comfyui_wan22_i2v_uploads_first_frame_and_frees_on_model_switch():
    adapter = ComfyUIAdapter()
    calls: list[tuple[str, str]] = []
    submitted_prompts: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/free":
            return httpx.Response(200, json={})
        if request.method == "POST" and request.url.path == "/upload/image":
            return httpx.Response(200, json={"name": "hero_frame.png", "subfolder": "inputs", "type": "input"})
        if request.method == "POST" and request.url.path == "/prompt":
            submitted_prompts.append(json.loads(request.content.decode("utf-8"))["prompt"])
            return httpx.Response(200, json={"prompt_id": f"pid-{len(submitted_prompts)}"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # Step 1: submit Z-Image-Turbo
        ctx1 = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="image",
            overrides={"comfyui": copy.deepcopy(COMFYUI_Z_IMAGE_TURBO_TEMPLATE)},
            request=GenRequest(model="z_image_turbo_int8_convrot.safetensors", prompt="首帧"),
        )
        await adapter.submit(ctx1)
        assert ("POST", "/free") not in calls

        # Step 2: switch to Wan 2.2 with a first_frame ref -> should trigger /free + /upload/image
        ref = RefImage(name="hero", mime="image/png", data=_png_bytes(), role="first_frame")
        ctx2 = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_WAN22_TI2V_TEMPLATE)},
            request=GenRequest(
                model="Wan2.2-TI2V-5B-Q6_K.gguf",
                prompt="镜头缓慢推进",
                refs=[ref],
                params={"duration": "2", "resolution": "480p", "aspect_ratio": "16:9"},
            ),
        )
        await adapter.submit(ctx2)

    assert ("POST", "/free") in calls
    assert ("POST", "/upload/image") in calls
    wan_wf = submitted_prompts[1]
    assert "56" in wan_wf
    assert wan_wf["56"]["inputs"]["image"] == "inputs/hero_frame.png"
    assert wan_wf["55"]["inputs"]["start_image"] == ["56", 0]


@pytest.mark.asyncio
async def test_comfyui_error_extraction_and_cancel():
    adapter = ComfyUIAdapter()
    cancel_calls: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/prompt":
            return httpx.Response(
                400,
                json={
                    "error": {"message": "Prompt outputs failed validation"},
                    "node_errors": {
                        "37": {
                            "class_type": "UnetLoaderGGUF",
                            "errors": [{"details": "Value not in list: unet_name: 'missing.gguf'"}],
                        }
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/history/pid-err":
            return httpx.Response(
                200,
                json={
                    "pid-err": {
                        "status": {
                            "status_str": "error",
                            "messages": [
                                [
                                    "execution_error",
                                    {
                                        "node_id": "3",
                                        "node_type": "KSampler",
                                        "exception_message": "CUDA out of memory",
                                    },
                                ]
                            ],
                        }
                    }
                },
            )
        if request.method == "POST" and request.url.path == "/queue":
            cancel_calls.append(("POST", "/queue", json.loads(request.content.decode("utf-8"))))
            return httpx.Response(200, json={})
        if request.method == "GET" and request.url.path == "/queue":
            return httpx.Response(
                200, json={"queue_running": [[1, "pid-cancel", {}, {}, []]], "queue_pending": []}
            )
        if request.method == "POST" and request.url.path == "/interrupt":
            cancel_calls.append(("POST", "/interrupt", json.loads(request.content.decode("utf-8"))))
            return httpx.Response(200, json={})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="image",
            overrides={"comfyui": copy.deepcopy(COMFYUI_Z_IMAGE_TURBO_TEMPLATE)},
            request=GenRequest(model="missing.gguf", prompt="test"),
        )
        with pytest.raises(ProviderError) as exc_info:
            await adapter.submit(ctx)
        assert exc_info.value.kind == "params"
        assert "UnetLoaderGGUF" in exc_info.value.message
        assert "missing.gguf" in exc_info.value.message

        polled = await adapter.poll(ctx, SubmitResult(upstream_id="pid-err"))
        assert polled.failed is True
        assert "KSampler" in polled.error
        assert "CUDA out of memory" in polled.error

        await adapter.cancel(ctx, SubmitResult(upstream_id="pid-cancel"))
        assert ("POST", "/queue", {"delete": ["pid-cancel"]}) in cancel_calls
        assert ("POST", "/interrupt", {"prompt_id": "pid-cancel"}) in cancel_calls


def test_comfyui_channel_test_probe_without_key(monkeypatch):
    def fake_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/system_stats":
            return httpx.Response(
                200,
                json={
                    "system": {"comfyui_version": "0.42.1"},
                    "devices": [
                        {
                            "name": "cuda:0 NVIDIA GeForce RTX 3070 : cudaMallocAsync",
                            "vram_total": 8 * 1024 ** 3,
                            "vram_free": 7 * 1024 ** 3,
                        }
                    ],
                },
            )
        if request.url.path == "/object_info/UNETLoader":
            return httpx.Response(
                200,
                json={
                    "UNETLoader": {
                        "input": {"required": {"unet_name": [["z_image_turbo_int8_convrot.safetensors"]]}}
                    }
                },
            )
        if request.url.path == "/object_info/UnetLoaderGGUF":
            return httpx.Response(
                200,
                json={
                    "UnetLoaderGGUF": {
                        "input": {"required": {"unet_name": [["Wan2.2-TI2V-5B-Q6_K.gguf"]]}}
                    }
                },
            )
        if request.url.path == "/object_info/CheckpointLoaderSimple":
            return httpx.Response(
                200,
                json={
                    "CheckpointLoaderSimple": {
                        "input": {
                            "required": {
                                "ckpt_name": [["Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors"]]
                            }
                        }
                    }
                },
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient

    def patched_async_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(fake_handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr("app.api.channels.httpx.AsyncClient", patched_async_client)

    with TestClient(app) as client:
        created = client.post(
            "/api/channels/preset",
            json={"preset_id": "comfyui_local", "keys": []},
        )
        assert created.status_code == 200, created.text
        channel_id = created.json()["channel"]["id"]

        tested = client.post(f"/api/channels/{channel_id}/test")
        assert tested.status_code == 200, tested.text
        res = tested.json()
        assert res["ok"] is True
        assert "0.42.1" in res["message"]
        assert "8.0 GB" in res["message"]
        assert set(res["models"]) == {
            "z_image_turbo_int8_convrot.safetensors",
            "Wan2.2-TI2V-5B-Q6_K.gguf",
            "Juggernaut-XL_v9_RunDiffusionPhoto_v2.safetensors",
        }


def test_channel_concurrency_lock_serializes_comfyui_image_and_video(monkeypatch):
    """Verify image + video jobs on the same ComfyUI channel never run concurrently,
    while another channel can still execute in parallel."""

    async def noop_tick(self):
        return None

    # Prevent background scheduler from picking up jobs before we drive them deterministically.
    monkeypatch.setattr(worker.JobRunner, "_tick", noop_tick)

    with TestClient(app) as client:
        created = client.post(
            "/api/channels/preset",
            json={"preset_id": "comfyui_local", "keys": []},
        )
        assert created.status_code == 200
        models = created.json()["models"]
        comfy_ch_id = created.json()["channel"]["id"]
        img_model = next(m for m in models if m["modality"] == "image")
        vid_model = next(m for m in models if m["modality"] == "video")

        # Enqueue 2 image jobs + 1 video job on the same ComfyUI channel.
        j1 = client.post("/api/generate", json={"model_id": img_model["id"], "prompt": "图 1"}).json()["job_id"]
        j2 = client.post("/api/generate", json={"model_id": vid_model["id"], "prompt": "视频 1"}).json()["job_id"]
        j3 = client.post("/api/generate", json={"model_id": img_model["id"], "prompt": "图 2"}).json()["job_id"]

        # Also enqueue a mock image job on a separate channel to prove non-ComfyUI isn't blocked.
        all_models = client.get("/api/models").json()
        mock_img = next(m for m in all_models if m["protocol"] == "mock" and m["modality"] == "image")
        j_mock = client.post("/api/generate", json={"model_id": mock_img["id"], "prompt": "其他渠道"}).json()["job_id"]

    in_flight_comfy = 0
    max_in_flight_comfy = 0
    execution_order: list[str] = []

    async def fake_submit(self, ctx: ProviderContext) -> SubmitResult:
        nonlocal in_flight_comfy, max_in_flight_comfy
        in_flight_comfy += 1
        max_in_flight_comfy = max(max_in_flight_comfy, in_flight_comfy)
        execution_order.append(ctx.request.prompt)
        try:
            await asyncio.sleep(0.08)
            if ctx.modality == "video":
                return SubmitResult(
                    outputs=[Output(data=b"\x00\x00\x00\x18ftypmp42", mime="video/mp4", kind="video")]
                )
            return SubmitResult(outputs=[Output(data=_png_bytes(), mime="image/png", kind="image")])
        finally:
            in_flight_comfy -= 1

    monkeypatch.setattr(ComfyUIAdapter, "submit", fake_submit)

    # Restore real _tick for verifying scheduler-level channel throttling.
    monkeypatch.undo()
    monkeypatch.setattr(ComfyUIAdapter, "submit", fake_submit)

    async def run_scheduler_and_lock_check():
        local_runner = worker.JobRunner()
        local_runner._client = httpx.AsyncClient()
        try:
            # One tick should start at most 1 job on ComfyUI AND simultaneously start the mock channel job!
            await local_runner._tick()
            started_comfy = [jid for jid in (j1, j2, j3) if jid in local_runner._running]
            assert len(started_comfy) == 1
            assert j_mock in local_runner._running

            # Wait for tick-1 tasks to finish, then hammer remaining jobs concurrently via _run().
            await asyncio.gather(*list(local_runner._running.values()))
            remaining = [jid for jid in (j1, j2, j3) if jid not in started_comfy]
            assert len(remaining) == 2
            await asyncio.gather(*(local_runner._run(jid) for jid in remaining))
        finally:
            await local_runner._client.aclose()

    asyncio.run(run_scheduler_and_lock_check())

    assert max_in_flight_comfy == 1
    assert len(execution_order) == 3
    with db.connect() as conn:
        statuses = [
            db.scalar(conn, "SELECT status FROM jobs WHERE id = ?", (jid,))
            for jid in (j1, j2, j3, j_mock)
        ]
    assert statuses == ["succeeded", "succeeded", "succeeded", "succeeded"]
    assert worker.JobRunner._channel_limit("comfyui", None) == 1
    assert worker.JobRunner._channel_limit("comfyui", 2) == 2
    assert worker.JobRunner._channel_limit("openai_image", None) is None
    assert worker.JobRunner._channel_limit("openai_image", 1) == 1
    assert comfy_ch_id


def test_comfyui_tela_h3_17k_plus_5_frames_and_540p_dimensions():
    assert resolve_dimensions("video", {"aspect_ratio": "16:9", "resolution": "540p"}, {"align": 32}) == (960, 544)
    assert resolve_dimensions("video", {"aspect_ratio": "9:16", "resolution": "540p"}, {"align": 32}) == (544, 960)
    assert resolve_dimensions("video", {"aspect_ratio": "1:1", "resolution": "540p"}, {"align": 32}) == (704, 704)

    h3_cfg = {
        "fps": 24,
        "frame_step": 17,
        "frame_offset": 5,
        "frame_round": "ceil",
        "default_frames": 124,
        "min_frames": 56,
        "max_frames": 243,
    }
    assert resolve_frames({}, h3_cfg) == (124, 24)
    assert resolve_frames({"duration": "2"}, h3_cfg) == (56, 24)
    assert resolve_frames({"duration": "3"}, h3_cfg) == (73, 24)
    assert resolve_frames({"duration": "4"}, h3_cfg) == (107, 24)
    assert resolve_frames({"duration": "5"}, h3_cfg) == (124, 24)
    assert resolve_frames({"duration": "6"}, h3_cfg) == (158, 24)
    assert resolve_frames({"duration": "8"}, h3_cfg) == (192, 24)
    assert resolve_frames({"duration": "10"}, h3_cfg) == (243, 24)
    assert resolve_frames({"duration": "15"}, h3_cfg) == (243, 24)

    assert resolve_megapixels({"resolution": "480p"}, COMFYUI_TELA_H3_I2V_TEMPLATE) == 0.4
    assert resolve_megapixels({"resolution": "540p"}, COMFYUI_TELA_H3_I2V_TEMPLATE) == 0.5
    assert resolve_megapixels({"resolution": "720p"}, COMFYUI_TELA_H3_I2V_TEMPLATE) == 0.9
    assert resolve_megapixels({}, COMFYUI_TELA_H3_I2V_TEMPLATE) == 0.5


@pytest.mark.asyncio
async def test_comfyui_tela_h3_t2v_and_i2v_vhs_mp4_and_require_ref():
    adapter = ComfyUIAdapter()
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42tela-h3-audio-video"
    submitted: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/upload/image":
            return httpx.Response(200, json={"name": "hero_first.png", "subfolder": "", "type": "input"})
        if request.method == "POST" and request.url.path == "/prompt":
            submitted.append(json.loads(request.content.decode("utf-8"))["prompt"])
            return httpx.Response(200, json={"prompt_id": f"pid-h3-{len(submitted)}"})
        if request.method == "GET" and request.url.path.startswith("/history/pid-h3-"):
            pid = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    pid: {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "46": {
                                "gifs": [
                                    {
                                        "filename": "TelaH3_00001-audio.mp4",
                                        "subfolder": "OneFrame",
                                        "type": "output",
                                        "format": "video/h264-mp4",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if request.method == "GET" and request.url.path == "/view":
            return httpx.Response(200, content=fake_mp4, headers={"content-type": "video/mp4"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 1. T2V
        ctx_t2v = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_T2V_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-fl2va-int4.safetensors",
                prompt="一只橘猫说：<d>[Chinese] 你好呀！</d>",
                params={"duration": "5", "resolution": "540p", "aspect_ratio": "16:9", "seed": 123},
            ),
        )
        sub_t2v = await adapter.submit(ctx_t2v)
        wf_t2v = submitted[0]
        assert wf_t2v["5"]["inputs"] == {"width": 960, "height": 544, "length": 124}
        assert wf_t2v["68"]["inputs"]["checkpoint"] == "minimax-h3-fl2va-int4.safetensors"
        assert wf_t2v["68"]["inputs"]["seed"] == 123
        assert wf_t2v["46"]["inputs"]["frame_rate"] == 24
        polled = await adapter.poll(ctx_t2v, sub_t2v)
        assert polled.done is True
        assert polled.outputs[0].kind == "video"
        assert polled.outputs[0].mime == "video/mp4"

        # 2. I2V without reference fails fast
        ctx_i2v_missing = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_I2V_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-fl2va-int4.safetensors",
                prompt="镜头缓慢推进",
                refs=[],
                params={"duration": "5", "resolution": "540p"},
            ),
        )
        with pytest.raises(Unsupported):
            await adapter.submit(ctx_i2v_missing)

        # 3. I2V with first_frame uploads and scales via megapixels
        ctx_i2v = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_I2V_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-fl2va-int4.safetensors",
                prompt="镜头缓慢推进",
                refs=[RefImage(name="hero", mime="image/png", data=_png_bytes(), role="first_frame")],
                params={"duration": "8", "resolution": "540p", "seed": 77},
            ),
        )
        await adapter.submit(ctx_i2v)
        wf_i2v = submitted[1]
        assert wf_i2v["1"]["inputs"]["image"] == "hero_first.png"
        assert wf_i2v["77"]["inputs"]["megapixels"] == 0.5
        assert wf_i2v["5"]["inputs"]["length"] == 192
        assert wf_i2v["69"]["inputs"]["first_frame"] == ["77", 0]


@pytest.mark.asyncio
async def test_comfyui_tela_h3_ref2va_partial_and_full_ref_pruning():
    adapter = ComfyUIAdapter()
    submitted: list[dict[str, Any]] = []
    upload_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upload_idx
        if request.method == "POST" and request.url.path == "/upload/image":
            upload_idx += 1
            return httpx.Response(200, json={"name": f"ref_{upload_idx}.png", "subfolder": "", "type": "input"})
        if request.method == "POST" and request.url.path == "/prompt":
            submitted.append(json.loads(request.content.decode("utf-8"))["prompt"])
            return httpx.Response(200, json={"prompt_id": f"pid-ref-{len(submitted)}"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # Case A: 1 ref image -> keeps node 73, prunes nodes 74 & 75 and unlinks from 57 & 60
        ctx_one = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_REF2VA_UPSCALE_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-ref2va-int4.safetensors",
                prompt="<Picture 1> 的小猫在书桌前说话",
                refs=[RefImage(name="c1", mime="image/png", data=_png_bytes(), role="character")],
                params={"duration": "5", "resolution": "720p", "aspect_ratio": "16:9"},
            ),
        )
        await adapter.submit(ctx_one)
        wf1 = submitted[0]
        assert "73" in wf1 and wf1["73"]["inputs"]["image"] == "ref_1.png"
        assert "74" not in wf1 and "75" not in wf1
        assert wf1["57"]["inputs"]["reference_images.ref_image_0"] == ["73", 0]
        assert "reference_images.ref_image_1" not in wf1["57"]["inputs"]
        assert "reference_images.ref_image_2" not in wf1["57"]["inputs"]
        assert wf1["60"]["inputs"]["reference_images.ref_image_0"] == ["73", 0]
        assert "reference_images.ref_image_1" not in wf1["60"]["inputs"]
        assert wf1["5"]["inputs"] == {"width": 832, "height": 480, "length": 124}
        assert wf1["9"]["inputs"]["width"] == 1280
        assert wf1["9"]["inputs"]["height"] == 704

        # Case B: 3 ref images + 9:16 portrait + 10s -> keeps all 3, base 480x832 -> upscale 704x1280, 243 frames
        ctx_three = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_REF2VA_UPSCALE_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-ref2va-int4.safetensors",
                prompt="<Picture 1> <Picture 2> <Picture 3> 对话",
                refs=[
                    RefImage(name="c1", mime="image/png", data=_png_bytes(), role="character"),
                    RefImage(name="c2", mime="image/png", data=_png_bytes(), role="character"),
                    RefImage(name="c3", mime="image/png", data=_png_bytes(), role="character"),
                ],
                params={"duration": "10", "resolution": "720p", "aspect_ratio": "9:16"},
            ),
        )
        await adapter.submit(ctx_three)
        wf3 = submitted[1]
        assert wf3["73"]["inputs"]["image"] == "ref_2.png"
        assert wf3["74"]["inputs"]["image"] == "ref_3.png"
        assert wf3["75"]["inputs"]["image"] == "ref_4.png"
        assert wf3["5"]["inputs"] == {"width": 480, "height": 832, "length": 243}
        assert wf3["9"]["inputs"]["width"] == 704
        assert wf3["9"]["inputs"]["height"] == 1280

        # Case C: 0 ref images -> prunes all 3 LoadImage nodes cleanly
        ctx_zero = ProviderContext(
            client=client,
            base_url="http://127.0.0.1:8188",
            api_key="",
            headers={},
            modality="video",
            overrides={"comfyui": copy.deepcopy(COMFYUI_TELA_H3_REF2VA_UPSCALE_TEMPLATE)},
            request=GenRequest(
                model="minimax-h3-ref2va-int4.safetensors",
                prompt="纯文生测试",
                refs=[],
                params={"duration": "3", "resolution": "720p", "aspect_ratio": "1:1"},
            ),
        )
        await adapter.submit(ctx_zero)
        wf0 = submitted[2]
        assert "73" not in wf0 and "74" not in wf0 and "75" not in wf0
        assert "reference_images.ref_image_0" not in wf0["57"]["inputs"]
        assert wf0["5"]["inputs"] == {"width": 640, "height": 640, "length": 73}
        assert wf0["9"]["inputs"]["width"] == 960
        assert wf0["9"]["inputs"]["height"] == 960


def test_tela_h3_i2v_router_rejects_missing_reference():
    with TestClient(app) as client:
        created = client.post(
            "/api/channels/preset",
            json={
                "preset_id": "comfyui_local",
                "keys": [],
                "model_keys": ["tela_h3_i2v", "tela_h3_t2v", "tela_h3_ref2va_upscale"],
            },
        )
        assert created.status_code == 200, created.text
        models = {m["upstream_model"] + ":" + m["name"]: m for m in created.json()["models"]}
        assert len(models) == 3
        i2v_model = next(m for m in created.json()["models"] if "图生视频" in m["name"])
        resp = client.post(
            "/api/generate",
            json={
                "model_id": i2v_model["id"],
                "prompt": "镜头缓慢推进",
                "params": {"duration": "5", "resolution": "540p"},
            },
        )
        assert resp.status_code == 400 or resp.status_code == 422
        assert "首帧图" in resp.text or "参考图" in resp.text


def test_tela_h3_i2v_worker_runs_with_uploaded_first_frame(monkeypatch):
    """Regression: JobRunner pre-check must not fail require_reference before _resolve_refs loads bytes."""

    async def noop_tick(self):
        return None

    monkeypatch.setattr(worker.JobRunner, "_tick", noop_tick)
    captured_refs: list[int] = []

    async def fake_submit(self, ctx: ProviderContext) -> SubmitResult:
        captured_refs.append(len(ctx.request.refs))
        assert len(ctx.request.refs) == 1
        assert ctx.request.refs[0].role == "first_frame"
        assert ctx.request.refs[0].data
        return SubmitResult(
            outputs=[Output(data=b"\x00\x00\x00\x18ftypmp42", mime="video/mp4", kind="video")]
        )

    monkeypatch.setattr(ComfyUIAdapter, "submit", fake_submit)

    with TestClient(app) as client:
        created = client.post(
            "/api/channels/preset",
            json={"preset_id": "comfyui_local", "keys": [], "model_keys": ["tela_h3_i2v"]},
        )
        assert created.status_code == 200, created.text
        i2v_model = created.json()["models"][0]

        up = client.post(
            "/api/assets/upload",
            files=[("files", ("first_frame.png", _png_bytes((128, 72)), "image/png"))],
        )
        assert up.status_code == 200, up.text
        asset_id = up.json()["items"][0]["id"]

        gen = client.post(
            "/api/generate",
            json={
                "model_id": i2v_model["id"],
                "prompt": "雨夜站台镜头缓缓推进",
                "refs": [{"asset_id": asset_id, "role": "first_frame", "name": "镜头首帧", "variant": "base"}],
                "params": {"duration": "4", "resolution": "540p"},
            },
        )
        assert gen.status_code == 200, gen.text
        job_id = gen.json()["job_id"]

    async def run_one():
        local_runner = worker.JobRunner()
        local_runner._client = httpx.AsyncClient()
        try:
            await local_runner._run(job_id)
        finally:
            await local_runner._client.aclose()

    asyncio.run(run_one())
    assert captured_refs == [1]
    with db.connect() as conn:
        job = db.one(conn, "SELECT status, error FROM jobs WHERE id = ?", (job_id,))
    assert job["status"] == "succeeded", job
