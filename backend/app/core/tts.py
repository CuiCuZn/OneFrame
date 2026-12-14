"""Configurable TTS engine supporting OpenAI-compatible ``/audio/speech`` and native CosyVoice 2/3.

Supports:
1. ``openai_speech``: ``POST {base_url}/audio/speech`` (OpenAI, SiliconFlow, local
   OpenAI-compatible CosyVoice / F5-TTS / Fish Speech gateways).
2. ``cosyvoice``: Alibaba CosyVoice 2/3 native FastAPI server (``/inference_zero_shot``
   with ``tts_text`` + ``prompt_wav`` + ``prompt_text``, or ``/inference_sft`` when no
   reference audio is attached). Raw PCM streams returned by stock CosyVoice FastAPI
   servers are automatically wrapped into a standard WAV container.
"""

from __future__ import annotations

import base64
import io
import sqlite3
import wave
from pathlib import Path
from typing import Any

import httpx

from .. import config, crypto, db
from ..errors import Conflict
from . import net

TTS_PROVIDERS = ("openai_speech", "cosyvoice")

_FMT_TO_MIME = {
    "wav": ("audio/wav", ".wav"),
    "mp3": ("audio/mpeg", ".mp3"),
    "mpeg": ("audio/mpeg", ".mp3"),
    "flac": ("audio/flac", ".flac"),
    "ogg": ("audio/ogg", ".ogg"),
    "opus": ("audio/ogg", ".ogg"),
    "aac": ("audio/aac", ".aac"),
    "m4a": ("audio/mp4", ".m4a"),
}


