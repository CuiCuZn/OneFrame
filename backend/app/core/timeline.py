"""Multi-track timeline assembly from storyboard and ffmpeg final video render."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from .. import config, db
from . import storage, subtitles as sub_engine


def default_tracks() -> list[dict[str, Any]]:
    return [
        {"id": "v1", "kind": "video", "name": "主画面轨 V1", "muted": False, "clips": []},
        {"id": "a1", "kind": "audio", "name": "配音 / 音轨 A1", "muted": False, "clips": []},
        {"id": "s1", "kind": "subtitle", "name": "字幕轨 S1", "muted": False, "clips": []},
    ]


def normalize_tracks(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    tracks: list[dict[str, Any]] = []
    for t in raw or []:
        if not isinstance(t, dict) or t.get("kind") not in ("video", "audio", "subtitle"):
            continue
        clips: list[dict[str, Any]] = []
        for c in t.get("clips") or []:
            if not isinstance(c, dict):
                continue
            raw_vol = 1.0 if c.get("volume") is None else c.get("volume")
            try:
                vol_val = max(0.0, min(2.0, float(raw_vol)))
            except (TypeError, ValueError):
                vol_val = 1.0
            clips.append(
                {
                    "id": str(c.get("id") or db.new_id()[:10]),
                    "asset_id": (str(c["asset_id"]).strip() or None) if c.get("asset_id") else None,
                    "shot_id": (str(c["shot_id"]).strip() or None) if c.get("shot_id") else None,
                    "label": str(c.get("label") or ""),
                    "start_ms": max(0, int(c.get("start_ms") or 0)),
                    "duration_ms": max(100, int(c.get("duration_ms") or 4000)),
                    "trim_start_ms": max(0, int(c.get("trim_start_ms") or 0)),
                    "volume": vol_val,
                    "text": str(c.get("text") or ""),
                }
            )
        clips.sort(key=lambda item: item["start_ms"])
        tracks.append(
            {
                "id": str(t.get("id") or db.new_id()[:8]),
                "kind": t["kind"],
                "name": str(t.get("name") or t["kind"]),
                "muted": bool(t.get("muted")),
                "clips": clips,
            }
        )
    return tracks or default_tracks()


def timeline_duration_ms(tracks: list[dict[str, Any]]) -> int:
    end = 0
    for track in tracks:
        for clip in track.get("clips") or []:
            end = max(end, int(clip.get("start_ms", 0)) + int(clip.get("duration_ms", 0)))
    return end


def build_tracks_from_storyboard(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    """Convert ordered project scenes & shots into V1 video + A1 audio + S1 subtitle tracks."""

    shots = db.rows(
        conn,
        """
        SELECT sh.*, sc.scene_no
        FROM storyboard_shots sh
        JOIN story_scenes sc ON sc.id = sh.scene_id
        WHERE sh.project_id = ?
        ORDER BY sc.sort_order, sc.scene_no, sh.sort_order, sh.shot_no
        """,
        (project_id,),
    )
    video_clips: list[dict[str, Any]] = []
    audio_clips: list[dict[str, Any]] = []
    sub_clips: list[dict[str, Any]] = []
    cursor = 0
    for shot in shots:
        dur = max(500, int(shot.get("duration_ms") or 4000))
        hero_id = shot.get("hero_asset_id")
        audio_id = shot.get("audio_asset_id")
        audio_asset = (
            db.one(conn, "SELECT id, kind, duration_ms FROM assets WHERE id = ?", (audio_id,))
            if audio_id
            else None
        )
        if audio_asset and audio_asset["kind"] == "audio" and audio_asset.get("duration_ms"):
            audio_dur = int(audio_asset["duration_ms"])
            if audio_dur > dur:
                dur = audio_dur
        if hero_id:
            asset = db.one(conn, "SELECT id, kind, duration_ms FROM assets WHERE id = ?", (hero_id,))
            if asset and asset["kind"] in ("image", "video"):
                if asset["kind"] == "video" and asset.get("duration_ms") and int(asset["duration_ms"]) > 0:
                    dur = min(dur, int(asset["duration_ms"])) if dur > int(asset["duration_ms"]) else dur
                video_clips.append(
                    {
                        "id": db.new_id()[:10],
                        "asset_id": hero_id,
                        "shot_id": shot["id"],
                        "label": f"S{shot['scene_no']}-#{shot['shot_no']} {shot.get('title') or ''}".strip(),
                        "start_ms": cursor,
                        "duration_ms": dur,
                        "trim_start_ms": 0,
                        "volume": 1.0,
                        "text": "",
                    }
                )
        if audio_asset and audio_asset["kind"] == "audio":
            a_dur = int(audio_asset.get("duration_ms") or dur)
            audio_clips.append(
                {
                    "id": db.new_id()[:10],
                    "asset_id": audio_asset["id"],
                    "shot_id": shot["id"],
                    "label": f"S{shot['scene_no']}-#{shot['shot_no']} 配音",
                    "start_ms": cursor,
                    "duration_ms": max(300, min(dur, a_dur) if a_dur > 0 else dur),
                    "trim_start_ms": 0,
                    "volume": 1.0,
                    "text": "",
                }
            )
        dialogue = (shot.get("dialogue") or "").strip()
        if dialogue:
            sub_clips.append(
                {
                    "id": db.new_id()[:10],
                    "asset_id": None,
                    "shot_id": shot["id"],
                    "label": f"S{shot['scene_no']}-#{shot['shot_no']} 对白",
                    "start_ms": cursor,
                    "duration_ms": dur,
                    "trim_start_ms": 0,
                    "volume": 1.0,
                    "text": dialogue,
                }
            )
        cursor += dur

    return [
        {"id": "v1", "kind": "video", "name": "主画面轨 V1", "muted": False, "clips": video_clips},
        {"id": "a1", "kind": "audio", "name": "配音 / 音轨 A1", "muted": False, "clips": audio_clips},
        {"id": "s1", "kind": "subtitle", "name": "字幕轨 S1", "muted": False, "clips": sub_clips},
    ]


def collect_subtitle_segments(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw: list[dict[str, Any]] = []
    for track in tracks:
        if track.get("kind") != "subtitle" or track.get("muted"):
            continue
        for clip in track.get("clips") or []:
            text = (clip.get("text") or "").strip()
            if not text:
                continue
            start_ms = max(0, int(clip.get("start_ms") or 0))
            end_ms = start_ms + max(200, int(clip.get("duration_ms") or 2000))
            raw.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    return sub_engine.normalize_segments(raw)


def render_timeline(conn: sqlite3.Connection, timeline: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Render video + audio tracks via local ffmpeg into a final MP4 asset record.

    Returns ``(storage_record, subtitle_segments)``.
    """

    ffmpeg = storage.media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法合成导出视频")

    tracks = normalize_tracks(db.loads(timeline.get("tracks"), []))
    width = int(timeline.get("width") or 1280)
    height = int(timeline.get("height") or 720)
    # libx264 requires even dimensions
    width = width - (width % 2)
    height = height - (height % 2)
    fps = int(timeline.get("fps") or 24)

    video_clips: list[dict[str, Any]] = []
    for track in tracks:
        if track["kind"] == "video" and not track.get("muted"):
            video_clips.extend(track["clips"])
    video_clips.sort(key=lambda c: c["start_ms"])
    if not video_clips:
        raise ValueError("时间线画面轨没有可导出的素材片段")

    audio_clips: list[dict[str, Any]] = []
    for track in tracks:
        if track["kind"] == "audio" and not track.get("muted"):
            audio_clips.extend(track["clips"])
    audio_clips.sort(key=lambda c: c["start_ms"])

    workdir = Path(tempfile.mkdtemp(prefix="oneframe-render-", dir=config.DATA_DIR))
    try:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
            f"fps={fps},format=yuv420p"
        )
        segment_paths: list[Path] = []
        total_sec = 0.0
        cursor_ms = 0

        for idx, clip in enumerate(video_clips):
            asset_id = clip.get("asset_id")
            if not asset_id:
                continue
            asset = db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))
            if not asset:
                raise ValueError(f"画面片段 #{idx + 1} 关联的作品不存在")
            src_path = storage.resolve_media(asset["path"])
            if not src_path:
                raise ValueError(f"画面片段 #{idx + 1} 对应的本地文件已丢失")
            if asset["kind"] not in ("image", "video"):
                continue

            # Preserve timeline start_ms gaps with black filler so V1 stays in sync with A1/S1.
            clip_start_ms = max(0, int(clip.get("start_ms") or 0))
            if clip_start_ms > cursor_ms + 50:
                gap_sec = (clip_start_ms - cursor_ms) / 1000.0
                gap_out = workdir / f"gap_{idx:04d}.mp4"
                gap_cmd = [
                    ffmpeg, "-y", "-f", "lavfi",
                    "-i", f"color=c=black:s={width}x{height}:r={fps}:d={gap_sec:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-pix_fmt", "yuv420p", "-an", str(gap_out),
                ]
                storage._run_media(gap_cmd, max(60.0, gap_sec * 3), f"填充画面间隙 {idx + 1}")
                segment_paths.append(gap_out)
                total_sec += gap_sec
                cursor_ms = clip_start_ms

            dur_ms = max(200, int(clip["duration_ms"]))
            dur_sec = dur_ms / 1000.0
            trim_sec = max(0.0, int(clip.get("trim_start_ms") or 0) / 1000.0)
            seg_out = workdir / f"seg_{idx:04d}.mp4"

            if asset["kind"] == "image":
                cmd = [
                    ffmpeg, "-y", "-loop", "1", "-t", f"{dur_sec:.3f}",
                    "-i", str(src_path),
                    "-vf", vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-an", str(seg_out),
                ]
            else:
                cmd = [
                    ffmpeg, "-y", "-ss", f"{trim_sec:.3f}", "-i", str(src_path),
                    "-t", f"{dur_sec:.3f}",
                    "-vf", vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-an", str(seg_out),
                ]
            storage._run_media(cmd, max(60.0, dur_sec * 4), f"渲染画面片段 {idx + 1}")
            segment_paths.append(seg_out)
            total_sec += dur_sec
            cursor_ms = max(cursor_ms, clip_start_ms) + dur_ms

        if not segment_paths:
            raise ValueError("画面轨没有有效的图像或视频片段")

        concat_txt = workdir / "concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{p.name}'" for p in segment_paths),
            encoding="utf-8",
        )
        video_only = workdir / "video_only.mp4"
        storage._run_media(
            [
                ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-c", "copy", str(video_only),
            ],
            max(60.0, total_sec * 2),
            "拼接画面轨",
        )

        # Optional audio mixing (skip silent videos that lack an audio stream)
        valid_audio: list[tuple[Path, dict[str, Any]]] = []
        for clip in audio_clips:
            aid = clip.get("asset_id")
            if not aid:
                continue
            row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (aid,))
            if not row or row["kind"] not in ("audio", "video"):
                continue
            path = storage.resolve_media(row["path"])
            if not path:
                continue
            if row["kind"] == "video" and not storage.probe_audio(path).get("has_audio"):
                continue
            valid_audio.append((path, clip))

        final_mp4 = workdir / "final.mp4"
        if valid_audio:
            cmd = [ffmpeg, "-y", "-i", str(video_only)]
            filter_parts: list[str] = []
            mix_inputs: list[str] = []
            for a_idx, (a_path, clip) in enumerate(valid_audio, start=1):
                cmd.extend(["-i", str(a_path)])
                trim_s = max(0.0, int(clip.get("trim_start_ms") or 0) / 1000.0)
                dur_s = max(0.2, int(clip["duration_ms"]) / 1000.0)
                delay_ms = max(0, int(clip["start_ms"]))
                vol = float(clip.get("volume", 1.0))
                tag = f"a{a_idx}"
                filter_parts.append(
                    f"[{a_idx}:a]atrim=start={trim_s:.3f}:duration={dur_s:.3f},asetpts=PTS-STARTPTS,"
                    f"volume={vol:.2f},adelay={delay_ms}:all=1[{tag}]"
                )
                mix_inputs.append(f"[{tag}]")
            if len(mix_inputs) == 1:
                filter_graph = (
                    ";".join(filter_parts)
                    + f";{mix_inputs[0]}apad=whole_dur={total_sec:.3f}[aout]"
                )
            else:
                filter_graph = (
                    ";".join(filter_parts)
                    + f";{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,"
                    + f"apad=whole_dur={total_sec:.3f}[aout]"
                )
            cmd.extend(
                [
                    "-filter_complex", filter_graph,
                    "-map", "0:v:0", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{total_sec:.3f}", "-movflags", "+faststart", str(final_mp4),
                ]
            )
            storage._run_media(cmd, max(90.0, total_sec * 3), "混音与合成导出")
        else:
            shutil.move(str(video_only), final_mp4)

        if not final_mp4.exists() or final_mp4.stat().st_size == 0:
            raise ValueError("成片渲染未产生有效文件")
        if final_mp4.stat().st_size > config.MAX_ASSET_BYTES:
            raise ValueError("导出的成片超过单文件大小上限")

        record = storage.adopt_video_file(final_mp4)
        subtitle_segments = collect_subtitle_segments(tracks)
        return record, subtitle_segments
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
