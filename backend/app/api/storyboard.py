"""Story scenes, Fountain import/export and storyboard shots (D3-M1 Director)."""

from __future__ import annotations

import asyncio
import sqlite3
from collections import defaultdict
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .. import db
from ..core import (
    entities as entity_core,
    lineage,
    prompt as prompt_engine,
    router as routing,
    storage,
    storyboard as sb,
    storyboard_ai,
    tts,
)
from ..errors import Conflict, NotFound
from ..providers import RefImage
from . import entities as entities_api
from .deps import get_conn
from .schemas import (
    CharacterIn,
    CharacterPatch,
    SceneAiPlanIn,
    SceneDubIn,
    SceneGridGenerateIn,
    SceneIn,
    ScenePatch,
    ShotAssetBindIn,
    ShotDubIn,
    ShotGenerateIn,
    ShotIn,
    ShotPatch,
    ShotReorderIn,
    ShotTtsIn,
    SplitGridToShotsIn,
    StoryAiBreakdownIn,
    StoryboardBatchGenerateIn,
    StoryboardBatchTtsIn,
    StoryImportIn,
)

router = APIRouter(prefix="/api/projects", tags=["storyboard"])


def _project_or_404(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM projects WHERE id = ?", (project_id,))
    if not row:
        raise NotFound("项目不存在")
    return row


def _scene_or_404(conn: sqlite3.Connection, project_id: str, scene_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM story_scenes WHERE id = ? AND project_id = ?",
        (scene_id, project_id),
    )
    if not row:
        raise NotFound("场次不存在")
    return row


def _shot_or_404(conn: sqlite3.Connection, project_id: str, shot_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM storyboard_shots WHERE id = ? AND project_id = ?",
        (shot_id, project_id),
    )
    if not row:
        raise NotFound("镜头不存在")
    return row


def _sync_character_to_entity(
    conn: sqlite3.Connection,
    project_id: str,
    name: str,
    *,
    prev_name: str | None = None,
    appearance: str | None = None,
    voice_preset: str | None = None,
    ref_asset_id: str | None = None,
    update_ref: bool = False,
    stamp: str | None = None,
) -> str | None:
    """Keep a legacy ``story_characters`` entry mirrored in ``project_entities``."""

    clean_name = (name or "").strip()
    if not clean_name:
        return None
    ts = stamp or db.now()
    existing = None
    if prev_name and prev_name.strip() and prev_name.strip() != clean_name:
        existing = db.one(
            conn,
            "SELECT * FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ?",
            (project_id, prev_name.strip()),
        )
    if not existing:
        existing = db.one(
            conn,
            "SELECT * FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ?",
            (project_id, clean_name),
        )
    if existing:
        updates: list[str] = []
        args: list[Any] = []
        if existing["name"] != clean_name:
            conflict = db.one(
                conn,
                "SELECT id FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ? AND id != ?",
                (project_id, clean_name, existing["id"]),
            )
            if not conflict:
                updates.append("name = ?")
                args.append(clean_name)
        if appearance is not None and appearance.strip():
            updates.append("appearance = ?")
            args.append(appearance.strip()[:4000])
        if voice_preset is not None and voice_preset.strip() and not (existing.get("voice_id") or "").strip():
            updates.append("voice_id = ?")
            args.append(voice_preset.strip()[:80])
        if update_ref:
            updates.append("primary_asset_id = ?")
            args.append(ref_asset_id)
        elif ref_asset_id and not existing.get("primary_asset_id"):
            updates.append("primary_asset_id = ?")
            args.append(ref_asset_id)
        if updates:
            updates.append("updated_at = ?")
            args.extend([ts, existing["id"]])
            conn.execute(
                f"UPDATE project_entities SET {', '.join(updates)} WHERE id = ?",
                args,
            )
        return existing["id"]

    eid = db.new_id()
    next_order = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM project_entities WHERE project_id = ? AND kind = 'character'",
            (project_id,),
        )
        or 1
    )
    conn.execute(
        """
        INSERT INTO project_entities
          (id, project_id, kind, name, summary, appearance, voice_id, voice_name, voice_speed,
           primary_asset_id, sheet_asset_id, meta, sort_order, created_at, updated_at)
        VALUES (?, ?, 'character', ?, '剧本出场角色', ?, ?, '', 1.0, ?, NULL, '{}', ?, ?, ?)
        """,
        (
            eid,
            project_id,
            clean_name[:80],
            (appearance or "").strip()[:4000],
            (voice_preset or "").strip()[:80],
            ref_asset_id,
            next_order,
            ts,
            ts,
        ),
    )
    return eid


def _character_or_404(conn: sqlite3.Connection, project_id: str, char_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM story_characters WHERE id = ? AND project_id = ?",
        (char_id, project_id),
    )
    if not row:
        raise NotFound("角色不存在")
    return row


