"""Native ComfyUI API adapter (/upload/image, /prompt, /history, /queue, /view, /interrupt, /free).

Supports arbitrary ComfyUI API Format workflow templates for both image and video
generation (e.g. Z-Image-Turbo INT8, Wan 2.2 TI2V-5B GGUF, SDXL) with placeholder
substitution, optional node bindings, automatic LoadImage pruning for pure text-to-video,
cancellation via /queue + /interrupt, and optional VRAM release via /free.
"""

from __future__ import annotations

import copy
import random
import re
import uuid
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from ..errors import ProviderError, Unsupported
from .base import (
    ASPECT_RATIOS,
    IMAGE_RESOLUTIONS,
    Adapter,
    GenRequest,
    Output,
    PollResult,
    ProviderContext,
    RefImage,
    SubmitResult,
    mime_for,
    parse_json,
    raise_for_status,
)

_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")
_SIZE_RE = re.compile(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$")

_VIDEO_EXT_MIMES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}

_IMAGE_EXT_MIMES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

# 8GB VRAM friendly video sizes aligned to 32px (required by Wan 2.2).
_VIDEO_RES_LONG_EDGE: dict[str, int] = {
    "480p": 832,
    "720p": 1280,
    "1080p": 1920,
}

_VIDEO_EXACT_SIZES: dict[tuple[str, str], tuple[int, int]] = {
    ("480p", "16:9"): (832, 480),
    ("480p", "9:16"): (480, 832),
    ("480p", "1:1"): (640, 640),
    ("480p", "4:3"): (704, 544),
    ("480p", "3:4"): (544, 704),
    ("480p", "3:2"): (768, 512),
    ("480p", "2:3"): (512, 768),
    ("720p", "16:9"): (1280, 704),
    ("720p", "9:16"): (704, 1280),
    ("720p", "1:1"): (960, 960),
    ("720p", "4:3"): (1024, 768),
    ("720p", "3:4"): (768, 1024),
    ("720p", "3:2"): (1152, 768),
    ("720p", "2:3"): (768, 1152),
    ("1080p", "16:9"): (1920, 1088),
    ("1080p", "9:16"): (1088, 1920),
    ("1080p", "1:1"): (1440, 1440),
}

# ── Built-in ready-to-run ComfyUI API Format workflow templates ───────────────

COMFYUI_Z_IMAGE_TURBO_TEMPLATE: dict[str, Any] = {
    "output_node_id": "9",
    "align": 32,
    "poll_interval": 1.5,
    "free_memory_on_switch": True,
    "free_memory_after": False,
    "workflow": {
        "28": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "{{model}}",
                "weight_dtype": "default",
            },
        },
        "30": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "qwen_3_4b_fp8_mixed.safetensors",
                "type": "lumina2",
                "device": "default",
            },
        },
        "29": {
            "class_type": "VAELoader",
            "inputs": {
                "vae_name": "ae.safetensors",
            },
        },
        "27": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["30", 0],
                "text": "{{prompt}}",
            },
        },
        "33": {
            "class_type": "ConditioningZeroOut",
            "inputs": {
                "conditioning": ["27", 0],
            },
        },
        "11": {
            "class_type": "ModelSamplingAuraFlow",
            "inputs": {
                "model": ["28", 0],
                "shift": 3,
            },
        },
        "13": {
            "class_type": "EmptySD3LatentImage",
            "inputs": {
                "width": "{{width}}",
                "height": "{{height}}",
                "batch_size": "{{batch_size}}",
            },
        },
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["11", 0],
                "positive": ["27", 0],
                "negative": ["33", 0],
                "latent_image": ["13", 0],
                "seed": "{{seed}}",
                "steps": 9,
                "cfg": 1,
                "sampler_name": "res_multistep",
                "scheduler": "simple",
                "denoise": 1,
            },
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": ["3", 0],
                "vae": ["29", 0],
            },
        },
        "9": {
            "class_type": "SaveImage",
            "inputs": {
                "images": ["8", 0],
                "filename_prefix": "OneFrame/ZImageTurbo",
            },
        },
    },
}