def _decrypt_key(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    try:
        return crypto.decrypt(value).strip()
    except Exception:
        return value


def get_config(conn: sqlite3.Connection) -> dict[str, Any]:
    provider = db.setting(conn, "tts_provider", "openai_speech").strip().lower()
    if provider not in TTS_PROVIDERS:
        provider = "openai_speech"
    base_url = db.setting(conn, "tts_base_url", "").strip().rstrip("/")
    api_key = _decrypt_key(db.setting(conn, "tts_api_key", ""))
    model = db.setting(conn, "tts_model", "").strip()
    voice = db.setting(conn, "tts_voice", "").strip()
    return {
        "provider": provider,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "voice": voice,
        "configured": bool(base_url),
    }


def _sniff_audio(data: bytes, content_type: str = "", fallback_fmt: str = "wav") -> tuple[str, str]:
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav", ".wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "audio/mpeg", ".mp3"
    if data[:4] == b"fLaC":
        return "audio/flac", ".flac"
    if data[:4] == b"OggS":
        return "audio/ogg", ".ogg"
    if len(data) >= 8 and data[4:8] == b"ftyp":
        return "audio/mp4", ".m4a"
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct in ("audio/wav", "audio/x-wav", "audio/wave"):
        return "audio/wav", ".wav"
    if ct in ("audio/mpeg", "audio/mp3"):
        return "audio/mpeg", ".mp3"
    if ct == "audio/flac":
        return "audio/flac", ".flac"
    if ct in ("audio/ogg", "audio/opus"):
        return "audio/ogg", ".ogg"
    return _FMT_TO_MIME.get(fallback_fmt.lower(), ("audio/wav", ".wav"))


def _wrap_pcm_as_wav(pcm_bytes: bytes, sample_rate: int = 22050) -> bytes:
    """Wrap raw 16-bit mono PCM bytes from stock CosyVoice FastAPI server into a playable WAV."""

    # Ensure even byte count for 16-bit samples.
    if len(pcm_bytes) % 2 == 1:
        pcm_bytes = pcm_bytes[:-1]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _probe_bytes_duration_ms(data: bytes, ext: str) -> int:
    if ext == ".wav" and data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                rate = wf.getframerate()
                frames = wf.getnframes()
                if rate > 0 and frames > 0:
                    return int(round((frames / rate) * 1000))
        except Exception:
            return 0
    return 0


async def synthesize(
    conn: sqlite3.Connection,
    *,
    text: str,
    voice: str = "",
    prompt_wav_path: Path | None = None,
    prompt_text: str = "",
    speed: float = 1.0,
    response_format: str = "wav",
    timeout: float = 120.0,
    override: dict[str, str] | None = None,
) -> tuple[bytes, str, str]:
    """Synthesize speech audio bytes via the configured TTS provider.

    Returns ``(audio_bytes, mime, ext)``.
    """

    clean_text = (text or "").strip()
    if not clean_text:
        raise Conflict("配音文本不能为空")

    saved = get_config(conn)
    provider = saved["provider"]
    base_url = saved["base_url"]
    api_key = saved["api_key"]
    model = saved["model"]
    default_voice = saved["voice"]

    if override:
        if override.get("provider") in TTS_PROVIDERS:
            provider = str(override["provider"])
        if override.get("base_url") is not None and str(override["base_url"]).strip():
            base_url = str(override["base_url"]).strip().rstrip("/")
        if override.get("model") is not None:
            model = str(override["model"]).strip()
        if override.get("voice") is not None:
            default_voice = str(override["voice"]).strip()
        raw_key = str(override.get("api_key") or "").strip()
        if raw_key and "•" not in raw_key:
            api_key = raw_key

    if not base_url:
        raise Conflict("请先在「设置 → AI 配音引擎（TTS）」填写服务地址")

    chosen_voice = (voice or "").strip() or default_voice
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if provider == "cosyvoice":
        return await _synthesize_cosyvoice(
            base_url=base_url,
            headers=headers,
            text=clean_text,
            speaker=chosen_voice or "中文女",
            prompt_wav_path=prompt_wav_path,
            prompt_text=(prompt_text or "").strip(),
            timeout=timeout,
        )

    return await _synthesize_openai_speech(
        base_url=base_url,
        headers=headers,
        text=clean_text,
        model=model or "tts-1",
        voice=chosen_voice or "alloy",
        speed=max(0.5, min(2.0, float(speed or 1.0))),
        response_format=(response_format or "wav").strip().lower(),
        timeout=timeout,
    )


async def _synthesize_openai_speech(
    *,
    base_url: str,
    headers: dict[str, str],
    text: str,
    model: str,
    voice: str,
    speed: float,
    response_format: str,
    timeout: float,
) -> tuple[bytes, str, str]:
    endpoint = base_url if base_url.endswith("/audio/speech") else f"{base_url}/audio/speech"
    endpoint = await net.validate_url_async(
        endpoint,
        allow_private=config.ALLOW_LOCAL_UPSTREAMS,
        error_cls=Conflict,
        label="TTS 服务地址",
    )
    fmt = response_format if response_format in _FMT_TO_MIME else "wav"
    body: dict[str, Any] = {
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": fmt,
        "speed": speed,
    }
    req_headers = {**headers, "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        resp = await client.post(endpoint, headers=req_headers, json=body)
        if resp.status_code >= 400:
            snippet = (resp.text or "")[:240].strip()
            raise Conflict(f"TTS 接口返回 HTTP {resp.status_code}：{snippet or '生成失败'}")
        data = resp.content
        ct = (resp.headers.get("content-type") or "").lower()
    if not data:
        raise Conflict("TTS 接口返回了空音频")
    if "application/json" in ct or "text/html" in ct:
        raise Conflict(f"TTS 接口返回了非音频内容：{data[:200].decode('utf-8', errors='replace')}")
    mime, ext = _sniff_audio(data, ct, fallback_fmt=fmt)
    return data, mime, ext


async def _synthesize_cosyvoice(
    *,
    base_url: str,
    headers: dict[str, str],
    text: str,
    speaker: str,
    prompt_wav_path: Path | None,
    prompt_text: str,
    timeout: float,
) -> tuple[bytes, str, str]:
    has_ref = bool(prompt_wav_path and prompt_wav_path.exists())
    route = "/inference_zero_shot" if has_ref else "/inference_sft"
    endpoint = await net.validate_url_async(
        f"{base_url}{route}",
        allow_private=config.ALLOW_LOCAL_UPSTREAMS,
        error_cls=Conflict,
        label="CosyVoice 服务地址",
    )

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        if has_ref and prompt_wav_path is not None:
            ref_bytes = prompt_wav_path.read_bytes()
            ref_mime = "audio/wav" if prompt_wav_path.suffix.lower() == ".wav" else "audio/mpeg"
            resp = await client.post(
                endpoint,
                headers=headers,
                data={"tts_text": text, "prompt_text": prompt_text},
                files={"prompt_wav": (prompt_wav_path.name, ref_bytes, ref_mime)},
            )
            # Some CosyVoice builds require prompt_text for zero_shot; fall back to cross_lingual if blank.
            if resp.status_code in (400, 422) and not prompt_text:
                alt = await net.validate_url_async(
                    f"{base_url}/inference_cross_lingual",
                    allow_private=config.ALLOW_LOCAL_UPSTREAMS,
                    error_cls=Conflict,
                    label="CosyVoice 服务地址",
                )
                resp = await client.post(
                    alt,
                    headers=headers,
                    data={"tts_text": text},
                    files={"prompt_wav": (prompt_wav_path.name, ref_bytes, ref_mime)},
                )
        else:
            resp = await client.post(
                endpoint,
                headers=headers,
                data={"tts_text": text, "spk_id": speaker},
            )
        if resp.status_code >= 400:
            snippet = (resp.text or "")[:240].strip()
            raise Conflict(f"CosyVoice 接口返回 HTTP {resp.status_code}：{snippet or '生成失败'}")
        data = resp.content
        ct = (resp.headers.get("content-type") or "").lower()
        sr_header = resp.headers.get("x-sample-rate")

    if not data:
        raise Conflict("CosyVoice 返回了空音频")
    if "application/json" in ct or "text/html" in ct:
        raise Conflict(f"CosyVoice 返回了非音频内容：{data[:200].decode('utf-8', errors='replace')}")

    # Stock CosyVoice FastAPI server streams raw int16 PCM bytes without RIFF header; wrap into WAV.
    is_container = (
        (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE")
        or data[:3] == b"ID3"
        or data[:4] in (b"fLaC", b"OggS")
        or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)
    )
    if not is_container:
        try:
            sr = int(sr_header) if sr_header else 22050
        except ValueError:
            sr = 22050
        data = _wrap_pcm_as_wav(data, sample_rate=max(8000, min(96000, sr)))
        return data, "audio/wav", ".wav"

    mime, ext = _sniff_audio(data, ct, fallback_fmt="wav")
    return data, mime, ext


async def test_connection(
    conn: sqlite3.Connection,
    *,
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    voice: str | None = None,
    text: str = "你好，这是一段配音连通性测试。",
) -> dict[str, Any]:
    override: dict[str, str] = {}
    if provider:
        override["provider"] = provider
    if base_url is not None and base_url.strip():
        override["base_url"] = base_url.strip()
    if model is not None:
        override["model"] = model.strip()
    if voice is not None:
        override["voice"] = voice.strip()
    if api_key is not None and api_key.strip() and "•" not in api_key:
        override["api_key"] = api_key.strip()

    used_provider = override.get("provider") or get_config(conn)["provider"]
    try:
        audio_bytes, mime, ext = await synthesize(
            conn,
            text=text.strip() or "你好，这是一段配音测试。",
            timeout=30.0,
            override=override or None,
        )
    except Conflict as exc:
        return {"ok": False, "provider": used_provider, "bytes": 0, "duration_ms": 0, "message": exc.message}
    except httpx.TimeoutException:
        return {"ok": False, "provider": used_provider, "bytes": 0, "duration_ms": 0, "message": "TTS 连接超时（30s）"}
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "provider": used_provider,
            "bytes": 0,
            "duration_ms": 0,
            "message": f"无法连接 TTS 服务：{type(exc).__name__}",
        }
    except Exception as exc:
        return {"ok": False, "provider": used_provider, "bytes": 0, "duration_ms": 0, "message": f"测试失败：{exc}"}

    dur_ms = _probe_bytes_duration_ms(audio_bytes, ext)
    data_url = (
        f"data:{mime};base64,{base64.b64encode(audio_bytes).decode('ascii')}"
        if len(audio_bytes) <= 2 * 1024 * 1024
        else ""
    )
    dur_part = f"，时长 {dur_ms / 1000:.2f}s" if dur_ms > 0 else ""
    return {
        "ok": True,
        "provider": used_provider,
        "bytes": len(audio_bytes),
        "mime": mime,
        "duration_ms": dur_ms,
        "audio_data_url": data_url,
        "message": f"配音测试成功（{used_provider} · {len(audio_bytes) / 1024:.1f} KB{dur_part}）",
    }