def _serialize_character(row: dict[str, Any], asset_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ref_id = row.get("ref_asset_id")
    voice_ref_id = row.get("voice_ref_asset_id")
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "appearance": row.get("appearance") or "",
        "voice_preset": row.get("voice_preset") or "",
        "voice_ref_asset_id": voice_ref_id if voice_ref_id in asset_map else None,
        "voice_ref_asset": asset_map.get(voice_ref_id) if voice_ref_id else None,
        "ref_asset_id": ref_id if ref_id in asset_map else None,
        "ref_asset": asset_map.get(ref_id) if ref_id else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _serialize_storyboard(conn: sqlite3.Connection, project: dict[str, Any]) -> dict[str, Any]:
    project_id = project["id"]
    scenes = db.rows(
        conn,
        "SELECT * FROM story_scenes WHERE project_id = ? ORDER BY sort_order, scene_no, created_at",
        (project_id,),
    )
    shots = db.rows(
        conn,
        "SELECT * FROM storyboard_shots WHERE project_id = ? ORDER BY sort_order, shot_no, created_at",
        (project_id,),
    )
    entity_rows = db.rows(
        conn,
        "SELECT * FROM project_entities WHERE project_id = ? ORDER BY kind, sort_order, created_at",
        (project_id,),
    )
    serialized_entities = entities_api.serialize_entities(conn, entity_rows)
    entities_by_id = {e["id"]: e for e in serialized_entities}

    characters = db.rows(
        conn,
        "SELECT * FROM story_characters WHERE project_id = ? ORDER BY created_at",
        (project_id,),
    )
    shot_ids = [s["id"] for s in shots]
    links_by_shot: dict[str, list[dict[str, Any]]] = defaultdict(list)
    asset_ids: set[str] = set()
    for s in shots:
        for k in ("hero_asset_id", "audio_asset_id", "last_frame_asset_id"):
            if s.get(k):
                asset_ids.add(s[k])
        for rid in db.loads(s.get("ref_asset_ids"), []):
            if isinstance(rid, str) and rid:
                asset_ids.add(rid)
    for ch in characters:
        if ch.get("ref_asset_id"):
            asset_ids.add(ch["ref_asset_id"])
        if ch.get("voice_ref_asset_id"):
            asset_ids.add(ch["voice_ref_asset_id"])
    if shot_ids:
        marks = ",".join("?" for _ in shot_ids)
        for link in db.rows(
            conn,
            f"SELECT * FROM shot_assets WHERE shot_id IN ({marks}) ORDER BY created_at DESC",
            shot_ids,
        ):
            links_by_shot[link["shot_id"]].append(link)
            asset_ids.add(link["asset_id"])

    asset_map: dict[str, dict[str, Any]] = {}
    if asset_ids:
        amarks = ",".join("?" for _ in asset_ids)
        for row in db.rows(conn, f"SELECT * FROM assets WHERE id IN ({amarks})", list(asset_ids)):
            asset_map[row["id"]] = lineage.asset_brief(row)

    shots_by_scene: dict[str, list[dict[str, Any]]] = defaultdict(list)
    total_duration_ms = 0
    for s in shots:
        sid = s["id"]
        ref_ids = [r for r in db.loads(s.get("ref_asset_ids"), []) if isinstance(r, str)]
        ent_ids = [e for e in db.loads(s.get("entity_ids"), []) if isinstance(e, str) and e in entities_by_id]
        hero_id = s.get("hero_asset_id")
        hero = asset_map.get(hero_id) if hero_id else None
        audio_id = s.get("audio_asset_id")
        audio_asset = asset_map.get(audio_id) if audio_id else None
        last_frame_id = s.get("last_frame_asset_id")
        last_frame_asset = asset_map.get(last_frame_id) if last_frame_id else None
        candidates = []
        for link in links_by_shot.get(sid, []):
            brief = asset_map.get(link["asset_id"])
            if brief:
                candidates.append({**brief, "role": link["role"]})
        ref_assets = [asset_map[rid] for rid in ref_ids if rid in asset_map]
        dur = int(s.get("duration_ms") or 4000)
        total_duration_ms += dur
        shots_by_scene[s["scene_id"]].append(
            {
                "id": sid,
                "project_id": s["project_id"],
                "scene_id": s["scene_id"],
                "shot_no": int(s.get("shot_no") or 1),
                "title": s.get("title") or "",
                "shot_size": s.get("shot_size") or "中景",
                "camera_angle": s.get("camera_angle") or "平视",
                "camera_move": s.get("camera_move") or "固定",
                "duration_ms": dur,
                "prompt": s.get("prompt") or "",
                "video_prompt": s.get("video_prompt") or "",
                "speaker": s.get("speaker") or "",
                "dialogue": s.get("dialogue") or "",
                "notes": s.get("notes") or "",
                "ref_asset_ids": ref_ids,
                "ref_assets": ref_assets,
                "entity_ids": ent_ids,
                "entities": [entities_by_id[eid] for eid in ent_ids],
                "hero_asset_id": hero["id"] if hero else None,
                "hero_asset": hero,
                "audio_asset_id": audio_asset["id"] if audio_asset else None,
                "audio_asset": audio_asset,
                "last_frame_asset_id": last_frame_asset["id"] if last_frame_asset else None,
                "last_frame_asset": last_frame_asset,
                "candidates": candidates,
                "sort_order": int(s.get("sort_order") or 0),
                "created_at": s["created_at"],
                "updated_at": s["updated_at"],
            }
        )

    out_scenes = []
    for scene in scenes:
        scene_shots = shots_by_scene.get(scene["id"], [])
        out_scenes.append(
            {
                "id": scene["id"],
                "project_id": scene["project_id"],
                "chapter": scene.get("chapter") or "",
                "scene_no": int(scene.get("scene_no") or 1),
                "heading": scene["heading"],
                "location": scene.get("location") or "",
                "time_of_day": scene.get("time_of_day") or "",
                "summary": scene.get("summary") or "",
                "body": scene.get("body") or "",
                "sort_order": int(scene.get("sort_order") or 0),
                "shots": scene_shots,
                "shot_count": len(scene_shots),
                "duration_ms": sum(item["duration_ms"] for item in scene_shots),
                "created_at": scene["created_at"],
                "updated_at": scene["updated_at"],
            }
        )

    out_chars = [_serialize_character(ch, asset_map) for ch in characters]

    return {
        "project_id": project_id,
        "project_name": project["name"],
        "characters": out_chars,
        "character_count": len(out_chars),
        "scenes": out_scenes,
        "entities": serialized_entities,
        "scene_count": len(out_scenes),
        "shot_count": len(shots),
        "total_duration_ms": total_duration_ms,
        "grammar": {
            "shot_sizes": sb.SHOT_SIZES,
            "camera_angles": sb.CAMERA_ANGLES,
            "camera_moves": sb.CAMERA_MOVES,
        },
    }


@router.get("/{project_id}/storyboard")
def get_storyboard(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    project = _project_or_404(conn, project_id)
    return _serialize_storyboard(conn, project)


@router.post("/{project_id}/storyboard/import")
def import_storyboard(
    project_id: str,
    data: StoryImportIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    project = _project_or_404(conn, project_id)
    parsed = (
        sb.parse_fountain(data.text)
        if data.mode == "fountain"
        else sb.parse_story_text(data.text)
    )
    if not parsed:
        raise Conflict("未能从文本中解析出有效场次，请检查内容是否为空")

    if data.replace_existing:
        conn.execute("DELETE FROM story_scenes WHERE project_id = ?", (project_id,))

    base_order = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(sort_order), 0) FROM story_scenes WHERE project_id = ?",
            (project_id,),
        )
        or 0
    )
    base_no = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(scene_no), 0) FROM story_scenes WHERE project_id = ?",
            (project_id,),
        )
        or 0
    )
    stamp = db.now()
    created_scenes = 0
    created_shots = 0

    for offset, item in enumerate(parsed, start=1):
        scene_id = db.new_id()
        conn.execute(
            """
            INSERT INTO story_scenes
              (id, project_id, chapter, scene_no, heading, location, time_of_day,
               summary, body, sort_order, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                scene_id,
                project_id,
                item.get("chapter", ""),
                base_no + offset,
                item["heading"],
                item.get("location", ""),
                item.get("time_of_day", ""),
                item.get("summary", ""),
                item.get("body", ""),
                base_order + offset,
                stamp,
                stamp,
            ),
        )
        created_scenes += 1
        if data.auto_shots:
            for s_idx, shot in enumerate(sb.auto_shots_from_scene(item), start=1):
                shot_id = db.new_id()
                conn.execute(
                    """
                    INSERT INTO storyboard_shots
                      (id, project_id, scene_id, shot_no, title, shot_size, camera_angle,
                       camera_move, duration_ms, prompt, dialogue, notes, ref_asset_ids,
                       hero_asset_id, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '[]', NULL, ?, ?, ?)
                    """,
                    (
                        shot_id,
                        project_id,
                        scene_id,
                        s_idx,
                        shot["title"],
                        shot["shot_size"],
                        shot["camera_angle"],
                        shot["camera_move"],
                        shot["duration_ms"],
                        shot["prompt"],
                        shot["dialogue"],
                        s_idx,
                        stamp,
                        stamp,
                    ),
                )
                created_shots += 1

    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, project)
    return {
        "imported_scenes": created_scenes,
        "imported_shots": created_shots,
        "storyboard": board,
    }


@router.post("/{project_id}/storyboard/ai-breakdown")
async def ai_breakdown_storyboard(
    project_id: str,
    data: StoryAiBreakdownIn,
):
    with db.connect() as conn:
        _project_or_404(conn, project_id)
        try:
            breakdown = await sb.ai_breakdown_story(
                conn,
                text=data.text,
                style=data.style,
                target_shot_duration_s=data.target_shot_duration_s,
                max_scenes=data.max_scenes,
            )
        except Conflict:
            raise
        except httpx.TimeoutException as exc:
            raise Conflict("AI 编剧请求超时，请稍后重试或缩短输入文本") from exc
        except httpx.HTTPStatusError as exc:
            snippet = (exc.response.text or "")[:180].strip()
            raise Conflict(f"LLM 接口返回 HTTP {exc.response.status_code}：{snippet or '上游错误'}") from exc
        except httpx.HTTPError as exc:
            raise Conflict(f"无法连接 LLM 服务：{type(exc).__name__}") from exc
        except ValueError as exc:
            raise Conflict(str(exc)) from exc

    with db.connect() as conn:
        project = _project_or_404(conn, project_id)
        stamp = db.now()

        if data.replace_existing:
            conn.execute("DELETE FROM story_scenes WHERE project_id = ?", (project_id,))

        existing_chars = {
            row["name"].strip(): row
            for row in db.rows(
                conn, "SELECT * FROM story_characters WHERE project_id = ?", (project_id,)
            )
        }
        created_chars = 0
        char_entity_ids: dict[str, str] = {}
        for ch in breakdown.get("characters", []):
            name = ch["name"].strip()
            appearance = ch.get("appearance", "").strip()
            if name in existing_chars:
                if appearance:
                    conn.execute(
                        "UPDATE story_characters SET appearance = ?, updated_at = ? WHERE id = ?",
                        (appearance, stamp, existing_chars[name]["id"]),
                    )
            else:
                char_id = db.new_id()
                conn.execute(
                    """
                    INSERT INTO story_characters
                      (id, project_id, name, appearance, voice_preset, voice_ref_asset_id, ref_asset_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, '', NULL, NULL, ?, ?)
                    """,
                    (char_id, project_id, name, appearance, stamp, stamp),
                )
                created_chars += 1
            eid = _sync_character_to_entity(
                conn,
                project_id,
                name,
                appearance=appearance or None,
                stamp=stamp,
            )
            if eid:
                char_entity_ids[name] = eid

        # Also index any pre-existing character entities so shots auto-bind them.
        for row in db.rows(
            conn,
            "SELECT id, name FROM project_entities WHERE project_id = ? AND kind = 'character'",
            (project_id,),
        ):
            char_entity_ids.setdefault(row["name"].strip(), row["id"])

        base_order = int(
            db.scalar(
                conn,
                "SELECT COALESCE(MAX(sort_order), 0) FROM story_scenes WHERE project_id = ?",
                (project_id,),
            )
            or 0
        )
        base_no = int(
            db.scalar(
                conn,
                "SELECT COALESCE(MAX(scene_no), 0) FROM story_scenes WHERE project_id = ?",
                (project_id,),
            )
            or 0
        )
        created_scenes = 0
        created_shots = 0
        for offset, item in enumerate(breakdown["scenes"], start=1):
            scene_id = db.new_id()
            conn.execute(
                """
                INSERT INTO story_scenes
                  (id, project_id, chapter, scene_no, heading, location, time_of_day,
                   summary, body, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scene_id,
                    project_id,
                    item.get("chapter", ""),
                    base_no + offset,
                    item["heading"],
                    item.get("location", ""),
                    item.get("time_of_day", ""),
                    item.get("summary", ""),
                    item.get("body", ""),
                    base_order + offset,
                    stamp,
                    stamp,
                ),
            )
            created_scenes += 1
            for s_idx, shot in enumerate(item.get("shots", []), start=1):
                shot_id = db.new_id()
                haystack = f"{shot['speaker']} {shot['prompt']} {shot['video_prompt']} {shot['dialogue']}"
                matched_eids: list[str] = []
                for cname, ceid in char_entity_ids.items():
                    if cname and cname in haystack and ceid not in matched_eids:
                        matched_eids.append(ceid)
                conn.execute(
                    """
                    INSERT INTO storyboard_shots
                      (id, project_id, scene_id, shot_no, title, shot_size, camera_angle,
                       camera_move, duration_ms, prompt, video_prompt, speaker, dialogue,
                       audio_asset_id, notes, ref_asset_ids, entity_ids, hero_asset_id, sort_order,
                       created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, '', '[]', ?, NULL, ?, ?, ?)
                    """,
                    (
                        shot_id,
                        project_id,
                        scene_id,
                        s_idx,
                        shot["title"],
                        shot["shot_size"],
                        shot["camera_angle"],
                        shot["camera_move"],
                        shot["duration_ms"],
                        shot["prompt"],
                        shot["video_prompt"],
                        shot["speaker"],
                        shot["dialogue"],
                        db.dumps(matched_eids),
                        s_idx,
                        stamp,
                        stamp,
                    ),
                )
                created_shots += 1

        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
        board = _serialize_storyboard(conn, project)

    return {
        "imported_characters": created_chars,
        "imported_scenes": created_scenes,
        "imported_shots": created_shots,
        "model": breakdown.get("model", ""),
        "storyboard": board,
    }


