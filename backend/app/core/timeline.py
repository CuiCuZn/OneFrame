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
        audio_id = shot.get("audio_asset_id")
        audio_asset = (
            db.one(conn, "SELECT id, kind, duration_ms FROM assets WHERE id = ?", (audio_id,))
            if audio_id
            else None
        )
        has_voice = bool(audio_asset and audio_asset.get("kind") == "audio")
        voice_dur = int(audio_asset.get("duration_ms") or 0) if has_voice and audio_asset else 0
        if has_voice and voice_dur > dur:
            dur = voice_dur

        hero_id = shot.get("hero_asset_id")
        if hero_id:
            asset = db.one(conn, "SELECT id, kind, duration_ms FROM assets WHERE id = ?", (hero_id,))
            if asset and asset["kind"] in ("image", "video"):
                if (
                    not has_voice
                    and asset["kind"] == "video"
                    and asset.get("duration_ms")
                    and int(asset["duration_ms"]) > 0
                ):
                    dur = min(dur, int(asset["duration_ms"])) if dur > int(asset["duration_ms"]) else dur
                v_dur = dur
                if asset["kind"] == "video" and asset.get("duration_ms") and int(asset["duration_ms"]) > 0:
                    v_dur = min(dur, int(asset["duration_ms"]))
                video_clips.append(
                    {
                        "id": db.new_id()[:10],
                        "asset_id": hero_id,
                        "shot_id": shot["id"],
                        "label": f"S{shot['scene_no']}-#{shot['shot_no']} {shot.get('title') or ''}".strip(),
                        "start_ms": cursor,
                        "duration_ms": max(100, v_dur),
                        "trim_start_ms": 0,
                        "volume": 1.0,
                        "text": "",
                    }
                )
        if has_voice and audio_asset:
            speaker = (shot.get("speaker") or "").strip()
            a_dur = voice_dur if voice_dur > 0 else dur
            audio_clips.append(
                {
                    "id": db.new_id()[:10],
                    "asset_id": audio_asset["id"],
                    "shot_id": shot["id"],
                    "label": f"S{shot['scene_no']}-#{shot['shot_no']} {speaker or '配音'}".strip(),
                    "start_ms": cursor,
                    "duration_ms": max(100, a_dur),
                    "trim_start_ms": 0,
                    "volume": 1.0,
                    "text": "",
                }
            )
            dur = max(dur, a_dur)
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


def escape_ffmpeg_subtitles_path(path: Path) -> str:
    """Escape a filesystem path for FFmpeg's ``subtitles`` filter (including Windows drive colons)."""

    raw = str(path.resolve()).replace("\\", "/")
    return raw.replace(":", r"\:").replace("'", r"\'")


def build_subtitles_filter(
    srt_path: Path,
    *,
    font_name: str = "Microsoft YaHei",
    font_size: int = 24,
) -> str:
    escaped = escape_ffmpeg_subtitles_path(srt_path)
    style = (
        f"FontName={font_name},FontSize={int(font_size)},"
        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
        "BorderStyle=1,Outline=2,Shadow=1,MarginV=24"
    )
    return f"subtitles='{escaped}':force_style='{style}'"


def build_ken_burns_vf(width: int, height: int, fps: int, dur_sec: float) -> str:
    """Build a smooth slow push-in ``zoompan`` filter for static image clips."""

    total_frames = max(1, int(round(dur_sec * fps)))
    up_w = width * 2
    up_h = height * 2
    return (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=decrease,"
        f"pad={up_w}:{up_h}:(ow-iw)/2:(oh-ih)/2:black,"
        f"zoompan=z='min(zoom+0.0012,1.12)':"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={total_frames}:s={width}x{height}:fps={fps},"
        "format=yuv420p"
    )