COMFYUI_WAN22_TI2V_TEMPLATE: dict[str, Any] = {
    "output_node_id": "58",
    "first_frame_node_id": "56",
    "first_frame_input": ["55", "start_image"],
    "fps": 24,
    "default_frames": 49,
    "min_frames": 17,
    "max_frames": 81,
    "default_width": 832,
    "default_height": 480,
    "align": 32,
    "poll_interval": 2.5,
    "free_memory_on_switch": True,
    "free_memory_after": False,
    "default_negative": (
        "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，"
        "整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，"
        "画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，"
        "静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走"
    ),
    "workflow": {
        "37": {
            "class_type": "UnetLoaderGGUF",
            "inputs": {
                "unet_name": "{{model}}",
            },
        },
        "38": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
                "device": "default",
            },
        },
        "39": {
            "class_type": "VAELoader",
            "inputs": {
                "vae_name": "wan2.2_vae.safetensors",
            },
        },
        "48": {
            "class_type": "ModelSamplingSD3",
            "inputs": {
                "model": ["37", 0],
                "shift": 8,
            },
        },
        "60": {
            "class_type": "EasyCache",
            "inputs": {
                "model": ["48", 0],
                "reuse_threshold": 0.2,
                "start_percent": 0.15,
                "end_percent": 0.95,
                "verbose": False,
            },
        },
        "61": {
            "class_type": "CFGZeroStar",
            "inputs": {
                "model": ["60", 0],
            },
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["38", 0],
                "text": "{{prompt}}",
            },
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["38", 0],
                "text": "{{negative}}",
            },
        },
        "56": {
            "class_type": "LoadImage",
            "inputs": {
                "image": "{{first_frame}}",
            },
        },
        "55": {
            "class_type": "Wan22ImageToVideoLatent",
            "inputs": {
                "vae": ["39", 0],
                "start_image": ["56", 0],
                "width": "{{width}}",
                "height": "{{height}}",
                "length": "{{frames}}",
                "batch_size": 1,
            },
        },
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["61", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["55", 0],
                "seed": "{{seed}}",
                "steps": 20,
                "cfg": 5,
                "sampler_name": "uni_pc",
                "scheduler": "simple",
                "denoise": 1,
            },
        },
        "63": {
            "class_type": "VAEDecodeTiled",
            "inputs": {
                "samples": ["3", 0],
                "vae": ["39", 0],
                "tile_size": 512,
                "overlap": 64,
                "temporal_size": 32,
                "temporal_overlap": 8,
            },
        },
        "57": {
            "class_type": "CreateVideo",
            "inputs": {
                "images": ["63", 0],
                "fps": "{{fps}}",
            },
        },
        "58": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": ["57", 0],
                "filename_prefix": "video/OneFrame_Wan22",
                "format": "mp4",
                "format.codec": "auto",
            },
        },
    },
}

COMFYUI_SDXL_TEMPLATE: dict[str, Any] = {
    "output_node_id": "7",
    "align": 32,
    "poll_interval": 1.5,
    "free_memory_on_switch": True,
    "free_memory_after": False,
    "default_negative": (
        "lowres, blurry, out of focus, deformed, bad anatomy, extra fingers, "
        "bad hands, watermark, text, logo, signature"
    ),
    "workflow": {
        "15": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {
                "ckpt_name": "{{model}}",
            },
        },
        "10": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["15", 1],
                "text": "{{prompt}}",
            },
        },
        "11": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["15", 1],
                "text": "{{negative}}",
            },
        },
        "13": {
            "class_type": "EmptyLatentImage",
            "inputs": {
                "width": "{{width}}",
                "height": "{{height}}",
                "batch_size": "{{batch_size}}",
            },
        },
        "12": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["15", 0],
                "positive": ["10", 0],
                "negative": ["11", 0],
                "latent_image": ["13", 0],
                "seed": "{{seed}}",
                "steps": 28,
                "cfg": 5,
                "sampler_name": "dpmpp_2m",
                "scheduler": "karras",
                "denoise": 1,
            },
        },
        "14": {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": ["12", 0],
                "vae": ["15", 2],
            },
        },
        "7": {
            "class_type": "SaveImage",
            "inputs": {
                "images": ["14", 0],
                "filename_prefix": "OneFrame/SDXL",
            },
        },
    },
}