@router.get("/{project_id}/characters")
def list_characters(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    project = _project_or_404(conn, project_id)
    board = _serialize_storyboard(conn, project)
    return {"items": board["characters"], "total": board["character_count"]}


@router.post("/{project_id}/characters")
def create_character(
    project_id: str,
    data: CharacterIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    ref_id = (data.ref_asset_id or "").strip() or None
    voice_ref_id = (data.voice_ref_asset_id or "").strip() or None
    if ref_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (ref_id,)):
        raise Conflict("角色参考图资产不存在")
    if voice_ref_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (voice_ref_id,)):
        raise Conflict("角色参考音频资产不存在")
    char_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO story_characters
          (id, project_id, name, appearance, voice_preset, voice_ref_asset_id, ref_asset_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            char_id,
            project_id,
            data.name.strip(),
            data.appearance.strip(),
            data.voice_preset.strip(),
            voice_ref_id,
            ref_id,
            stamp,
            stamp,
        ),
    )
    _sync_character_to_entity(
        conn,
        project_id,
        data.name.strip(),
        appearance=data.appearance.strip(),
        voice_preset=data.voice_preset.strip(),
        ref_asset_id=ref_id,
        stamp=stamp,
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    return next(item for item in board["characters"] if item["id"] == char_id)


@router.patch("/{project_id}/characters/{char_id}")
def patch_character(
    project_id: str,
    char_id: str,
    data: CharacterPatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    existing_char = _character_or_404(conn, project_id, char_id)
    fields = data.model_fields_set
    updates: list[str] = []
    args: list[Any] = []
    for field in ("name", "appearance", "voice_preset"):
        if field in fields and getattr(data, field) is not None:
            updates.append(f"{field} = ?")
            args.append(getattr(data, field).strip())
    if "ref_asset_id" in fields:
        ref_id = (data.ref_asset_id or "").strip() or None
        if ref_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (ref_id,)):
            raise Conflict("角色参考图资产不存在")
        updates.append("ref_asset_id = ?")
        args.append(ref_id)
    if "voice_ref_asset_id" in fields:
        voice_ref_id = (data.voice_ref_asset_id or "").strip() or None
        if voice_ref_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (voice_ref_id,)):
            raise Conflict("角色参考音频资产不存在")
        updates.append("voice_ref_asset_id = ?")
        args.append(voice_ref_id)
    if updates:
        stamp = db.now()
        updates.append("updated_at = ?")
        args.extend([stamp, char_id, project_id])
        conn.execute(
            f"UPDATE story_characters SET {', '.join(updates)} WHERE id = ? AND project_id = ?",
            args,
        )
        _sync_character_to_entity(
            conn,
            project_id,
            (data.name.strip() if "name" in fields and data.name is not None else existing_char["name"]),
            prev_name=existing_char["name"],
            appearance=(data.appearance.strip() if "appearance" in fields and data.appearance is not None else None),
            voice_preset=(data.voice_preset.strip() if "voice_preset" in fields and data.voice_preset is not None else None),
            ref_asset_id=((data.ref_asset_id or "").strip() or None) if "ref_asset_id" in fields else None,
            update_ref=("ref_asset_id" in fields),
            stamp=stamp,
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    return next(item for item in board["characters"] if item["id"] == char_id)


@router.delete("/{project_id}/characters/{char_id}")
def delete_character(
    project_id: str,
    char_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _character_or_404(conn, project_id, char_id)
    conn.execute("DELETE FROM story_characters WHERE id = ? AND project_id = ?", (char_id, project_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {"ok": True}


@router.get("/{project_id}/storyboard/export.fountain")
def export_fountain_file(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    project = _project_or_404(conn, project_id)
    board = _serialize_storyboard(conn, project)
    shots_by_scene = {scene["id"]: scene["shots"] for scene in board["scenes"]}
    text = sb.export_fountain(project["name"], board["scenes"], shots_by_scene)
    ascii_name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "-" for ch in project["name"]).strip("-")[:40] or "script"
    utf8_name = quote(f"{project['name']}.fountain")
    return Response(
        content=text.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}.fountain\"; filename*=UTF-8''{utf8_name}",
            "Cache-Control": "no-store",
        },
    )


@router.post("/{project_id}/scenes")
def create_scene(
    project_id: str,
    data: SceneIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    next_order = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM story_scenes WHERE project_id = ?",
            (project_id,),
        )
        or 1
    )
    next_no = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(scene_no), 0) + 1 FROM story_scenes WHERE project_id = ?",
            (project_id,),
        )
        or 1
    )
    scene_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO story_scenes
          (id, project_id, chapter, scene_no, heading, location, time_of_day,
           summary, body, sort_order, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            scene_id,
            project_id,
            data.chapter.strip(),
            next_no,
            data.heading.strip(),
            data.location.strip(),
            data.time_of_day.strip(),
            data.summary.strip(),
            data.body.strip(),
            next_order,
            stamp,
            stamp,
        ),
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    return next(item for item in board["scenes"] if item["id"] == scene_id)


@router.patch("/{project_id}/scenes/{scene_id}")
def patch_scene(
    project_id: str,
    scene_id: str,
    data: ScenePatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _scene_or_404(conn, project_id, scene_id)
    updates: list[str] = []
    args: list[Any] = []
    for field in ("chapter", "heading", "location", "time_of_day", "summary", "body"):
        val = getattr(data, field)
        if val is not None:
            updates.append(f"{field} = ?")
            args.append(val.strip())
    if data.sort_order is not None:
        updates.append("sort_order = ?")
        args.append(int(data.sort_order))
    if updates:
        stamp = db.now()
        updates.append("updated_at = ?")
        args.extend([stamp, scene_id, project_id])
        conn.execute(
            f"UPDATE story_scenes SET {', '.join(updates)} WHERE id = ? AND project_id = ?",
            args,
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    return next(item for item in board["scenes"] if item["id"] == scene_id)


@router.delete("/{project_id}/scenes/{scene_id}")
def delete_scene(
    project_id: str,
    scene_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _scene_or_404(conn, project_id, scene_id)
    conn.execute("DELETE FROM story_scenes WHERE id = ? AND project_id = ?", (scene_id, project_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {"ok": True}


@router.post("/{project_id}/scenes/{scene_id}/shots")
def create_shot(
    project_id: str,
    scene_id: str,
    data: ShotIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _scene_or_404(conn, project_id, scene_id)
    next_order = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM storyboard_shots WHERE scene_id = ?",
            (scene_id,),
        )
        or 1
    )
    next_no = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(shot_no), 0) + 1 FROM storyboard_shots WHERE scene_id = ?",
            (scene_id,),
        )
        or 1
    )
    hero_id = (data.hero_asset_id or "").strip() or None
    if hero_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (hero_id,)):
        raise Conflict("主画面资产不存在")
    audio_id = (data.audio_asset_id or "").strip() or None
    if audio_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (audio_id,)):
        raise Conflict("配音资产不存在")
    last_frame_id = (data.last_frame_asset_id or "").strip() or None
    if last_frame_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (last_frame_id,)):
        raise Conflict("尾帧资产不存在")

    shot_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO storyboard_shots
          (id, project_id, scene_id, shot_no, title, shot_size, camera_angle, camera_move,
           duration_ms, prompt, video_prompt, speaker, dialogue, notes, ref_asset_ids, entity_ids,
           hero_asset_id, audio_asset_id, last_frame_asset_id, sort_order, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            shot_id,
            project_id,
            scene_id,
            next_no,
            data.title.strip() or f"镜头 {next_no}",
            data.shot_size.strip() or "中景",
            data.camera_angle.strip() or "平视",
            data.camera_move.strip() or "固定",
            data.duration_ms,
            data.prompt.strip(),
            data.video_prompt.strip(),
            data.speaker.strip(),
            data.dialogue.strip(),
            data.notes.strip(),
            db.dumps(data.ref_asset_ids),
            db.dumps(data.entity_ids),
            hero_id,
            audio_id,
            last_frame_id,
            next_order,
            stamp,
            stamp,
        ),
    )
    if hero_id:
        conn.execute(
            "INSERT OR IGNORE INTO shot_assets(shot_id, asset_id, role, created_at) VALUES (?, ?, 'candidate', ?)",
            (shot_id, hero_id, stamp),
        )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    scene = next(s for s in board["scenes"] if s["id"] == scene_id)
    return next(item for item in scene["shots"] if item["id"] == shot_id)


