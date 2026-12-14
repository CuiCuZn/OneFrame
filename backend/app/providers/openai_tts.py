"""OpenAI-compatible Text-to-Speech (TTS) protocol adapter (/v1/audio/speech).

Compatible with OpenAI TTS, SiliconFlow CosyVoice, Fish-Speech / Kokoro local
gateways, Doubao / MiniMax OpenAI-compatible speech endpoints, etc.
"""

from __future__ import annotations

from typing import Any

from ..errors import ProviderError, Unsupported
from .base import (
    Adapter,
    GenRequest,
    Output,
    ProviderContext,
    SubmitResult,
    raise_for_status,
)

BUILTIN_VOICES: list[dict[str, str]] = [
    {"id": "alloy", "name": "Alloy（中性沉稳）", "gender": "neutral", "style": "旁白 / 通用"},
    {"id": "nova", "name": "Nova（清亮女声）", "gender": "female", "style": "年轻女主 / 活力"},
    {"id": "shimmer", "name": "Shimmer（温柔女声）", "gender": "female", "style": "知性 / 抒情"},
    {"id": "coral", "name": "Coral（自然女声）", "gender": "female", "style": "对话 / 亲切"},
    {"id": "echo", "name": "Echo（磁性男声）", "gender": "male", "style": "沉稳男主 / 叙事"},
    {"id": "onyx", "name": "Onyx（低沉男声）", "gender": "male", "style": "反派 / 纪录片"},
    {"id": "fable", "name": "Fable（戏剧表现）", "gender": "neutral", "style": "故事 / 漫剧"},
    {"id": "sage", "name": "Sage（温和冷静）", "gender": "female", "style": "解说 / 理性"},
    {"id": "ash", "name": "Ash（清朗男声）", "gender": "male", "style": "青年 / 日常"},
]

FORMAT_MIMES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "flac": "audio/flac",
    "aac": "audio/aac",
}


class OpenAITTSAdapter(Adapter):
    protocol = "openai_tts"
    label = "OpenAI 兼容语音合成 (TTS)"
    modalities = {"audio"}
    supports_reference = False
    supports_video = False
    supports_audio = True
    param_keys = ("voice", "speed", "response_format")
    about = "对接 /v1/audio/speech，兼容 OpenAI TTS、硅基流动 CosyVoice、Fish-Speech 与兼容配音网关。"

    def validate(self, req: GenRequest) -> None:
        super().validate(req)
        if not req.prompt.strip():
            raise Unsupported("语音合成需要提供台词文本")
        if req.count != 1:
            raise Unsupported("语音合成任务每次只能生成一条音频")

    async def submit(self, ctx: ProviderContext) -> SubmitResult:
        req = ctx.request
        voice = str(req.params.get("voice") or ctx.overrides.get("default_voice") or "alloy").strip()
        fmt = str(req.params.get("response_format") or ctx.overrides.get("response_format") or "mp3").lower().strip()
        if fmt not in FORMAT_MIMES:
            fmt = "mp3"
        try:
            speed = max(0.25, min(4.0, float(req.params.get("speed") or 1.0)))
        except (TypeError, ValueError):
            speed = 1.0

        body: dict[str, Any] = {
            "model": req.model,
            "input": req.prompt.strip(),
            "voice": voice,
            "speed": speed,
            "response_format": fmt,
        }
        instructions = str(req.params.get("instructions") or "").strip()
        if instructions:
            body["instructions"] = instructions

        headers = {"Content-Type": "application/json", **ctx.headers}
        if ctx.api_key:
            headers["Authorization"] = f"Bearer {ctx.api_key}"

        path = str(ctx.overrides.get("speech_path") or "/audio/speech")
        response = await ctx.client.post(
            ctx.url(path),
            headers=headers,
            json=body,
            timeout=ctx.timeout,
        )
        raise_for_status(response, "语音合成")
        raw = response.content
        if not raw:
            raise ProviderError("语音合成服务返回空音频", kind="upstream")
        mime = response.headers.get("content-type", "").split(";")[0].strip() or FORMAT_MIMES[fmt]
        if not mime.startswith("audio/"):
            mime = FORMAT_MIMES[fmt]
        return SubmitResult(
            outputs=[
                Output(
                    data=raw,
                    mime=mime,
                    kind="audio",
                    meta={"voice": voice, "speed": speed, "format": fmt},
                )
            ]
        )