def build_xfade_filter(
    durations: list[float],
    fps: int,
    *,
    transition: str = "fade",
    transition_ms: int = 300,
) -> tuple[str, float]:
    """Construct an FFmpeg ``xfade`` filter_complex chain across 2+ segments.

    Returns ``(filter_complex, final_total_seconds)``.
    """

    fade_s = max(0.05, min(2.0, transition_ms / 1000.0))
    parts: list[str] = []
    for idx in range(len(durations)):
        parts.append(f"[{idx}:v]fps={fps},settb=AVTB,format=yuv420p[v{idx}]")

    prev_tag = "v0"
    running_total = durations[0]
    for idx in range(1, len(durations)):
        prev_dur = durations[idx - 1]
        cur_dur = durations[idx]
        eff_fade = min(fade_s, prev_dur * 0.45, cur_dur * 0.45)
        eff_fade = max(0.05, eff_fade)
        offset = max(0.0, running_total - eff_fade)
        out_tag = "vout" if idx == len(durations) - 1 else f"xf{idx}"
        parts.append(
            f"[{prev_tag}][v{idx}]xfade=transition={transition}:"
            f"duration={eff_fade:.3f}:offset={offset:.3f}[{out_tag}]"
        )
        prev_tag = out_tag
        running_total = offset + cur_dur

    return ";".join(parts), running_total


def build_audio_mix_filter(
    fg_entries: list[tuple[Path, dict[str, Any]]],
    bg_entries: list[tuple[Path, dict[str, Any]]],
    total_sec: float,
    *,
    bgm_ducking: bool = False,
) -> tuple[str, list[tuple[Path, dict[str, Any]]]]:
    """Build FFmpeg audio trim/delay/mix filter graph with optional A2 BGM sidechain ducking.

    Input index 0 is reserved for the video file; audio inputs start at index 1.
    Returns ``(filter_fragment, ordered_audio_entries)`` where output pad is ``[aout]``.
    """

    ordered = [*fg_entries, *bg_entries]
    if not ordered:
        return "", []

    parts: list[str] = []
    fg_tags: list[str] = []
    bg_tags: list[str] = []

    for idx, (_path, clip) in enumerate(ordered, start=1):
        trim_s = max(0.0, int(clip.get("trim_start_ms") or 0) / 1000.0)
        dur_s = max(0.2, int(clip["duration_ms"]) / 1000.0)
        delay_ms = max(0, int(clip["start_ms"]))
        vol = float(clip.get("volume", 1.0))
        tag = f"a{idx}"
        parts.append(
            f"[{idx}:a]atrim=start={trim_s:.3f}:duration={dur_s:.3f},asetpts=PTS-STARTPTS,"
            f"volume={vol:.2f},adelay={delay_ms}:all=1[{tag}]"
        )
        if idx <= len(fg_entries):
            fg_tags.append(f"[{tag}]")
        else:
            bg_tags.append(f"[{tag}]")

    if bgm_ducking and fg_tags and bg_tags:
        if len(fg_tags) == 1:
            parts.append(f"{fg_tags[0]}asplit=2[fg_mix][fg_sc]")
        else:
            parts.append(
                f"{''.join(fg_tags)}amix=inputs={len(fg_tags)}:duration=longest:normalize=0,"
                "asplit=2[fg_mix][fg_sc]"
            )
        if len(bg_tags) == 1:
            bg_in = bg_tags[0]
        else:
            parts.append(
                f"{''.join(bg_tags)}amix=inputs={len(bg_tags)}:duration=longest:normalize=0[bg_raw]"
            )
            bg_in = "[bg_raw]"
        parts.append(
            f"{bg_in}[fg_sc]sidechaincompress=threshold=0.02:ratio=6:attack=80:release=400:makeup=1[bg_duck]"
        )
        parts.append(
            f"[fg_mix][bg_duck]amix=inputs=2:duration=longest:normalize=0,"
            f"apad=whole_dur={total_sec:.3f}[aout]"
        )
        return ";".join(parts), ordered

    all_tags = [*fg_tags, *bg_tags]
    if len(all_tags) == 1:
        parts.append(f"{all_tags[0]}apad=whole_dur={total_sec:.3f}[aout]")
    else:
        parts.append(
            f"{''.join(all_tags)}amix=inputs={len(all_tags)}:duration=longest:normalize=0,"
            f"apad=whole_dur={total_sec:.3f}[aout]"
        )
    return ";".join(parts), ordered