@router.patch("/{project_id}/shots/{shot_id}")
def patch_shot(
    project_id: str,
    shot_id: str,
    data: ShotPatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _shot_or_404(conn, project_id, shot_id)
    fields = data.model_fields_set
    updates: list[str] = []
    args: list[Any] = []
    for field in (
        "title",
        "shot_size",
        "camera_angle",
        "camera_move",
        "prompt",
        "video_prompt",
        "speaker",
        "dialogue",
        "notes",
    ):
        if field in fields and getattr(data, field) is not None:
            updates.append(f"{field} = ?")
            args.append(getattr(data, field).strip())
    if "duration_ms" in fields and data.duration_ms is not None:
        updates.append("duration_ms = ?")
        args.append(int(data.duration_ms))
    if "sort_order" in fields and data.sort_order is not None:
        updates.append("sort_order = ?")
        args.append(int(data.sort_order))
    if "ref_asset_ids" in fields and data.ref_asset_ids is not None:
        updates.append("ref_asset_ids = ?")
        args.append(db.dumps(data.ref_asset_ids))
    if "entity_ids" in fields and data.entity_ids is not None:
        updates.append("entity_ids = ?")
        args.append(db.dumps(data.entity_ids))
    if "audio_asset_id" in fields:
        aid = (data.audio_asset_id or "").strip() or None
        if aid and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (aid,)):
            raise Conflict("配音资产不存在")
        updates.append("audio_asset_id = ?")
        args.append(aid)
    if "last_frame_asset_id" in fields:
        lf_id = (data.last_frame_asset_id or "").strip() or None
        if lf_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (lf_id,)):
            raise Conflict("尾帧资产不存在")
        updates.append("last_frame_asset_id = ?")
        args.append(lf_id)
    if "hero_asset_id" in fields:
        hero_id = (data.hero_asset_id or "").strip() or None
        if hero_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (hero_id,)):
            raise Conflict("主画面资产不存在")
        updates.append("hero_asset_id = ?")
        args.append(hero_id)
        if hero_id:
            conn.execute(
                "INSERT OR IGNORE INTO shot_assets(shot_id, asset_id, role, created_at) VALUES (?, ?, 'candidate', ?)",
                (shot_id, hero_id, db.now()),
            )
    if updates:
        stamp = db.now()
        updates.append("updated_at = ?")
        args.extend([stamp, shot_id, project_id])
        conn.execute(
            f"UPDATE storyboard_shots SET {', '.join(updates)} WHERE id = ? AND project_id = ?",
            args,
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    scene = next(s for s in board["scenes"] if s["id"] == row["scene_id"])
    return next(item for item in scene["shots"] if item["id"] == shot_id)


@router.delete("/{project_id}/shots/{shot_id}")
def delete_shot(
    project_id: str,
    shot_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _shot_or_404(conn, project_id, shot_id)
    conn.execute("DELETE FROM storyboard_shots WHERE id = ? AND project_id = ?", (shot_id, project_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {"ok": True}


@router.post("/{project_id}/shots/reorder")
def reorder_shots(
    project_id: str,
    data: ShotReorderIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _scene_or_404(conn, project_id, data.scene_id)
    stamp = db.now()
    for index, sid in enumerate(data.shot_ids, start=1):
        conn.execute(
            """
            UPDATE storyboard_shots
            SET sort_order = ?, shot_no = ?, updated_at = ?
            WHERE id = ? AND scene_id = ? AND project_id = ?
            """,
            (index, index, stamp, sid, data.scene_id, project_id),
        )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    return next(s for s in board["scenes"] if s["id"] == data.scene_id)


@router.post("/{project_id}/shots/{shot_id}/assets")
def bind_shot_asset(
    project_id: str,
    shot_id: str,
    data: ShotAssetBindIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _shot_or_404(conn, project_id, shot_id)
    asset = db.one(conn, "SELECT * FROM assets WHERE id = ?", (data.asset_id,))
    if not asset:
        raise NotFound("作品不存在")
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO shot_assets(shot_id, asset_id, role, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(shot_id, asset_id) DO UPDATE SET role = excluded.role
        """,
        (shot_id, data.asset_id, data.role, stamp),
    )
    if data.role == "audio":
        conn.execute(
            "UPDATE storyboard_shots SET audio_asset_id = ?, updated_at = ? WHERE id = ?",
            (data.asset_id, stamp, shot_id),
        )
    elif data.role == "last_frame":
        conn.execute(
            "UPDATE storyboard_shots SET last_frame_asset_id = ?, updated_at = ? WHERE id = ?",
            (data.asset_id, stamp, shot_id),
        )
    elif data.set_hero or not row.get("hero_asset_id"):
        conn.execute(
            "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
            (data.asset_id, stamp, shot_id),
        )
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    scene = next(s for s in board["scenes"] if s["id"] == row["scene_id"])
    return next(item for item in scene["shots"] if item["id"] == shot_id)


@router.delete("/{project_id}/shots/{shot_id}/assets/{asset_id}")
def unbind_shot_asset(
    project_id: str,
    shot_id: str,
    asset_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _shot_or_404(conn, project_id, shot_id)
    conn.execute(
        "DELETE FROM shot_assets WHERE shot_id = ? AND asset_id = ?",
        (shot_id, asset_id),
    )
    if row.get("hero_asset_id") == asset_id:
        fallback = db.one(
            conn,
            "SELECT asset_id FROM shot_assets WHERE shot_id = ? ORDER BY created_at DESC LIMIT 1",
            (shot_id,),
        )
        conn.execute(
            "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
            (fallback["asset_id"] if fallback else None, db.now(), shot_id),
        )
    board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
    scene = next(s for s in board["scenes"] if s["id"] == row["scene_id"])
    return next(item for item in scene["shots"] if item["id"] == shot_id)


def _find_shot_first_frame_id(conn: sqlite3.Connection, shot: dict[str, Any]) -> str | None:
    """Resolve the best image asset to use as a shot's video first frame."""

    hero_id = shot.get("hero_asset_id")
    if hero_id:
        hero = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (hero_id,))
        if hero and hero.get("kind") == "image":
            return hero["id"]
    cand = db.one(
        conn,
        """
        SELECT a.id
        FROM shot_assets sa
        JOIN assets a ON a.id = sa.asset_id
        WHERE sa.shot_id = ? AND a.kind = 'image'
        ORDER BY CASE WHEN sa.role = 'keyframe' THEN 0 ELSE 1 END, sa.created_at DESC
        LIMIT 1
        """,
        (shot["id"],),
    )
    return cand["id"] if cand else None


def _pick_video_duration(model: dict[str, Any], shot: dict[str, Any], requested: int | None) -> str:
    target_sec = float(
        requested
        if requested is not None
        else max(2, min(12, round(int(shot.get("duration_ms") or 4000) / 1000)))
    )
    allowed = (model.get("params") or {}).get("duration") or []
    if allowed:
        numeric_choices: list[tuple[float, str]] = []
        for item in allowed:
            try:
                numeric_choices.append((float(str(item)), str(item)))
            except ValueError:
                pass
        if numeric_choices:
            best = min(numeric_choices, key=lambda pair: abs(pair[0] - target_sec))
            return best[1]
        return str(allowed[0])
    return str(int(round(target_sec)))


def _enqueue_shot_job(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    scene: dict[str, Any],
    shot: dict[str, Any],
    model: dict[str, Any],
    prompt_override: str = "",
    negative: str = "",
    aspect_ratio: str = "16:9",
    resolution: str = "",
    duration: int | None = None,
    use_hero_as_first_frame: bool = True,
    use_last_frame: bool = False,
    style: str = "none",
    source: str = "director",
    entity_ref_mode: str = "primary",
    inject_entity_appearance: bool = True,
) -> dict[str, Any]:
    modality = model["modality"]
    if prompt_override.strip():
        prompt_text = prompt_override.strip()
    elif modality == "video":
        prompt_text = sb.compose_shot_video_prompt(scene, shot)
    else:
        prompt_text = sb.compose_shot_prompt(scene, shot)
    if not prompt_text:
        raise Conflict("请先填写镜头画面描述或提示词")

    style_info = prompt_engine.STYLE_BY_ID.get(style)
    if style_info and style_info.get("zh") and style_info["zh"] not in prompt_text:
        prompt_text = f"{prompt_text}\n风格：{style_info['zh']}"

    max_refs = int(model.get("caps", {}).get("max_refs", 0) or 0)
    refs_payload: list[dict[str, Any]] = []
    first_frame_id = (
        _find_shot_first_frame_id(conn, shot)
        if (modality == "video" and use_hero_as_first_frame)
        else None
    )
    use_first_frame = bool(first_frame_id)
    bound_entities: list[dict[str, Any]] = []
    seen_entity_ids: set[str] = set()
    for eid in db.loads(shot.get("entity_ids"), []):
        ent = db.one(
            conn,
            "SELECT id, kind, name, appearance, primary_asset_id, sheet_asset_id FROM project_entities WHERE id = ? AND project_id = ?",
            (eid, project_id),
        )
        if ent and ent["id"] not in seen_entity_ids:
            bound_entities.append(ent)
            seen_entity_ids.add(ent["id"])
    # Also match speaker name in project_entities if not already bound.
    speaker_name = (shot.get("speaker") or "").strip()
    if speaker_name and modality == "image":
        sp_ent = db.one(
            conn,
            "SELECT id, kind, name, appearance, primary_asset_id, sheet_asset_id FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ? LIMIT 1",
            (project_id, speaker_name),
        )
        if sp_ent and sp_ent["id"] not in seen_entity_ids:
            bound_entities.append(sp_ent)
            seen_entity_ids.add(sp_ent["id"])

    if inject_entity_appearance and bound_entities and not (modality == "video" and use_first_frame):
        anchor_lines: list[str] = []
        for ent in bound_entities:
            if ent.get("kind") not in ("character", "prop"):
                continue
            desc = str(ent.get("appearance") or "").strip()
            if not desc:
                continue
            # Skip if already embedded verbatim or mostly inside prompt_text.
            if desc[:24] in prompt_text:
                continue
            anchor_lines.append(f"{ent['name']}（{desc[:240]}）")
        if anchor_lines:
            prompt_text = f"{prompt_text}\n固定外观锚点：" + "；".join(anchor_lines)

    if max_refs > 0:
        if first_frame_id:
            refs_payload.append(
                {
                    "asset_id": first_frame_id,
                    "role": "first_frame",
                    "name": "镜头首帧",
                    "variant": "base",
                }
            )
        # Auto-inject primary or multi-view sheet image from bound RPS entities
        for ent in bound_entities:
            if len(refs_payload) >= max_refs:
                break
            ent_aid = (
                (ent.get("sheet_asset_id") or ent.get("primary_asset_id"))
                if entity_ref_mode == "sheet"
                else (ent.get("primary_asset_id") or ent.get("sheet_asset_id"))
            )
            if not ent_aid or any(item.get("asset_id") == ent_aid for item in refs_payload):
                continue
            ref_asset = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (ent_aid,))
            if ref_asset and ref_asset["kind"] == "image":
                refs_payload.append(
                    {
                        "asset_id": ref_asset["id"],
                        "role": ent["kind"] if ent["kind"] in ("character", "scene", "prop") else "reference",
                        "name": ent["name"],
                        "variant": "sheet" if (entity_ref_mode == "sheet" and ent_aid == ent.get("sheet_asset_id")) else "base",
                    }
                )
        for rid in db.loads(shot.get("ref_asset_ids"), []):
            if len(refs_payload) >= max_refs:
                break
            if any(item.get("asset_id") == rid for item in refs_payload):
                continue
            ref_asset = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (rid,))
            if ref_asset and ref_asset["kind"] == "image":
                refs_payload.append(
                    {"asset_id": ref_asset["id"], "role": "reference", "name": "分镜参考", "variant": "base"}
                )
        # Fallback to legacy story_characters ref_asset_id if speaker has one and wasn't added yet.
        if modality == "image" and len(refs_payload) < max_refs and speaker_name:
            char_row = db.one(
                conn,
                "SELECT name, ref_asset_id FROM story_characters WHERE project_id = ? AND name = ? AND ref_asset_id IS NOT NULL LIMIT 1",
                (project_id, speaker_name),
            )
            if char_row and char_row.get("ref_asset_id"):
                cid = char_row["ref_asset_id"]
                if not any(
                    item.get("asset_id") == cid or (item.get("role") == "character" and item.get("name") == char_row["name"])
                    for item in refs_payload
                ):
                    c_asset = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (cid,))
                    if c_asset and c_asset["kind"] == "image":
                        refs_payload.append(
                            {
                                "asset_id": cid,
                                "role": "character",
                                "name": char_row["name"],
                                "variant": "base",
                            }
                        )
        if modality == "video" and use_last_frame and shot.get("last_frame_asset_id"):
            lf = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (shot["last_frame_asset_id"],))
            if lf and lf["kind"] == "image":
                # Keep last_frame explicit so router.check enforces caps.features['last_frame']!
                if len(refs_payload) >= max_refs:
                    refs_payload = refs_payload[: max(0, max_refs - 1)]
                refs_payload.append(
                    {"asset_id": lf["id"], "role": "last_frame", "name": "镜头尾帧", "variant": "base"}
                )

    if refs_payload:
        resolved = prompt_engine.resolve_at_refs(
            prompt_text,
            refs_payload,
            first_frame_mode=use_first_frame,
        )
        prompt_text = resolved["prompt"]
        refs_payload = resolved["refs"]

    allowed_params = model.get("params") or {}
    params: dict[str, Any] = {}
    if modality == "image":
        params["aspect_ratio"] = aspect_ratio or "16:9"
        params["resolution"] = resolution if resolution in ("1K", "2K", "4K") else "1K"
    else:
        allowed_aspects = allowed_params.get("aspect_ratio") or []
        if allowed_aspects:
            params["aspect_ratio"] = aspect_ratio if aspect_ratio in allowed_aspects else str(allowed_aspects[0])
        elif aspect_ratio:
            params["aspect_ratio"] = aspect_ratio
        params["duration"] = _pick_video_duration(model, shot, duration)
        allowed_res = allowed_params.get("resolution") or []
        if allowed_res:
            params["resolution"] = resolution if resolution in allowed_res else str(allowed_res[0])
        elif resolution and resolution not in ("1K", "2K", "4K"):
            params["resolution"] = resolution

    check_refs = [
        RefImage(name=ref.get("name") or "reference", role=ref.get("role") or "reference")
        for ref in refs_payload
    ]
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=prompt_text,
        negative=negative.strip(),
        refs=check_refs,
        count=1,
        params=params,
    )
    routing.check(conn, model, req)
    estimate = routing.estimate(model, req)
    target = routing.target(model)

    job_id = db.new_id()
    snapshot: dict[str, Any] = {
        "prompt": prompt_text,
        "negative": negative.strip(),
        "count": 1,
        "params": params,
        "refs": refs_payload,
        "model_id": model["id"],
        "model_name": model["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": modality,
        "style": style,
        "source": source,
        "tool": "",
        "options": {},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "shot_id": shot["id"],
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            model["id"],
            model["name"],
            model.get("channel_name") or "",
            modality,
            project_id,
            db.dumps(snapshot),
            model["channel_id"],
            db.now(),
        ),
    )
    return {
        "job_id": job_id,
        "shot_id": shot["id"],
        "estimate": estimate,
        "modality": modality,
        "target": target.public(),
    }


@router.post("/{project_id}/scenes/{scene_id}/ai-plan")
async def ai_plan_scene(
    project_id: str,
    scene_id: str,
    data: SceneAiPlanIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    project = _project_or_404(conn, project_id)
    scene = _scene_or_404(conn, project_id, scene_id)
    shots = db.rows(
        conn,
        "SELECT * FROM storyboard_shots WHERE project_id = ? AND scene_id = ? ORDER BY sort_order, shot_no",
        (project_id, scene_id),
    )
    if not shots:
        raise Conflict("当前场次没有镜头，请先添加镜头")

    # Find last shot prompt from preceding scene for EXTERNAL_PREVIOUS continuity link
    prev_scene = db.one(
        conn,
        """
        SELECT id FROM story_scenes
        WHERE project_id = ? AND (sort_order < ? OR (sort_order = ? AND scene_no < ?))
        ORDER BY sort_order DESC, scene_no DESC LIMIT 1
        """,
        (project_id, scene["sort_order"], scene["sort_order"], scene["scene_no"]),
    )
    external_prev_prompt = ""
    if prev_scene:
        prev_shot = db.one(
            conn,
            "SELECT prompt, video_prompt FROM storyboard_shots WHERE scene_id = ? ORDER BY sort_order DESC, shot_no DESC LIMIT 1",
            (prev_scene["id"],),
        )
        if prev_shot:
            external_prev_prompt = str(
                (prev_shot.get("video_prompt") or prev_shot.get("prompt") or "")
                if data.mode == "video_prompts"
                else (prev_shot.get("prompt") or "")
            )

    entity_rows = db.rows(conn, "SELECT * FROM project_entities WHERE project_id = ?", (project_id,))
    entities_by_id = {e["id"]: e for e in entity_rows}

    plan = await storyboard_ai.plan_scene_prompts(
        conn,
        scene,
        shots,
        entities_by_id,
        mode=data.mode,
        style_id=data.style,
        external_prev_prompt=external_prev_prompt,
        use_llm=data.use_llm,
    )

    if data.apply:
        stamp = db.now()
        target_col = "video_prompt" if data.mode == "video_prompts" else "prompt"
        key_to_shot_id = {storyboard_ai.make_shot_key(s["id"]): s["id"] for s in shots}
        for item in plan["items"]:
            sid = key_to_shot_id.get(item["shotKey"])
            if not sid:
                continue
            move = item.get("camera_move")
            if move and move in sb.CAMERA_MOVES:
                conn.execute(
                    f"UPDATE storyboard_shots SET {target_col} = ?, camera_move = ?, updated_at = ? WHERE id = ?",
                    (item["prompt"], move, stamp, sid),
                )
            else:
                conn.execute(
                    f"UPDATE storyboard_shots SET {target_col} = ?, updated_at = ? WHERE id = ?",
                    (item["prompt"], stamp, sid),
                )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))

    board = _serialize_storyboard(conn, project)
    return {
        "source": plan["source"],
        "note": plan["note"],
        "continuity": plan["continuity"],
        "updated_count": len(plan["items"]),
        "items": plan["items"],
        "storyboard": board,
    }


