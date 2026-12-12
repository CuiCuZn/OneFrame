"""Multi-track timeline CRUD, snapshots, storyboard sync and ffmpeg MP4 render."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Body, Depends

from .. import db
from ..core import lineage, timeline as tl_engine
from ..errors import Conflict, NotFound
from . import assets as assets_api
from .deps import get_conn
from .schemas import TimelineCreateIn, TimelineRenderIn, TimelineUpdateIn

router = APIRouter(prefix="/api/projects", tags=["timelines"])


def _project_or_404(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM projects WHERE id = ?", (project_id,))
    if not row:
        raise NotFound("项目不存在")
    return row


def _timeline_or_404(conn: sqlite3.Connection, project_id: str, timeline_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM timelines WHERE id = ? AND project_id = ?",
        (timeline_id, project_id),
    )
    if not row:
        raise NotFound("时间线不存在")
    return row


def _save_snapshot(conn: sqlite3.Connection, timeline_id: str, tracks: list[dict], label: str) -> str:
    snap_id = db.new_id()
    conn.execute(
        "INSERT INTO timeline_snapshots(id, timeline_id, label, tracks, created_at) VALUES (?, ?, ?, ?, ?)",
        (snap_id, timeline_id, label.strip() or "自动快照", db.dumps(tracks), db.now()),
    )
    return snap_id


def _serialize_timeline(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    *,
    detail: bool = False,
) -> dict[str, Any]:
    tracks = tl_engine.normalize_tracks(db.loads(row.get("tracks"), []))
    clip_count = sum(len(t.get("clips") or []) for t in tracks)
    data: dict[str, Any] = {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "width": int(row.get("width") or 1280),
        "height": int(row.get("height") or 720),
        "fps": int(row.get("fps") or 24),
        "tracks": tracks,
        "clip_count": clip_count,
        "duration_ms": tl_engine.timeline_duration_ms(tracks),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if detail:
        asset_ids = {
            clip["asset_id"]
            for track in tracks
            for clip in track.get("clips") or []
            if clip.get("asset_id")
        }
        asset_map: dict[str, dict[str, Any]] = {}
        if asset_ids:
            marks = ",".join("?" for _ in asset_ids)
            for arow in db.rows(conn, f"SELECT * FROM assets WHERE id IN ({marks})", list(asset_ids)):
                asset_map[arow["id"]] = lineage.asset_brief(arow)
        snapshots = db.rows(
            conn,
            "SELECT id, label, created_at FROM timeline_snapshots WHERE timeline_id = ? ORDER BY created_at DESC LIMIT 30",
            (row["id"],),
        )
        data["asset_map"] = asset_map
        data["snapshots"] = snapshots
    return data


@router.get("/{project_id}/timelines")
def list_timelines(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _project_or_404(conn, project_id)
    rows = db.rows(
        conn,
        "SELECT * FROM timelines WHERE project_id = ? ORDER BY updated_at DESC",
        (project_id,),
    )
    return {"items": [_serialize_timeline(conn, row) for row in rows]}


@router.post("/{project_id}/timelines")
def create_timeline(
    project_id: str,
    data: TimelineCreateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    tracks = (
        tl_engine.build_tracks_from_storyboard(conn, project_id)
        if data.from_storyboard
        else tl_engine.default_tracks()
    )
    tl_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO timelines(id, project_id, name, width, height, fps, tracks, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (tl_id, project_id, data.name.strip(), data.width, data.height, data.fps, db.dumps(tracks), stamp, stamp),
    )
    _save_snapshot(conn, tl_id, tracks, "初始版本")
    return _serialize_timeline(conn, _timeline_or_404(conn, project_id, tl_id), detail=True)


@router.get("/{project_id}/timelines/{timeline_id}")
def get_timeline(
    project_id: str,
    timeline_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _timeline_or_404(conn, project_id, timeline_id)
    return _serialize_timeline(conn, row, detail=True)


@router.put("/{project_id}/timelines/{timeline_id}")
def update_timeline(
    project_id: str,
    timeline_id: str,
    data: TimelineUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _timeline_or_404(conn, project_id, timeline_id)
    name = (data.name.strip() if data.name is not None else row["name"]) or "主时间线"
    width = int(data.width) if data.width is not None else int(row["width"])
    height = int(data.height) if data.height is not None else int(row["height"])
    fps = int(data.fps) if data.fps is not None else int(row["fps"])
    tracks = (
        tl_engine.normalize_tracks([t.model_dump() for t in data.tracks])
        if data.tracks is not None
        else tl_engine.normalize_tracks(db.loads(row.get("tracks"), []))
    )
    stamp = db.now()
    conn.execute(
        """
        UPDATE timelines
        SET name = ?, width = ?, height = ?, fps = ?, tracks = ?, updated_at = ?
        WHERE id = ? AND project_id = ?
        """,
        (name, width, height, fps, db.dumps(tracks), stamp, timeline_id, project_id),
    )
    if data.save_snapshot:
        _save_snapshot(conn, timeline_id, tracks, data.snapshot_label or "手动快照")
    return _serialize_timeline(conn, _timeline_or_404(conn, project_id, timeline_id), detail=True)


@router.delete("/{project_id}/timelines/{timeline_id}")
def delete_timeline(
    project_id: str,
    timeline_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _timeline_or_404(conn, project_id, timeline_id)
    conn.execute("DELETE FROM timelines WHERE id = ? AND project_id = ?", (timeline_id, project_id))
    return {"ok": True}


@router.post("/{project_id}/timelines/{timeline_id}/sync-storyboard")
def sync_from_storyboard(
    project_id: str,
    timeline_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _timeline_or_404(conn, project_id, timeline_id)
    old_tracks = tl_engine.normalize_tracks(db.loads(row.get("tracks"), []))
    _save_snapshot(conn, timeline_id, old_tracks, "同步分镜前备份")

    fresh = tl_engine.build_tracks_from_storyboard(conn, project_id)
    fresh_audio = next((t for t in fresh if t["kind"] == "audio"), None)
    fresh_has_voice = bool(fresh_audio and fresh_audio.get("clips"))

    # Preserve user's manual audio/BGM tracks so voice/BGM work isn't lost on storyboard sync.
    existing_audio = [t for t in old_tracks if t["kind"] == "audio" and t.get("clips")]
    if fresh_has_voice:
        manual_tracks: list[dict[str, Any]] = []
        for idx, track in enumerate(existing_audio):
            manual_clips = [c for c in track.get("clips") or [] if not c.get("shot_id")]
            if manual_clips:
                track_id = track["id"] if track["id"] != "a1" else f"a{idx + 2}"
                manual_tracks.append(
                    {
                        **track,
                        "id": track_id,
                        "name": track["name"] if track["id"] != "a1" else "BGM / 手动音轨 A2",
                        "clips": manual_clips,
                    }
                )
        for extra in manual_tracks:
            fresh.append(extra)
    elif existing_audio:
        fresh = [t for t in fresh if t["kind"] != "audio"]
        fresh.insert(1, existing_audio[0])
        for extra in existing_audio[1:]:
            fresh.append(extra)

    conn.execute(
        "UPDATE timelines SET tracks = ?, updated_at = ? WHERE id = ? AND project_id = ?",
        (db.dumps(fresh), db.now(), timeline_id, project_id),
    )
    return _serialize_timeline(conn, _timeline_or_404(conn, project_id, timeline_id), detail=True)


@router.post("/{project_id}/timelines/{timeline_id}/snapshots/{snapshot_id}/restore")
def restore_snapshot(
    project_id: str,
    timeline_id: str,
    snapshot_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _timeline_or_404(conn, project_id, timeline_id)
    snap = db.one(
        conn,
        "SELECT * FROM timeline_snapshots WHERE id = ? AND timeline_id = ?",
        (snapshot_id, timeline_id),
    )
    if not snap:
        raise NotFound("历史快照不存在")
    old_tracks = tl_engine.normalize_tracks(db.loads(row.get("tracks"), []))
    _save_snapshot(conn, timeline_id, old_tracks, "恢复前自动备份")
    restored_tracks = tl_engine.normalize_tracks(db.loads(snap.get("tracks"), []))
    conn.execute(
        "UPDATE timelines SET tracks = ?, updated_at = ? WHERE id = ? AND project_id = ?",
        (db.dumps(restored_tracks), db.now(), timeline_id, project_id),
    )
    return _serialize_timeline(conn, _timeline_or_404(conn, project_id, timeline_id), detail=True)


@router.post("/{project_id}/timelines/{timeline_id}/render")
def render_timeline_video(
    project_id: str,
    timeline_id: str,
    data: TimelineRenderIn | None = Body(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _timeline_or_404(conn, project_id, timeline_id)
    opts = data or TimelineRenderIn()
    try:
        record, subtitle_segments = tl_engine.render_timeline(
            conn,
            row,
            burn_subtitles=opts.burn_subtitles,
            transition=opts.transition,
            transition_ms=opts.transition_ms,
            ken_burns=opts.ken_burns,
            keep_video_audio=opts.keep_video_audio,
            bgm_ducking=opts.bgm_ducking,
        )
    except ValueError as exc:
        raise Conflict(str(exc)) from exc

    asset_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO assets
          (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
           prompt, model_name, origin, meta, root_id, tool, version, project_id, created_at)
        VALUES (?, 'video', ?, ?, ?, ?, ?, ?, ?, ?, '时间线合成', 'rendered', ?, ?, 'timeline_render', 1, ?, ?)
        """,
        (
            asset_id,
            record["path"],
            record.get("thumb_path"),
            record.get("thumb_path"),
            record.get("width"),
            record.get("height"),
            record.get("duration_ms"),
            record.get("bytes"),
            f"成片导出：{row['name']}",
            db.dumps(
                {
                    "timeline_id": timeline_id,
                    "timeline_name": row["name"],
                    "render_options": opts.model_dump(),
                }
            ),
            asset_id,
            project_id,
            stamp,
        ),
    )
    subtitle_id = None
    if subtitle_segments:
        subtitle_id = db.new_id()
        conn.execute(
            """
            INSERT INTO asset_subtitles
              (id, asset_id, language, label, source, segments, created_at, updated_at)
            VALUES (?, ?, 'zh', ?, 'manual', ?, ?, ?)
            """,
            (subtitle_id, asset_id, f"{row['name']} 字幕", db.dumps(subtitle_segments), stamp, stamp),
        )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    item = assets_api.serialize(db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,)))
    return {"item": item, "subtitle_id": subtitle_id}