DEFAULT_COMFYUI_CONFIG: dict[str, Any] = {
    "comfyui": copy.deepcopy(COMFYUI_Z_IMAGE_TURBO_TEMPLATE),
}


# ── Pure helpers ──────────────────────────────────────────────────────────────

def _align(value: int, step: int = 32, minimum: int = 64) -> int:
    step = max(1, int(step))
    rounded = int(round(value / step)) * step
    if rounded < minimum:
        rounded = ((minimum + step - 1) // step) * step
    return rounded


def _parse_size(raw: Any) -> tuple[int, int] | None:
    if not raw:
        return None
    m = _SIZE_RE.match(str(raw))
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0:
        return None
    return w, h


def resolve_dimensions(
    modality: str,
    params: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[int, int]:
    """Compute (width, height) aligned to ``cfg['align']`` (default 32)."""

    align = max(8, int(cfg.get("align") or 32))
    max_side_raw = cfg.get("max_side")
    max_side = int(max_side_raw) if isinstance(max_side_raw, (int, float)) and max_side_raw > 0 else None

    parsed = _parse_size(params.get("size"))
    if parsed:
        w, h = parsed
        return _align(w, align), _align(h, align)

    if modality == "video":
        aspect = str(params.get("aspect_ratio") or params.get("aspect") or "").strip()
        resolution = str(params.get("resolution") or "").strip().lower()
        if resolution and aspect and (resolution, aspect) in _VIDEO_EXACT_SIZES:
            w, h = _VIDEO_EXACT_SIZES[(resolution, aspect)]
            return _align(w, align), _align(h, align)
        if resolution in _VIDEO_RES_LONG_EDGE:
            long_edge = _VIDEO_RES_LONG_EDGE[resolution]
            rw, rh = ASPECT_RATIOS.get(aspect or "16:9", (16, 9))
            scale = long_edge / max(rw, rh)
            return _align(int(round(rw * scale)), align), _align(int(round(rh * scale)), align)
        default_w = int(cfg.get("default_width") or 832)
        default_h = int(cfg.get("default_height") or 480)
        if aspect and aspect in ASPECT_RATIOS:
            long_edge = max(default_w, default_h)
            rw, rh = ASPECT_RATIOS[aspect]
            scale = long_edge / max(rw, rh)
            return _align(int(round(rw * scale)), align), _align(int(round(rh * scale)), align)
        return _align(default_w, align), _align(default_h, align)

    # Image modality: aspect_ratio + 1K/2K/4K resolution.
    aspect = str(params.get("aspect_ratio") or params.get("aspect") or "1:1").strip()
    resolution = str(params.get("resolution") or "1K").strip().upper()
    rw, rh = ASPECT_RATIOS.get(aspect, ASPECT_RATIOS["1:1"])
    base = IMAGE_RESOLUTIONS.get(resolution, IMAGE_RESOLUTIONS["1K"])
    if max_side:
        base = min(base, max_side)
    scale = base / max(rw, rh)
    return _align(int(round(rw * scale)), align, minimum=256), _align(
        int(round(rh * scale)), align, minimum=256
    )


def resolve_frames(params: dict[str, Any], cfg: dict[str, Any]) -> tuple[int, int]:
    """Compute Wan/ComfyUI-compatible ``4k + 1`` frame count and fps."""

    try:
        fps = max(1, int(round(float(params.get("fps") or cfg.get("fps") or 24))))
    except (TypeError, ValueError):
        fps = 24

    min_frames = max(1, int(cfg.get("min_frames") or 17))
    max_frames = max(min_frames, int(cfg.get("max_frames") or 81))

    raw_frames: int | None = None
    for key in ("frames", "length"):
        if params.get(key) not in (None, ""):
            try:
                raw_frames = int(float(str(params[key])))
                break
            except (TypeError, ValueError):
                pass
    if raw_frames is None:
        dur_val = params.get("duration") if params.get("duration") not in (None, "") else params.get("seconds")
        if dur_val not in (None, ""):
            try:
                seconds = float(str(dur_val))
                if seconds > 0:
                    raw_frames = int(round(seconds * fps)) + 1
            except (TypeError, ValueError):
                pass
    if raw_frames is None:
        raw_frames = int(cfg.get("default_frames") or 49)

    # Align to 4k + 1 (Wan 2.2 / video VAE temporal stride requirement).
    aligned = max(0, int(round((raw_frames - 1) / 4))) * 4 + 1
    min_aligned = ((max(1, min_frames) - 1 + 3) // 4) * 4 + 1
    max_aligned = max(min_aligned, ((max_frames - 1) // 4) * 4 + 1)
    aligned = max(min_aligned, min(max_aligned, aligned))
    return aligned, fps


def _resolve_seed(params: dict[str, Any]) -> int:
    raw = params.get("seed")
    if raw not in (None, ""):
        try:
            seed = int(str(raw).strip())
            if seed >= 0:
                return seed
        except (TypeError, ValueError):
            pass
    return random.randint(1, (1 << 53) - 1)


def _looks_like_raw_workflow(obj: Any) -> bool:
    if not isinstance(obj, dict) or not obj:
        return False
    return any(
        isinstance(node, dict) and "class_type" in node and isinstance(node.get("inputs"), dict)
        for node in obj.values()
    )


def _substitute(value: Any, mapping: dict[str, Any]) -> Any:
    if isinstance(value, str):
        if value.startswith("{{") and value.endswith("}}") and value.count("{{") == 1:
            exact = value[2:-2]
            if exact in mapping:
                return mapping[exact]
        return _PLACEHOLDER_RE.sub(
            lambda m: str(mapping[m.group(1)]) if m.group(1) in mapping else m.group(0),
            value,
        )
    if isinstance(value, list):
        return [_substitute(item, mapping) for item in value]
    if isinstance(value, dict):
        return {k: _substitute(v, mapping) for k, v in value.items()}
    return value


def _is_link_to(value: Any, node_ids: set[str]) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and str(value[0]) in node_ids
        and isinstance(value[1], int)
    )


def _extract_prompt_error(resp: httpx.Response) -> str:
    try:
        payload = resp.json()
    except ValueError:
        return (resp.text or "")[:500]
    if not isinstance(payload, dict):
        return str(payload)[:500]
    parts: list[str] = []
    err = payload.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("details") or err.get("type")
        if msg:
            parts.append(str(msg))
        details = err.get("details")
        if details and str(details) != str(msg):
            parts.append(str(details))
    elif isinstance(err, str) and err:
        parts.append(err)
    node_errors = payload.get("node_errors")
    if isinstance(node_errors, dict):
        for nid, info in list(node_errors.items())[:3]:
            if not isinstance(info, dict):
                continue
            ctype = info.get("class_type") or f"node {nid}"
            errs = info.get("errors") or []
            for item in errs[:2]:
                if isinstance(item, dict):
                    emsg = item.get("details") or item.get("message") or item.get("type")
                    if emsg:
                        parts.append(f"[{ctype} #{nid}] {emsg}")
    return "；".join(parts)[:600] if parts else (resp.text or "")[:500]


def _extract_history_error(status: dict[str, Any]) -> str:
    messages = status.get("messages")
    if isinstance(messages, list):
        for item in reversed(messages):
            if (
                isinstance(item, list)
                and len(item) >= 2
                and item[0] == "execution_error"
                and isinstance(item[1], dict)
            ):
                detail = item[1]
                node_type = detail.get("node_type") or ""
                node_id = detail.get("node_id") or ""
                exc_msg = str(detail.get("exception_message") or "").strip()
                exc_type = str(detail.get("exception_type") or "").strip()
                prefix = f"[{node_type} #{node_id}] " if node_type else ""
                body = exc_msg or exc_type or "节点执行异常"
                return f"ComfyUI 执行失败：{prefix}{body}"[:600]
    return "ComfyUI 工作流执行失败"


def _classify_media(filename: str, data: bytes, modality: str, animated: bool = False) -> tuple[str, str]:
    lower = filename.lower()
    for ext, mime in _VIDEO_EXT_MIMES.items():
        if lower.endswith(ext):
            return "video", mime
    for ext, mime in _IMAGE_EXT_MIMES.items():
        if lower.endswith(ext):
            if ext == ".gif" and modality == "video":
                return "video", mime
            return "image", mime
    if animated or modality == "video":
        return "video", "video/mp4"
    return "image", mime_for("image", data=data, url=filename)


class ComfyUIAdapter(Adapter):
    protocol = "comfyui"
    label = "本地 ComfyUI（原生 API）"
    modalities = {"image", "video"}
    supports_reference = True
    supports_video = True
    supports_mask = False
    param_keys = ("aspect_ratio", "resolution", "duration", "seed", "size")
    about = (
        "直连原版 ComfyUI API（/upload/image、/prompt、/history、/view、/interrupt、/free），"
        "支持 Z-Image-Turbo、Wan 2.2、SDXL 等任意 API Format 工作流，渠道默认串行防爆显存。"
    )

    def __init__(self) -> None:
        self._last_model_by_base: dict[str, str] = {}

    def _config(self, ctx: ProviderContext) -> dict[str, Any]:
        overrides = ctx.overrides or {}
        cfg = overrides.get("comfyui")
        if isinstance(cfg, dict):
            workflow = cfg.get("workflow")
            if isinstance(workflow, dict) and workflow:
                return cfg
            if _looks_like_raw_workflow(cfg):
                return {"workflow": cfg}
        if isinstance(overrides.get("workflow"), dict) and overrides["workflow"]:
            return overrides
        if _looks_like_raw_workflow(overrides):
            return {"workflow": overrides}
        raise Unsupported("该 ComfyUI 模型缺少工作流模板，请在模型配置中填写 API Format JSON")

    def _headers(self, ctx: ProviderContext) -> dict[str, str]:
        headers = dict(ctx.headers or {})
        if ctx.api_key:
            headers.setdefault("Authorization", f"Bearer {ctx.api_key}")
        return headers

    def _auth_headers(self, ctx: ProviderContext) -> dict[str, str] | None:
        if ctx.api_key:
            return {"Authorization": f"Bearer {ctx.api_key}"}
        return None

    async def _free_memory(self, ctx: ProviderContext, headers: dict[str, str]) -> None:
        try:
            await ctx.client.post(
                ctx.url("/free"),
                headers=headers,
                json={"unload_models": True, "free_memory": True},
                timeout=15.0,
            )
        except Exception:
            pass

    async def _upload_refs(
        self, ctx: ProviderContext, headers: dict[str, str]
    ) -> list[str]:
        refs = ctx.request.refs or []
        if not refs:
            return []
        # Prefer explicit first_frame role first so video workflows get the right start_image.
        ordered: list[RefImage] = sorted(
            refs, key=lambda r: (0 if r.role == "first_frame" else 1)
        )
        uploaded: list[str] = []
        for ref in ordered:
            if not ref.data:
                continue
            mime = ref.mime or mime_for("image", data=ref.data)
            ext = ".jpg" if mime == "image/jpeg" else ".webp" if mime == "image/webp" else ".png"
            upload_name = f"oneframe_{uuid.uuid4().hex[:12]}{ext}"
            resp = await ctx.client.post(
                ctx.url("/upload/image"),
                headers=headers,
                data={"type": "input", "overwrite": "true"},
                files={"image": (upload_name, ref.data, mime)},
                timeout=60.0,
            )
            raise_for_status(resp, "上传参考图到 ComfyUI")
            payload = parse_json(resp, "解析 ComfyUI 图片上传响应")
            name = str(payload.get("name") or "").strip()
            if not name:
                raise ProviderError("ComfyUI 未返回已上传的文件名", kind="upstream", retryable=False)
            subfolder = str(payload.get("subfolder") or "").strip("/")
            uploaded.append(f"{subfolder}/{name}" if subfolder else name)
        return uploaded

    def _prepare_workflow(
        self,
        ctx: ProviderContext,
        cfg: dict[str, Any],
        uploaded_names: list[str],
    ) -> tuple[dict[str, Any], int]:
        req = ctx.request
        workflow = copy.deepcopy(cfg["workflow"])
        width, height = resolve_dimensions(ctx.modality, req.params, cfg)
        frames, fps = resolve_frames(req.params, cfg)
        seed = _resolve_seed(req.params)
        negative = req.negative if req.negative else str(cfg.get("default_negative") or "")

        mapping: dict[str, Any] = {
            "prompt": req.prompt,
            "negative": negative,
            "model": req.model,
            "width": width,
            "height": height,
            "size": f"{width}x{height}",
            "aspect": str(req.params.get("aspect_ratio") or req.params.get("aspect") or ""),
            "resolution": str(req.params.get("resolution") or ""),
            "seed": seed,
            "count": int(req.count),
            "batch_size": int(req.count),
            "frames": frames,
            "length": frames,
            "fps": fps,
            "duration": req.params.get("duration") or req.params.get("seconds") or "",
        }
        if uploaded_names:
            mapping["first_frame"] = uploaded_names[0]
            mapping["ref_image"] = uploaded_names[0]
            for idx, name in enumerate(uploaded_names):
                mapping[f"ref_image_{idx}"] = name
                mapping[f"first_frame_{idx}"] = name

        # Prune optional LoadImage nodes when no reference / first_frame image is provided.
        if not uploaded_names:
            pruned_nodes: set[str] = set()
            explicit_node = cfg.get("first_frame_node_id")
            if explicit_node is not None and str(explicit_node) in workflow:
                pruned_nodes.add(str(explicit_node))
            for nid, node in list(workflow.items()):
                if not isinstance(node, dict) or node.get("class_type") != "LoadImage":
                    continue
                image_val = (node.get("inputs") or {}).get("image")
                if isinstance(image_val, str) and (
                    "{{first_frame" in image_val or "{{ref_image" in image_val or not image_val.strip()
                ):
                    pruned_nodes.add(str(nid))
            for nid in pruned_nodes:
                workflow.pop(nid, None)
            if pruned_nodes:
                for node in workflow.values():
                    if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
                        continue
                    inputs = node["inputs"]
                    for key in list(inputs.keys()):
                        if _is_link_to(inputs[key], pruned_nodes):
                            inputs.pop(key, None)
            ff_input = cfg.get("first_frame_input")
            if (
                isinstance(ff_input, list)
                and len(ff_input) == 2
                and str(ff_input[0]) in workflow
                and isinstance(workflow[str(ff_input[0])].get("inputs"), dict)
            ):
                workflow[str(ff_input[0])]["inputs"].pop(str(ff_input[1]), None)

        workflow = _substitute(workflow, mapping)

        # Apply optional explicit bindings: {"prompt": ["6", "text"], ...}
        bindings = cfg.get("bindings")
        if isinstance(bindings, dict):
            for var_name, target in bindings.items():
                if var_name not in mapping:
                    continue
                targets: list[list[Any]] = []
                if (
                    isinstance(target, list)
                    and len(target) == 2
                    and not isinstance(target[0], list)
                ):
                    targets = [target]
                elif isinstance(target, list):
                    targets = [t for t in target if isinstance(t, list) and len(t) == 2]
                for node_id_raw, input_key in targets:
                    nid = str(node_id_raw)
                    node = workflow.get(nid)
                    if isinstance(node, dict) and isinstance(node.get("inputs"), dict):
                        node["inputs"][str(input_key)] = mapping[var_name]

        return workflow, seed

    async def submit(self, ctx: ProviderContext) -> SubmitResult:
        cfg = self._config(ctx)
        headers = self._headers(ctx)

        base_key = ctx.base_url.rstrip("/").lower()
        model_key = f"{ctx.modality}:{ctx.request.model}"
        prev_model = self._last_model_by_base.get(base_key)
        if cfg.get("free_memory_on_switch", True) and prev_model and prev_model != model_key:
            await self._free_memory(ctx, headers)

        uploaded_names = await self._upload_refs(ctx, headers)
        workflow, seed = self._prepare_workflow(ctx, cfg, uploaded_names)

        resp = await ctx.client.post(
            ctx.url("/prompt"),
            headers=headers,
            json={
                "prompt": workflow,
                "client_id": f"oneframe-{uuid.uuid4().hex[:12]}",
            },
            timeout=ctx.timeout,
        )
        if resp.status_code >= 400:
            detail = _extract_prompt_error(resp)
            if resp.status_code in (401, 403):
                raise ProviderError(f"ComfyUI 鉴权失败（HTTP {resp.status_code}）：{detail}", kind="auth", status=resp.status_code)
            if resp.status_code == 400:
                raise ProviderError(f"ComfyUI 工作流校验失败：{detail}", kind="params", status=400, retryable=False)
            raise ProviderError(f"ComfyUI 提交失败（HTTP {resp.status_code}）：{detail}", kind="upstream", status=resp.status_code)

        payload = parse_json(resp, "解析 ComfyUI 提交响应")
        node_errors = payload.get("node_errors")
        if isinstance(node_errors, dict) and node_errors:
            detail = _extract_prompt_error(resp)
            raise ProviderError(f"ComfyUI 节点校验失败：{detail}", kind="params", retryable=False)

        prompt_id = str(payload.get("prompt_id") or "").strip()
        if not prompt_id:
            raise ProviderError("ComfyUI 未返回 prompt_id", kind="upstream", retryable=False)

        self._last_model_by_base[base_key] = model_key
        poll_interval = float(cfg.get("poll_interval") or 2.0)
        return SubmitResult(
            upstream_id=prompt_id,
            poll_after=max(1.0, poll_interval),
            raw={"prompt_id": prompt_id, "seed": seed},
        )

    async def poll(self, ctx: ProviderContext, handle: SubmitResult) -> PollResult:
        cfg = self._config(ctx)
        headers = self._headers(ctx)
        prompt_id = str(handle.upstream_id or "")
        safe_id = quote(prompt_id, safe="")

        try:
            resp = await ctx.client.get(ctx.url(f"/history/{safe_id}"), headers=headers, timeout=60.0)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"查询 ComfyUI 任务历史网络异常：{type(exc).__name__}", kind="network", retryable=True
            ) from exc
        raise_for_status(resp, "查询 ComfyUI 任务状态")
        history = parse_json(resp, "解析 ComfyUI 任务历史")

        entry = history.get(prompt_id)
        if not isinstance(entry, dict):
            progress = 0.2
            state = "pending"
            try:
                q_resp = await ctx.client.get(ctx.url("/queue"), headers=headers, timeout=15.0)
                if q_resp.status_code == 200:
                    q_data = q_resp.json()
                    if isinstance(q_data, dict):
                        running_ids = {
                            str(item[1])
                            for item in (q_data.get("queue_running") or [])
                            if isinstance(item, list) and len(item) >= 2
                        }
                        pending_ids = {
                            str(item[1])
                            for item in (q_data.get("queue_pending") or [])
                            if isinstance(item, list) and len(item) >= 2
                        }
                        if prompt_id in running_ids:
                            progress = 0.45
                            state = "running"
                        elif prompt_id in pending_ids:
                            progress = 0.15
                            state = "queued"
            except Exception:
                pass
            return PollResult(done=False, progress=progress, raw={"state": state})

        status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
        status_str = str(status.get("status_str") or "").lower()
        if status_str == "error":
            return PollResult(failed=True, error=_extract_history_error(status), raw=entry)

        messages = status.get("messages")
        if isinstance(messages, list):
            for item in messages:
                if isinstance(item, list) and item and item[0] == "execution_interrupted":
                    return PollResult(failed=True, error="ComfyUI 任务已被中断", raw=entry)

        raw_outputs = entry.get("outputs") if isinstance(entry.get("outputs"), dict) else {}
        if status.get("completed") is False and not raw_outputs:
            return PollResult(done=False, progress=0.6, raw=entry)

        collected = self._collect_media_refs(raw_outputs, cfg.get("output_node_id"))
        if not collected:
            return PollResult(
                failed=True,
                error="ComfyUI 工作流已执行完成，但未检测到保存的输出文件（请确认包含 SaveImage / SaveVideo 节点）",
                raw=entry,
            )

        outputs: list[Output] = []
        auth_headers = self._auth_headers(ctx)
        for item, animated in collected:
            filename = str(item.get("filename") or "").strip()
            if not filename:
                continue
            subfolder = str(item.get("subfolder") or "")
            file_type = str(item.get("type") or "output")
            query = urlencode({"filename": filename, "subfolder": subfolder, "type": file_type})
            view_url = ctx.url(f"/view?{query}")
            data = await self.fetch_bytes(
                ctx,
                view_url,
                headers=ctx.headers,
                auth_headers=auth_headers,
            )
            kind, mime = _classify_media(filename, data, ctx.modality, animated=animated)
            outputs.append(
                Output(
                    data=data,
                    mime=mime,
                    kind="video" if kind == "video" else "image",
                    meta={"filename": filename, "subfolder": subfolder, "type": file_type},
                )
            )

        if cfg.get("free_memory_after"):
            await self._free_memory(ctx, headers)

        if not outputs:
            return PollResult(failed=True, error="未能从 ComfyUI 下载到有效的生成结果", raw=entry)
        return PollResult(done=True, outputs=outputs, progress=1.0, raw=entry)

    @staticmethod
    def _collect_media_refs(
        raw_outputs: dict[str, Any],
        output_node_id: Any = None,
    ) -> list[tuple[dict[str, Any], bool]]:
        def _extract_from_nodes(node_ids: list[str]) -> list[tuple[dict[str, Any], bool]]:
            saved: list[tuple[dict[str, Any], bool]] = []
            temp: list[tuple[dict[str, Any], bool]] = []
            seen: set[tuple[str, str, str]] = set()
            for nid in node_ids:
                node_out = raw_outputs.get(nid)
                if not isinstance(node_out, dict):
                    continue
                animated_raw = node_out.get("animated")
                animated = bool(
                    any(animated_raw) if isinstance(animated_raw, (list, tuple)) else animated_raw
                )
                for bucket in ("videos", "gifs", "images"):
                    items = node_out.get(bucket)
                    if not isinstance(items, list):
                        continue
                    is_anim = animated or bucket in ("videos", "gifs")
                    for item in items:
                        if not isinstance(item, dict) or not item.get("filename"):
                            continue
                        key = (
                            str(item.get("type") or "output"),
                            str(item.get("subfolder") or ""),
                            str(item.get("filename") or ""),
                        )
                        if key in seen:
                            continue
                        seen.add(key)
                        if key[0] == "temp":
                            temp.append((item, is_anim))
                        else:
                            saved.append((item, is_anim))
            return saved if saved else temp

        if output_node_id is not None and str(output_node_id) in raw_outputs:
            preferred = _extract_from_nodes([str(output_node_id)])
            if preferred:
                return preferred
        return _extract_from_nodes(list(raw_outputs.keys()))

    async def cancel(self, ctx: ProviderContext, handle: SubmitResult) -> None:
        prompt_id = str(handle.upstream_id or "").strip()
        if not prompt_id:
            return
        headers = self._headers(ctx)
        # 1. Remove from pending queue if not yet started.
        try:
            await ctx.client.post(
                ctx.url("/queue"),
                headers=headers,
                json={"delete": [prompt_id]},
                timeout=10.0,
            )
        except Exception:
            pass
        # 2. Interrupt if currently executing on GPU.
        should_interrupt = False
        try:
            q_resp = await ctx.client.get(ctx.url("/queue"), headers=headers, timeout=10.0)
            if q_resp.status_code == 200:
                q_data = q_resp.json()
                running_ids = {
                    str(item[1])
                    for item in (q_data.get("queue_running") or [])
                    if isinstance(item, list) and len(item) >= 2
                }
                should_interrupt = prompt_id in running_ids
            else:
                should_interrupt = True
        except Exception:
            should_interrupt = True
        if should_interrupt:
            try:
                await ctx.client.post(
                    ctx.url("/interrupt"),
                    headers=headers,
                    json={"prompt_id": prompt_id},
                    timeout=10.0,
                )
            except Exception:
                pass