@router.post("/{project_id}/scenes/{scene_id}/generate-grid")
def generate_scene_grid(
    project_id: str,
    scene_id: str,
    data: SceneGridGenerateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    scene = _scene_or_404(conn, project_id, scene_id)
    rows_n, cols_n = (3, 3) if data.layout == "3x3" else (2, 2)
    cap = rows_n * cols_n

    all_shots = db.rows(
        conn,
        "SELECT * FROM storyboard_shots WHERE project_id = ? AND scene_id = ? ORDER BY sort_order, shot_no",
        (project_id, scene_id),
    )
    if not all_shots:
        raise Conflict("当前场次没有镜头")
    if data.shot_ids:
        by_id = {s["id"]: s for s in all_shots}
        chosen = [by_id[sid] for sid in data.shot_ids if sid in by_id][:cap]
    else:
        chosen = all_shots[:cap]
    if not chosen:
        raise Conflict("未匹配到有效镜头")

    model_row = db.one(conn, "SELECT * FROM models WHERE id = ?", (data.model_id,))
    if not model_row or model_row["modality"] != "image":
        raise Conflict("宫格分镜需要选择一个可用的图像模型")
    model = routing.load_model(conn, data.model_id)

    entity_rows = db.rows(conn, "SELECT * FROM project_entities WHERE project_id = ?", (project_id,))
    entities_by_id = {e["id"]: e for e in entity_rows}

    grid_prompt, refs_payload = storyboard_ai.compose_grid_prompt(
        scene,
        chosen,
        entities_by_id,
        rows=rows_n,
        cols=cols_n,
        style_id=data.style,
    )
    max_refs = int(model.get("caps", {}).get("max_refs", 0) or 0)
    if max_refs <= 0:
        refs_payload = []
    elif len(refs_payload) > max_refs:
        refs_payload = refs_payload[:max_refs]

    params = {"aspect_ratio": data.aspect_ratio or "16:9", "resolution": data.resolution or "2K"}
    check_refs = [RefImage(name=r["name"], role=r["role"]) for r in refs_payload]
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=grid_prompt,
        negative="",
        refs=check_refs,
        count=1,
        params=params,
    )
    routing.check(conn, model, req)
    estimate = routing.estimate(model, req)
    target = routing.target(model)

    job_id = db.new_id()
    snapshot: dict[str, Any] = {
        "prompt": grid_prompt,
        "negative": "",
        "count": 1,
        "params": params,
        "refs": refs_payload,
        "model_id": data.model_id,
        "model_name": model_row["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": "image",
        "style": data.style,
        "source": "director_grid",
        "tool": "",
        "options": {},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "grid_split": {
            "rows": rows_n,
            "cols": cols_n,
            "shot_ids": [s["id"] for s in chosen],
        },
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, 'image', ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            data.model_id,
            model_row["name"],
            model.get("channel_name") or "",
            project_id,
            db.dumps(snapshot),
            model["channel_id"],
            db.now(),
        ),
    )
    return {
        "job_id": job_id,
        "layout": data.layout,
        "shot_ids": [s["id"] for s in chosen],
        "estimate": estimate,
        "target": target.public(),
    }


