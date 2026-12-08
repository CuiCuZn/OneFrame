"""Story scenes, Fountain import/export and storyboard shots (D3-M1 Director)."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .. import db
from ..core import lineage, prompt as prompt_engine, router as routing, storyboard as sb
from ..errors import Conflict, NotFound
from ..providers import RefImage
from .deps import get_conn
from .schemas import (
    SceneIn,
    ScenePatch,
    ShotAssetBindIn,
    ShotGenerateIn,
    ShotIn,
    ShotPatch,
    ShotReorderIn,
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
    shot_ids = [s["id"] for s in shots]
    links_by_shot: dict[str, list[dict[str, Any]]] = defaultdict(list)
    asset_ids: set[str] = set()
    for s in shots:
        if s.get("hero_asset_id"):
            asset_ids.add(s["hero_asset_id"])
        for rid in db.loads(s.get("ref_asset_ids"), []):
            if isinstance(rid, str) and rid:
                asset_ids.add(rid)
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
        hero_id = s.get("hero_asset_id")
        hero = asset_map.get(hero_id) if hero_id else None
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
                "dialogue": s.get("dialogue") or "",
                "notes": s.get("notes") or "",
                "ref_asset_ids": ref_ids,
                "ref_assets": ref_assets,
                "hero_asset_id": hero["id"] if hero else None,
                "hero_asset": hero,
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

    return {
        "project_id": project_id,
        "project_name": project["name"],
        "scenes": out_scenes,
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

    shot_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO storyboard_shots
          (id, project_id, scene_id, shot_no, title, shot_size, camera_angle, camera_move,
           duration_ms, prompt, dialogue, notes, ref_asset_ids, hero_asset_id, sort_order,
           created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            data.dialogue.strip(),
            data.notes.strip(),
            db.dumps(data.ref_asset_ids),
            hero_id,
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
    for field in ("title", "shot_size", "camera_angle", "camera_move", "prompt", "dialogue", "notes"):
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
    if data.set_hero or not row.get("hero_asset_id"):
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

    row = db.one(conn, "SELECT * FROM models WHERE id = ?", (data.model_id,))
    if not row:
        raise Conflict("请选择一个可用模型")
    model = routing.load_model(conn, data.model_id)
    modality = row["modality"]

    prompt_text = data.prompt.strip() or sb.compose_shot_prompt(scene, shot)
    if not prompt_text:
        raise Conflict("请先填写镜头画面描述或提示词")
    style = prompt_engine.STYLE_BY_ID.get(data.style)
    if style and style.get("zh") and style["zh"] not in prompt_text:
        prompt_text = f"{prompt_text}\n风格：{style['zh']}"

    max_refs = int(model.get("caps", {}).get("max_refs", 0) or 0)
    refs_payload: list[dict[str, Any]] = []
    if max_refs > 0:
        if modality == "video" and data.use_hero_as_first_frame and shot.get("hero_asset_id"):
            hero = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (shot["hero_asset_id"],))
            if hero and hero["kind"] == "image":
                refs_payload.append(
                    {"asset_id": hero["id"], "role": "reference", "name": "镜头首帧", "variant": "base"}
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

    params: dict[str, Any] = {"aspect_ratio": data.aspect_ratio or "16:9"}
    if modality == "image":
        params["resolution"] = data.resolution or "1K"
    else:
        params["duration"] = str(data.duration or max(4, min(12, round(int(shot.get("duration_ms") or 4000) / 1000))))

    check_refs = [
        RefImage(name=ref.get("name") or "reference", role=ref.get("role") or "reference")
        for ref in refs_payload
    ]
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=prompt_text,
        negative=data.negative.strip(),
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
        "negative": data.negative.strip(),
        "count": 1,
        "params": params,
        "refs": refs_payload,
        "model_id": data.model_id,
        "model_name": row["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": modality,
        "style": data.style,
        "source": "director",
        "tool": "",
        "options": {},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "shot_id": shot_id,
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            data.model_id,
            row["name"],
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
        "shot_id": shot_id,
        "estimate": estimate,
        "modality": modality,
        "target": target.public(),
    }
