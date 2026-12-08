"""Subtitle tracks CRUD, SRT/WebVTT import/export and OpenAI-compatible transcription."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from .. import config, crypto, db
from ..core import router as routing
from ..core import storage, subtitles as sub_engine
from ..errors import Conflict, NotFound
from .deps import get_conn
from .schemas import SubtitleIn, SubtitleUpdateIn, TranscribeIn

router = APIRouter(prefix="/api/assets", tags=["subtitles"])


def _media_asset_or_404(conn: sqlite3.Connection, asset_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))
    if not row:
        raise NotFound("作品不存在")
    if row["kind"] not in ("video", "audio"):
        raise Conflict("只有视频或音频素材支持字幕与转写")
    return row


def _serialize_subtitle(row: dict[str, Any]) -> dict[str, Any]:
    segments = db.loads(row.get("segments"), [])
    return {
        "id": row["id"],
        "asset_id": row["asset_id"],
        "language": row["language"],
        "label": row["label"],
        "source": row["source"],
        "segments": segments,
        "segment_count": len(segments),
        "vtt_url": f"/api/assets/{row['asset_id']}/subtitles/{row['id']}/export?format=vtt&v={row['updated_at']}",
        "srt_url": f"/api/assets/{row['asset_id']}/subtitles/{row['id']}/export?format=srt&dl=1",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _subtitle_or_404(conn: sqlite3.Connection, asset_id: str, subtitle_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM asset_subtitles WHERE id = ? AND asset_id = ?",
        (subtitle_id, asset_id),
    )
    if not row:
        raise NotFound("字幕轨不存在")
    return row


@router.get("/{asset_id}/subtitles")
def list_subtitles(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _media_asset_or_404(conn, asset_id)
    rows = db.rows(
        conn,
        "SELECT * FROM asset_subtitles WHERE asset_id = ? ORDER BY created_at DESC",
        (asset_id,),
    )
    return {"items": [_serialize_subtitle(row) for row in rows]}


@router.post("/{asset_id}/subtitles")
def create_subtitle(
    asset_id: str,
    data: SubtitleIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _media_asset_or_404(conn, asset_id)
    if data.raw_text is not None:
        segments = sub_engine.parse_subtitle_text(data.raw_text)
        if not segments:
            raise Conflict("未从字幕文本中解析出有效时间轴，请检查 SRT 或 WebVTT 格式")
        source = "import"
    else:
        segments = sub_engine.normalize_segments([s.model_dump() for s in data.segments])
        source = data.source

    subtitle_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO asset_subtitles
          (id, asset_id, language, label, source, segments, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            subtitle_id,
            asset_id,
            (data.language or "zh").strip() or "zh",
            (data.label or "默认字幕").strip() or "默认字幕",
            source,
            db.dumps(segments),
            stamp,
            stamp,
        ),
    )
    return _serialize_subtitle(_subtitle_or_404(conn, asset_id, subtitle_id))


@router.put("/{asset_id}/subtitles/{subtitle_id}")
def update_subtitle(
    asset_id: str,
    subtitle_id: str,
    data: SubtitleUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _media_asset_or_404(conn, asset_id)
    row = _subtitle_or_404(conn, asset_id, subtitle_id)
    language = (data.language if data.language is not None else row["language"]).strip() or "zh"
    label = (data.label if data.label is not None else row["label"]).strip() or "默认字幕"
    segments = (
        sub_engine.normalize_segments([s.model_dump() for s in data.segments])
        if data.segments is not None
        else db.loads(row.get("segments"), [])
    )
    conn.execute(
        """
        UPDATE asset_subtitles
        SET language = ?, label = ?, segments = ?, updated_at = ?
        WHERE id = ? AND asset_id = ?
        """,
        (language, label, db.dumps(segments), db.now(), subtitle_id, asset_id),
    )
    return _serialize_subtitle(_subtitle_or_404(conn, asset_id, subtitle_id))


@router.delete("/{asset_id}/subtitles/{subtitle_id}")
def delete_subtitle(
    asset_id: str,
    subtitle_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _media_asset_or_404(conn, asset_id)
    _subtitle_or_404(conn, asset_id, subtitle_id)
    conn.execute(
        "DELETE FROM asset_subtitles WHERE id = ? AND asset_id = ?",
        (subtitle_id, asset_id),
    )
    return {"ok": True}


@router.get("/{asset_id}/subtitles/{subtitle_id}/export")
def export_subtitle(
    asset_id: str,
    subtitle_id: str,
    format: str = Query(default="vtt", pattern="^(vtt|srt)$"),
    dl: int = Query(default=0),
    conn: sqlite3.Connection = Depends(get_conn),
):
    _media_asset_or_404(conn, asset_id)
    row = _subtitle_or_404(conn, asset_id, subtitle_id)
    segments = db.loads(row.get("segments"), [])
    if format == "srt":
        content = sub_engine.format_srt(segments)
        media_type = "application/x-subrip; charset=utf-8"
        ext = "srt"
    else:
        content = sub_engine.format_vtt(segments)
        media_type = "text/vtt; charset=utf-8"
        ext = "vtt"
    headers = {"Cache-Control": "no-store"}
    if dl:
        headers["Content-Disposition"] = f'attachment; filename="oneframe-{asset_id[:8]}.{ext}"'
    return Response(content=content.encode("utf-8"), media_type=media_type, headers=headers)


def _pick_transcription_channel(
    conn: sqlite3.Connection, channel_id: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    if channel_id:
        channel = db.one(conn, "SELECT * FROM channels WHERE id = ?", (channel_id,))
        if not channel:
            raise NotFound("所选转写渠道不存在")
        if not channel.get("enabled"):
            raise Conflict("所选转写渠道已停用")
        if not channel.get("base_url"):
            raise Conflict("所选转写渠道缺少服务地址")
        key = routing.pick_key(conn, channel["id"])
        if not key:
            raise Conflict("所选转写渠道没有可用密钥（缺失或冷却中）")
        return channel, key

    candidates = db.rows(
        conn,
        """
        SELECT * FROM channels
        WHERE enabled = 1 AND base_url != '' AND protocol IN ('openai_image', 'openai_video')
        ORDER BY created_at
        """,
    )
    for channel in candidates:
        key = routing.pick_key(conn, channel["id"])
        if key:
            return channel, key
    raise Conflict(
        "没有可用于语音转写的 OpenAI 兼容渠道或密钥；请先在「模型与密钥」接入渠道，或直接导入/编辑 SRT/VTT 字幕"
    )


async def _call_transcription_api(
    *,
    base_url: str,
    api_key: str,
    headers: dict[str, str],
    audio_path: Path,
    model: str,
    language: str,
    duration_ms: int,
) -> list[dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/audio/transcriptions"
    req_headers = {**headers, "Authorization": f"Bearer {api_key}"}
    mime = storage.AUDIO_MIMES.get(audio_path.suffix.lower(), "audio/mpeg")
    form_data: dict[str, str] = {
        "model": model,
        "response_format": "verbose_json",
    }
    if language:
        form_data["language"] = language

    audio_bytes = audio_path.read_bytes()
    async with httpx.AsyncClient(timeout=180.0, follow_redirects=True) as client:
        resp = await client.post(
            url,
            headers=req_headers,
            data=form_data,
            files={"file": (audio_path.name, audio_bytes, mime)},
        )
    if resp.status_code >= 400:
        detail = ""
        try:
            body = resp.json()
            err = body.get("error")
            detail = err.get("message") if isinstance(err, dict) else str(err or body.get("detail") or "")
        except ValueError:
            detail = resp.text[:200]
        raise Conflict(f"转写服务返回 HTTP {resp.status_code}{('：' + detail) if detail else ''}")

    content_type = (resp.headers.get("content-type") or "").lower()
    if "json" in content_type or resp.text.lstrip().startswith("{"):
        payload = resp.json()
        raw_segments = payload.get("segments")
        if isinstance(raw_segments, list) and raw_segments:
            parsed = []
            for seg in raw_segments:
                text = str(seg.get("text") or "").strip()
                if not text:
                    continue
                start_ms = max(0, int(round(float(seg.get("start", 0)) * 1000)))
                end_ms = int(round(float(seg.get("end", 0)) * 1000))
                if end_ms <= start_ms:
                    end_ms = start_ms + 1500
                parsed.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
            if parsed:
                return sub_engine.normalize_segments(parsed)
        plain = str(payload.get("text") or "").strip()
        if plain:
            return sub_engine.normalize_segments(
                [{"start_ms": 0, "end_ms": max(duration_ms or 5000, 1000), "text": plain}]
            )
        raise Conflict("转写接口没有返回任何文本内容")

    parsed_text = sub_engine.parse_subtitle_text(resp.text)
    if parsed_text:
        return parsed_text
    plain = resp.text.strip()
    if plain:
        return sub_engine.normalize_segments(
            [{"start_ms": 0, "end_ms": max(duration_ms or 5000, 1000), "text": plain}]
        )
    raise Conflict("转写接口返回内容为空")


@router.post("/{asset_id}/transcribe")
async def transcribe_asset(
    asset_id: str,
    data: TranscribeIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    asset = _media_asset_or_404(conn, asset_id)
    source_path = storage.resolve_media(asset["path"])
    if not source_path:
        raise NotFound("媒体文件已丢失")

    channel, key_row = _pick_transcription_channel(conn, data.channel_id)
    api_key = crypto.decrypt(key_row["secret"])
    headers = db.loads(channel.get("headers"), {})

    temp_dir: Path | None = None
    audio_path = source_path
    try:
        if asset["kind"] == "video":
            temp_dir = Path(tempfile.mkdtemp(prefix="oneframe-transcribe-", dir=config.DATA_DIR))
            audio_path = temp_dir / "audio.mp3"
            try:
                storage.extract_audio_to_file(source_path, audio_path, fmt="mp3")
            except ValueError as exc:
                raise Conflict(str(exc)) from exc
        segments = await _call_transcription_api(
            base_url=channel["base_url"],
            api_key=api_key,
            headers=headers,
            audio_path=audio_path,
            model=data.model.strip(),
            language=data.language.strip(),
            duration_ms=int(asset.get("duration_ms") or 0),
        )
    finally:
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)

    subtitle_id = db.new_id()
    stamp = db.now()
    language = data.language.strip() or "auto"
    label = data.label.strip() or f"AI 转写（{data.model.strip()}）"
    conn.execute(
        """
        INSERT INTO asset_subtitles
          (id, asset_id, language, label, source, segments, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'transcribe', ?, ?, ?)
        """,
        (subtitle_id, asset_id, language, label, db.dumps(segments), stamp, stamp),
    )
    return _serialize_subtitle(_subtitle_or_404(conn, asset_id, subtitle_id))