@router.post("/{project_id}/scenes/{scene_id}/split-grid-to-shots")
def split_grid_to_shots(
    project_id: str,
    scene_id: str,
    data: SplitGridToShotsIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    project = _project_or_404(conn, project_id)
    _scene_or_404(conn, project_id, scene_id)
    source = db.one(conn, "SELECT * FROM assets WHERE id = ?", (data.asset_id,))
    if not source or source["kind"] != "image":
        raise NotFound("源宫格图片不存在")
    src_path = storage.resolve_media(source["path"])
    if not src_path:
        raise NotFound("源图片文件已丢失")

    total = data.rows * data.columns
    target_shot_ids = data.shot_ids[:total]
    cells = list(range(len(target_shot_ids)))
    try:
        crops = storage.split_image(src_path, data.rows, data.columns, cells, trim_borders=True)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc

    stamp = db.now()
    bound: list[dict[str, str]] = []
    for cell_idx, raw_bytes in crops:
        sid = target_shot_ids[cell_idx]
        shot = db.one(
            conn,
            "SELECT id, hero_asset_id FROM storyboard_shots WHERE id = ? AND project_id = ? AND scene_id = ?",
            (sid, project_id, scene_id),
        )
        if not shot:
            continue
        rec = storage.save_output(raw_bytes, "image")
        cid = db.new_id()
        r_i, c_i = divmod(cell_idx, data.columns)
        conn.execute(
            """
            INSERT INTO assets
              (id, kind, path, thumb_path, width, height, bytes, prompt, model_id, model_name,
               params, origin, meta, parent_id, root_id, tool, version, project_id, created_at)
            VALUES (?, 'image', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'split', ?, ?, ?, 'storyboard_grid_split', 1, ?, ?)
            """,
            (
                cid,
                rec["path"],
                rec.get("thumb_path"),
                rec.get("width"),
                rec.get("height"),
                rec.get("bytes"),
                source.get("prompt") or "",
                source.get("model_id"),
                source.get("model_name") or "",
                source.get("params") or "{}",
                db.dumps(
                    {
                        "source_asset_id": source["id"],
                        "grid": {"rows": data.rows, "columns": data.columns, "row": r_i, "col": c_i, "index": cell_idx},
                        "shot_id": sid,
                    }
                ),
                source["id"],
                source["id"],
                project_id,
                stamp,
            ),
        )
        conn.execute(
            """
            INSERT INTO shot_assets(shot_id, asset_id, role, created_at)
            VALUES (?, ?, 'keyframe', ?)
            ON CONFLICT(shot_id, asset_id) DO UPDATE SET role = excluded.role
            """,
            (sid, cid, stamp),
        )
        conn.execute(
            "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
            (cid, stamp, sid),
        )
        bound.append({"shot_id": sid, "asset_id": cid})

    return {"bound": bound, "storyboard": _serialize_storyboard(conn, project)}


def _queue_shot_dub(
    conn: sqlite3.Connection,
    project_id: str,
    shot: dict[str, Any],
    model_row: dict[str, Any],
    model: dict[str, Any],
    *,
    voice_override: str = "",
    default_voice: str = "alloy",
    speed_override: float | None = None,
    text_override: str = "",
) -> dict[str, Any]:
    raw_dialogue = (text_override or shot.get("dialogue") or "").strip()
    if not raw_dialogue:
        raise Conflict("该镜头还没有填写对白/旁白文本")

    speaker, spoken = entity_core.parse_dialogue_speaker(raw_dialogue)
    spoken_text = spoken or raw_dialogue

    voice = voice_override.strip()
    speed = speed_override
    matched_entity: dict[str, Any] | None = None

    if speaker:
        matched_entity = db.one(
            conn,
            "SELECT * FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ?",
            (project_id, speaker),
        )
    if not matched_entity:
        for eid in db.loads(shot.get("entity_ids"), []):
            cand = db.one(
                conn,
                "SELECT * FROM project_entities WHERE id = ? AND project_id = ? AND kind = 'character' AND voice_id != ''",
                (eid, project_id),
            )
            if cand:
                matched_entity = cand
                break

    if not voice and matched_entity and matched_entity.get("voice_id"):
        voice = str(matched_entity["voice_id"]).strip()
    if not voice and speaker:
        legacy_char = db.one(
            conn,
            "SELECT voice_preset FROM story_characters WHERE project_id = ? AND name = ? AND voice_preset != '' LIMIT 1",
            (project_id, speaker),
        )
        if legacy_char and legacy_char.get("voice_preset"):
            voice = str(legacy_char["voice_preset"]).strip()
    if speed is None and matched_entity and matched_entity.get("voice_speed"):
        speed = float(matched_entity["voice_speed"])
    voice = voice or default_voice.strip() or "alloy"
    speed = float(speed if speed is not None else 1.0)

    params: dict[str, Any] = {"voice": voice, "speed": speed}
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=spoken_text,
        negative="",
        refs=[],
        count=1,
        params=params,
    )
    routing.check(conn, model, req)
    estimate = routing.estimate(model, req)

    job_id = db.new_id()
    snapshot: dict[str, Any] = {
        "prompt": spoken_text,
        "negative": "",
        "count": 1,
        "params": params,
        "refs": [],
        "model_id": model_row["id"],
        "model_name": model_row["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": "audio",
        "style": "none",
        "source": "director_dub",
        "tool": "",
        "options": {"speaker": speaker or (matched_entity["name"] if matched_entity else "")},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "shot_id": shot["id"],
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, 'audio', ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            model_row["id"],
            model_row["name"],
            model.get("channel_name") or "",
            project_id,
            db.dumps(snapshot),
            model["channel_id"],
            db.now(),
        ),
    )
    return {
        "job_id": job_id,
        "shot_id": shot["id"],
        "speaker": speaker or (matched_entity["name"] if matched_entity else ""),
        "voice": voice,
        "speed": speed,
        "text": spoken_text,
        "estimate": estimate,
    }