def render_timeline(
    conn: sqlite3.Connection,
    timeline: dict[str, Any],
    *,
    burn_subtitles: bool = False,
    transition: str = "none",
    transition_ms: int = 300,
    ken_burns: bool = False,
    keep_video_audio: bool = False,
    bgm_ducking: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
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
    transition = transition if transition in ("none", "fade") else "none"
    transition_ms = max(50, min(2000, int(transition_ms or 300)))

    video_clips: list[dict[str, Any]] = []
    for track in tracks:
        if track["kind"] == "video" and not track.get("muted"):
            video_clips.extend(track["clips"])
    video_clips.sort(key=lambda c: c["start_ms"])
    if not video_clips:
        raise ValueError("时间线画面轨没有可导出的素材片段")

    # Separate primary audio tracks (A1 / voiceover) from secondary tracks (A2+ BGM) for ducking.
    audio_tracks = [t for t in tracks if t["kind"] == "audio" and not t.get("muted")]
    fg_audio_clips: list[dict[str, Any]] = []
    bg_audio_clips: list[dict[str, Any]] = []
    for t_idx, track in enumerate(audio_tracks):
        is_secondary = t_idx > 0 or track.get("id", "").lower() not in ("a1",) and "bgm" in track.get("name", "").lower()
        for clip in track.get("clips") or []:
            if is_secondary and not clip.get("shot_id"):
                bg_audio_clips.append(clip)
            else:
                fg_audio_clips.append(clip)
    fg_audio_clips.sort(key=lambda c: c["start_ms"])
    bg_audio_clips.sort(key=lambda c: c["start_ms"])

    subtitle_segments = collect_subtitle_segments(tracks)

    workdir = Path(tempfile.mkdtemp(prefix="oneframe-render-", dir=config.DATA_DIR))
    try:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
            f"fps={fps},format=yuv420p"
        )
        segment_entries: list[tuple[Path, float]] = []
        v1_native_audio: list[tuple[Path, dict[str, Any]]] = []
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
                segment_entries.append((gap_out, gap_sec))
                total_sec += gap_sec
                cursor_ms = clip_start_ms

            dur_ms = max(200, int(clip["duration_ms"]))
            dur_sec = dur_ms / 1000.0
            trim_sec = max(0.0, int(clip.get("trim_start_ms") or 0) / 1000.0)
            seg_out = workdir / f"seg_{idx:04d}.mp4"

            if asset["kind"] == "image":
                if ken_burns:
                    kb_vf = build_ken_burns_vf(width, height, fps, dur_sec)
                    cmd = [
                        ffmpeg, "-y", "-i", str(src_path),
                        "-t", f"{dur_sec:.3f}",
                        "-vf", kb_vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                        "-pix_fmt", "yuv420p", "-an", str(seg_out),
                    ]
                else:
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
                if keep_video_audio and storage.probe_audio(src_path).get("has_audio"):
                    v1_native_audio.append(
                        (
                            src_path,
                            {
                                "start_ms": max(cursor_ms, clip_start_ms),
                                "duration_ms": dur_ms,
                                "trim_start_ms": int(clip.get("trim_start_ms") or 0),
                                "volume": float(clip.get("volume", 1.0)),
                            },
                        )
                    )
            storage._run_media(cmd, max(60.0, dur_sec * 4), f"渲染画面片段 {idx + 1}")
            segment_entries.append((seg_out, dur_sec))
            total_sec += dur_sec
            cursor_ms = max(cursor_ms, clip_start_ms) + dur_ms

        if not segment_entries:
            raise ValueError("画面轨没有有效的图像或视频片段")

        video_only = workdir / "video_only.mp4"
        if transition == "fade" and len(segment_entries) >= 2:
            xf_filter, xf_total = build_xfade_filter(
                [dur for _, dur in segment_entries],
                fps,
                transition="fade",
                transition_ms=transition_ms,
            )
            xf_cmd = [ffmpeg, "-y"]
            for seg_path, _ in segment_entries:
                xf_cmd.extend(["-i", str(seg_path)])
            xf_cmd.extend(
                [
                    "-filter_complex", xf_filter,
                    "-map", "[vout]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    "-pix_fmt", "yuv420p", "-an", str(video_only),
                ]
            )
            storage._run_media(xf_cmd, max(90.0, total_sec * 3), "合成转场画面轨")
            total_sec = xf_total
        else:
            concat_txt = workdir / "concat.txt"
            concat_txt.write_text(
                "\n".join(f"file '{p.name}'" for p, _ in segment_entries),
                encoding="utf-8",
            )
            storage._run_media(
                [
                    ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                    "-c", "copy", str(video_only),
                ],
                max(60.0, total_sec * 2),
                "拼接画面轨",
            )

        # Resolve foreground (V1 native + A1 voiceover) and background (A2+ BGM) audio streams.
        def _resolve_audio_list(clips: list[dict[str, Any]]) -> list[tuple[Path, dict[str, Any]]]:
            resolved: list[tuple[Path, dict[str, Any]]] = []
            for clip in clips:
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
                resolved.append((path, clip))
            return resolved

        fg_entries = [*v1_native_audio, *_resolve_audio_list(fg_audio_clips)]
        bg_entries = _resolve_audio_list(bg_audio_clips)

        sub_vf = ""
        if burn_subtitles and subtitle_segments:
            srt_file = workdir / "burn.srt"
            srt_file.write_text(sub_engine.format_srt(subtitle_segments), encoding="utf-8")
            sub_vf = build_subtitles_filter(srt_file)

        audio_filter, ordered_audio = build_audio_mix_filter(
            fg_entries,
            bg_entries,
            total_sec,
            bgm_ducking=bgm_ducking,
        )

        final_mp4 = workdir / "final.mp4"
        if ordered_audio and sub_vf:
            cmd = [ffmpeg, "-y", "-i", str(video_only)]
            for a_path, _ in ordered_audio:
                cmd.extend(["-i", str(a_path)])
            combined_filter = f"[0:v]{sub_vf}[vsub];{audio_filter}"
            cmd.extend(
                [
                    "-filter_complex", combined_filter,
                    "-map", "[vsub]", "-map", "[aout]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{total_sec:.3f}", "-movflags", "+faststart", str(final_mp4),
                ]
            )
            storage._run_media(cmd, max(120.0, total_sec * 4), "烧录硬字幕与混音导出")
        elif ordered_audio:
            cmd = [ffmpeg, "-y", "-i", str(video_only)]
            for a_path, _ in ordered_audio:
                cmd.extend(["-i", str(a_path)])
            cmd.extend(
                [
                    "-filter_complex", audio_filter,
                    "-map", "0:v:0", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{total_sec:.3f}", "-movflags", "+faststart", str(final_mp4),
                ]
            )
            storage._run_media(cmd, max(90.0, total_sec * 3), "混音与合成导出")
        elif sub_vf:
            cmd = [
                ffmpeg, "-y", "-i", str(video_only),
                "-vf", sub_vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                "-an", "-movflags", "+faststart", str(final_mp4),
            ]
            storage._run_media(cmd, max(90.0, total_sec * 3), "烧录硬字幕导出")
        else:
            shutil.move(str(video_only), final_mp4)

        if not final_mp4.exists() or final_mp4.stat().st_size == 0:
            raise ValueError("成片渲染未产生有效文件")
        if final_mp4.stat().st_size > config.MAX_ASSET_BYTES:
            raise ValueError("导出的成片超过单文件大小上限")

        record = storage.adopt_video_file(final_mp4)
        return record, subtitle_segments
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