@router.post("/{project_id}/shots/{shot_id}/dub")
def dub_shot(
    project_id: str,
    shot_id: str,
    data: ShotDubIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    shot = _shot_or_404(conn, project_id, shot_id)
    model_row = db.one(conn, "SELECT * FROM models WHERE id = ?", (data.model_id,))
    if not model_row or model_row["modality"] != "audio":
        raise Conflict("请选择一个可用的语音配音 (TTS) 模型")
    model = routing.load_model(conn, data.model_id)
    return _queue_shot_dub(
        conn,
        project_id,
        shot,
        model_row,
        model,
        voice_override=data.voice,
        speed_override=data.speed,
        text_override=data.text,
    )


@router.post("/{project_id}/scenes/{scene_id}/dub")
def dub_scene(
    project_id: str,
    scene_id: str,
    data: SceneDubIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    _scene_or_404(conn, project_id, scene_id)
    model_row = db.one(conn, "SELECT * FROM models WHERE id = ?", (data.model_id,))
    if not model_row or model_row["modality"] != "audio":
        raise Conflict("请选择一个可用的语音配音 (TTS) 模型")
    model = routing.load_model(conn, data.model_id)
    shots = db.rows(
        conn,
        "SELECT * FROM storyboard_shots WHERE project_id = ? AND scene_id = ? ORDER BY sort_order, shot_no",
        (project_id, scene_id),
    )
    queued: list[dict[str, Any]] = []
    skipped = 0
    for shot in shots:
        if not (shot.get("dialogue") or "").strip():
            skipped += 1
            continue
        if not data.overwrite and shot.get("audio_asset_id"):
            skipped += 1
            continue
        item = _queue_shot_dub(
            conn,
            project_id,
            shot,
            model_row,
            model,
            voice_override="",
            default_voice=data.default_voice,
            speed_override=data.speed,
        )
        queued.append(item)
    if not queued:
        raise Conflict("当前场次没有待配音的对白镜头")
    return {"queued": queued, "skipped": skipped}


@router.post("/{project_id}/shots/{shot_id}/generate")
def generate_for_shot(
    project_id: str,
    shot_id: str,
    data: ShotGenerateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    shot = _shot_or_404(conn, project_id, shot_id)
    scene = _scene_or_404(conn, project_id, shot["scene_id"])

    if not db.one(conn, "SELECT id FROM models WHERE id = ?", (data.model_id,)):
        raise Conflict("请选择一个可用模型")
    model = routing.load_model(conn, data.model_id)
    return _enqueue_shot_job(
        conn,
        project_id=project_id,
        scene=scene,
        shot=shot,
        model=model,
        prompt_override=data.prompt,
        negative=data.negative,
        aspect_ratio=data.aspect_ratio,
        resolution=data.resolution,
        duration=data.duration,
        use_hero_as_first_frame=data.use_hero_as_first_frame,
        use_last_frame=data.use_last_frame,
        style=data.style,
        source="director",
        entity_ref_mode=data.entity_ref_mode,
        inject_entity_appearance=data.inject_entity_appearance,
    )


@router.post("/{project_id}/storyboard/batch-generate")
def batch_generate_storyboard(
    project_id: str,
    data: StoryboardBatchGenerateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    if not db.one(conn, "SELECT id FROM models WHERE id = ?", (data.model_id,)):
        raise Conflict("请选择一个可用模型")
    model = routing.load_model(conn, data.model_id)
    expected_modality = "image" if data.mode == "keyframes" else "video"
    if model["modality"] != expected_modality:
        label = "图像模型" if expected_modality == "image" else "视频模型"
        raise Conflict(f"当前批量模式需要选择{label}")

    if data.scene_id:
        scenes = [_scene_or_404(conn, project_id, data.scene_id)]
    else:
        scenes = db.rows(
            conn,
            "SELECT * FROM story_scenes WHERE project_id = ? ORDER BY sort_order, scene_no, created_at",
            (project_id,),
        )
    if not scenes:
        raise Conflict("当前项目还没有场次或分镜")

    queued_items: list[dict[str, Any]] = []
    skipped_items: list[dict[str, Any]] = []

    for scene in scenes:
        shots = db.rows(
            conn,
            "SELECT * FROM storyboard_shots WHERE scene_id = ? AND project_id = ? ORDER BY sort_order, shot_no, created_at",
            (scene["id"], project_id),
        )
        for shot in shots:
            hero_kind: str | None = None
            if shot.get("hero_asset_id"):
                hero_row = db.one(conn, "SELECT kind FROM assets WHERE id = ?", (shot["hero_asset_id"],))
                if hero_row:
                    hero_kind = hero_row["kind"]

            if data.mode == "keyframes":
                if data.skip_existing and hero_kind is not None:
                    skipped_items.append(
                        {"shot_id": shot["id"], "shot_no": shot["shot_no"], "reason": "已有主画面"}
                    )
                    continue
            else:
                if data.skip_existing and hero_kind == "video":
                    skipped_items.append(
                        {"shot_id": shot["id"], "shot_no": shot["shot_no"], "reason": "已有视频成片"}
                    )
                    continue
                first_frame_id = _find_shot_first_frame_id(conn, shot)
                if not first_frame_id:
                    skipped_items.append(
                        {"shot_id": shot["id"], "shot_no": shot["shot_no"], "reason": "缺少首帧图"}
                    )
                    continue

            result = _enqueue_shot_job(
                conn,
                project_id=project_id,
                scene=scene,
                shot=shot,
                model=model,
                negative=data.negative,
                aspect_ratio=data.aspect_ratio,
                resolution=data.resolution,
                duration=data.duration,
                use_hero_as_first_frame=(data.mode == "videos"),
                style=data.style,
                source="director_batch",
                entity_ref_mode=data.entity_ref_mode,
                inject_entity_appearance=data.inject_entity_appearance,
            )
            queued_items.append(
                {
                    "shot_id": shot["id"],
                    "shot_no": int(shot.get("shot_no") or 1),
                    "scene_id": scene["id"],
                    "job_id": result["job_id"],
                }
            )

    return {
        "mode": data.mode,
        "queued": len(queued_items),
        "skipped": len(skipped_items),
        "job_ids": [item["job_id"] for item in queued_items],
        "items": queued_items,
        "skipped_items": skipped_items,
    }


@router.post("/{project_id}/shots/{shot_id}/relay-prev-tail")
async def relay_prev_shot_tail_frame(
    project_id: str,
    shot_id: str,
):
    """Extract the tail frame of the immediately preceding shot's video and set it as this shot's hero keyframe."""

    with db.connect() as conn:
        _project_or_404(conn, project_id)
        shot = _shot_or_404(conn, project_id, shot_id)
        ordered = db.rows(
            conn,
            """
            SELECT sh.*
            FROM storyboard_shots sh
            JOIN story_scenes sc ON sc.id = sh.scene_id
            WHERE sh.project_id = ?
            ORDER BY sc.sort_order, sc.scene_no, sc.created_at, sh.sort_order, sh.shot_no, sh.created_at
            """,
            (project_id,),
        )
        idx = next((i for i, item in enumerate(ordered) if item["id"] == shot_id), -1)
        if idx <= 0:
            raise Conflict("当前已是第一个镜头，没有上一镜可接力")
        prev_shot = ordered[idx - 1]

        video_asset: dict[str, Any] | None = None
        if prev_shot.get("hero_asset_id"):
            hero = db.one(conn, "SELECT * FROM assets WHERE id = ?", (prev_shot["hero_asset_id"],))
            if hero and hero.get("kind") == "video":
                video_asset = hero
        if not video_asset:
            video_asset = db.one(
                conn,
                """
                SELECT a.*
                FROM shot_assets sa
                JOIN assets a ON a.id = sa.asset_id
                WHERE sa.shot_id = ? AND a.kind = 'video'
                ORDER BY sa.created_at DESC
                LIMIT 1
                """,
                (prev_shot["id"],),
            )
        if not video_asset:
            raise Conflict("上一镜还没有生成视频，无法抽取尾帧")
        video_path = storage.resolve_media(video_asset.get("path") or "")
        if not video_path or not video_path.exists():
            raise Conflict("上一镜的视频文件已丢失")
        prev_duration_ms = video_asset.get("duration_ms")
        prev_video_id = video_asset["id"]
        prev_root_id = video_asset.get("root_id") or prev_video_id
        prev_shot_id = prev_shot["id"]
        prev_shot_no = int(prev_shot.get("shot_no") or 1)
        shot_scene_id = shot["scene_id"]
        shot_title = shot.get("title") or f"镜头 {shot.get('shot_no', 1)}"

    try:
        frame_bytes = await asyncio.to_thread(storage.extract_last_frame, video_path, prev_duration_ms)
        record = await asyncio.to_thread(storage.save_output, frame_bytes, "image", None)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc

    asset_id = db.new_id()
    stamp = db.now()
    try:
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            max_ver = int(
                db.scalar(
                    conn,
                    "SELECT COALESCE(MAX(version), 0) FROM assets WHERE root_id = ?",
                    (prev_root_id,),
                )
                or 0
            )
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
                   job_id, prompt, negative, model_id, model_name, channel_name, params, origin, meta,
                   parent_id, root_id, tool, version, project_id, folder_id, created_at)
                VALUES (?, 'image', ?, ?, NULL, ?, ?, NULL, ?, NULL, ?, '', NULL, '', '', '{}', 'frame', ?, ?, ?, 'tail_relay', ?, ?, NULL, ?)
                """,
                (
                    asset_id,
                    record["path"],
                    record.get("thumb_path"),
                    record.get("width"),
                    record.get("height"),
                    record.get("bytes"),
                    f"尾帧接力（来自镜头 #{prev_shot_no}）· {shot_title}",
                    db.dumps(
                        {
                            "source_asset_id": prev_video_id,
                            "source_shot_id": prev_shot_id,
                            "tool": "tail_relay",
                        }
                    ),
                    prev_video_id,
                    prev_root_id,
                    max_ver + 1,
                    project_id,
                    stamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO shot_assets(shot_id, asset_id, role, created_at)
                VALUES (?, ?, 'keyframe', ?)
                ON CONFLICT(shot_id, asset_id) DO UPDATE SET role = 'keyframe'
                """,
                (shot_id, asset_id, stamp),
            )
            conn.execute(
                "UPDATE storyboard_shots SET hero_asset_id = ?, updated_at = ? WHERE id = ?",
                (asset_id, stamp, shot_id),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
            asset_row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))
            board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
            scene = next(s for s in board["scenes"] if s["id"] == shot_scene_id)
            updated_shot = next(item for item in scene["shots"] if item["id"] == shot_id)
    except Exception:
        storage.delete_files(record.get("path"), record.get("thumb_path"))
        raise

    return {
        "asset": lineage.asset_brief(asset_row) if asset_row else None,
        "shot": updated_shot,
        "prev_shot_id": prev_shot_id,
    }


async def _synthesize_for_shot(
    project_id: str,
    shot_id: str,
    *,
    text_override: str = "",
    voice_override: str = "",
    prompt_text: str = "",
    speed: float = 1.0,
    response_format: str = "wav",
    sync_duration: bool = True,
) -> dict[str, Any]:
    with db.connect() as conn:
        _project_or_404(conn, project_id)
        shot = _shot_or_404(conn, project_id, shot_id)
        dialogue_text = (text_override or shot.get("dialogue") or "").strip()
        if not dialogue_text:
            raise Conflict("该镜头没有对白或旁白文本，无法生成配音")

        speaker = (shot.get("speaker") or "").strip()
        if not speaker and dialogue_text:
            parsed_sp, parsed_text = entity_core.parse_dialogue_speaker(dialogue_text)
            if parsed_sp:
                speaker = parsed_sp
                dialogue_text = parsed_text or dialogue_text
        resolved_voice = (voice_override or "").strip()
        resolved_speed = speed
        prompt_wav_path = None
        matched_entity = None
        if speaker:
            matched_entity = db.one(
                conn,
                "SELECT * FROM project_entities WHERE project_id = ? AND kind = 'character' AND name = ? LIMIT 1",
                (project_id, speaker),
            )
            if matched_entity:
                if not resolved_voice and matched_entity.get("voice_id"):
                    resolved_voice = str(matched_entity["voice_id"]).strip()
                if speed == 1.0 and matched_entity.get("voice_speed"):
                    resolved_speed = float(matched_entity["voice_speed"])
            char_row = db.one(
                conn,
                "SELECT * FROM story_characters WHERE project_id = ? AND name = ? LIMIT 1",
                (project_id, speaker),
            )
            if char_row:
                if not resolved_voice and char_row.get("voice_preset"):
                    resolved_voice = str(char_row["voice_preset"]).strip()
                if char_row.get("voice_ref_asset_id"):
                    ref_audio = db.one(
                        conn,
                        "SELECT path, kind FROM assets WHERE id = ?",
                        (char_row["voice_ref_asset_id"],),
                    )
                    if ref_audio and ref_audio.get("kind") == "audio" and ref_audio.get("path"):
                        prompt_wav_path = storage.resolve_media(ref_audio["path"])
        tts_cfg = tts.get_config(conn)
        shot_scene_id = shot["scene_id"]
        shot_no = int(shot.get("shot_no") or 1)
        shot_title = shot.get("title") or f"镜头 {shot_no}"

        try:
            audio_bytes, mime, ext = await tts.synthesize(
                conn,
                text=dialogue_text,
                voice=resolved_voice,
                prompt_wav_path=prompt_wav_path,
                prompt_text=prompt_text,
                speed=resolved_speed,
                response_format=response_format,
            )
        except Conflict:
            raise
        except httpx.TimeoutException as exc:
            raise Conflict("TTS 配音请求超时，请检查本地或上游配音服务状态") from exc
        except httpx.HTTPError as exc:
            raise Conflict(f"无法连接 TTS 服务：{type(exc).__name__}") from exc

    record = await asyncio.to_thread(storage.save_audio_bytes, audio_bytes, mime, ext)
    audio_dur_ms = int(record.get("duration_ms") or 0)
    asset_id = db.new_id()
    stamp = db.now()
    provider_label = "CosyVoice TTS" if tts_cfg["provider"] == "cosyvoice" else (tts_cfg["model"] or "OpenAI TTS")

    try:
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes,
                   job_id, prompt, negative, model_id, model_name, channel_name, params, origin, meta,
                   parent_id, root_id, tool, version, project_id, folder_id, created_at)
                VALUES (?, 'audio', ?, NULL, NULL, NULL, NULL, ?, ?, NULL, ?, '', NULL, ?, ?, ?, 'audio', ?,
                        NULL, ?, 'tts', 1, ?, NULL, ?)
                """,
                (
                    asset_id,
                    record["path"],
                    record.get("duration_ms"),
                    record["bytes"],
                    dialogue_text[:500],
                    provider_label,
                    tts_cfg["provider"],
                    db.dumps(
                        {
                            "voice": resolved_voice or tts_cfg.get("voice", ""),
                            "speed": resolved_speed,
                            "format": response_format,
                        }
                    ),
                    db.dumps(
                        {
                            "shot_id": shot_id,
                            "shot_title": shot_title,
                            "speaker": speaker,
                            "provider": tts_cfg["provider"],
                            "mime": record["mime"],
                        }
                    ),
                    asset_id,
                    project_id,
                    stamp,
                ),
            )
            if sync_duration and audio_dur_ms > 0:
                synced_ms = max(2000, min(120_000, audio_dur_ms + 300))
                conn.execute(
                    "UPDATE storyboard_shots SET audio_asset_id = ?, duration_ms = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                    (asset_id, synced_ms, stamp, shot_id, project_id),
                )
            else:
                conn.execute(
                    "UPDATE storyboard_shots SET audio_asset_id = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                    (asset_id, stamp, shot_id, project_id),
                )
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
            asset_row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))
            board = _serialize_storyboard(conn, _project_or_404(conn, project_id))
            scene = next(s for s in board["scenes"] if s["id"] == shot_scene_id)
            updated_shot = next(item for item in scene["shots"] if item["id"] == shot_id)
    except Exception:
        storage.delete_files(record.get("path"))
        raise

    return {
        "asset": lineage.asset_brief(asset_row) if asset_row else None,
        "shot": updated_shot,
        "duration_ms": audio_dur_ms,
        "synced_shot_duration_ms": updated_shot["duration_ms"],
    }


@router.post("/{project_id}/shots/{shot_id}/tts")
async def generate_shot_tts(
    project_id: str,
    shot_id: str,
    data: ShotTtsIn,
):
    return await _synthesize_for_shot(
        project_id,
        shot_id,
        text_override=data.text,
        voice_override=data.voice,
        prompt_text=data.prompt_text,
        speed=data.speed,
        response_format=data.response_format,
        sync_duration=data.sync_duration,
    )


@router.post("/{project_id}/storyboard/batch-tts")
async def batch_generate_storyboard_tts(
    project_id: str,
    data: StoryboardBatchTtsIn,
):
    with db.connect() as conn:
        _project_or_404(conn, project_id)
        if not tts.get_config(conn)["configured"]:
            raise Conflict("请先在「设置 → AI 配音引擎（TTS）」填写服务地址")
        if data.scene_id:
            _scene_or_404(conn, project_id, data.scene_id)
            shots = db.rows(
                conn,
                """
                SELECT sh.*
                FROM storyboard_shots sh
                WHERE sh.project_id = ? AND sh.scene_id = ?
                ORDER BY sh.sort_order, sh.shot_no, sh.created_at
                """,
                (project_id, data.scene_id),
            )
        else:
            shots = db.rows(
                conn,
                """
                SELECT sh.*
                FROM storyboard_shots sh
                JOIN story_scenes sc ON sc.id = sh.scene_id
                WHERE sh.project_id = ?
                ORDER BY sc.sort_order, sc.scene_no, sc.created_at, sh.sort_order, sh.shot_no, sh.created_at
                """,
                (project_id,),
            )
        existing_audio_ids = {
            row["id"]
            for row in db.rows(
                conn,
                "SELECT id FROM assets WHERE project_id = ? AND kind = 'audio'",
                (project_id,),
            )
        }

    items: list[dict[str, Any]] = []
    skipped_items: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    # Strictly serial execution to avoid VRAM/RAM contention on local TTS servers.
    for shot in shots:
        sid = shot["id"]
        shot_no = int(shot.get("shot_no") or 1)
        if not (shot.get("dialogue") or "").strip():
            skipped_items.append({"shot_id": sid, "shot_no": shot_no, "reason": "无对白/旁白"})
            continue
        if data.skip_existing and shot.get("audio_asset_id") and shot["audio_asset_id"] in existing_audio_ids:
            skipped_items.append({"shot_id": sid, "shot_no": shot_no, "reason": "已有配音"})
            continue
        try:
            res = await _synthesize_for_shot(
                project_id,
                sid,
                voice_override=data.voice,
                speed=data.speed,
                response_format=data.response_format,
                sync_duration=data.sync_duration,
            )
            items.append(
                {
                    "shot_id": sid,
                    "shot_no": shot_no,
                    "asset_id": res["asset"]["id"] if res.get("asset") else None,
                    "duration_ms": res["duration_ms"],
                    "synced_shot_duration_ms": res["synced_shot_duration_ms"],
                }
            )
        except Conflict as exc:
            errors.append({"shot_id": sid, "shot_no": shot_no, "error": exc.message})

    with db.connect() as conn:
        board = _serialize_storyboard(conn, _project_or_404(conn, project_id))

    return {
        "generated": len(items),
        "skipped": len(skipped_items),
        "failed": len(errors),
        "items": items,
        "skipped_items": skipped_items,
        "errors": errors,
        "storyboard": board,
    }
