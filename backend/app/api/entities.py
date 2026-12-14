"""Project RPS (Role / Prop / Scene) entity management, script extraction and sheet generation."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from .. import db
from ..core import entities as entity_core, lineage, router as routing
from ..errors import Conflict, NotFound
from ..providers import RefImage
from .deps import get_conn
from .schemas import EntityExtractIn, EntityGenerateIn, EntityIn, EntityPatch

router = APIRouter(prefix="/api/projects", tags=["entities"])


def _project_or_404(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM projects WHERE id = ?", (project_id,))
    if not row:
        raise NotFound("项目不存在")
    return row


def _entity_or_404(conn: sqlite3.Connection, project_id: str, entity_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM project_entities WHERE id = ? AND project_id = ?",
        (entity_id, project_id),
    )
    if not row:
        raise NotFound("资产实体不存在")
    return row


def serialize_entities(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    asset_ids: set[str] = set()
    for r in rows:
        if r.get("primary_asset_id"):
            asset_ids.add(r["primary_asset_id"])
        if r.get("sheet_asset_id"):
            asset_ids.add(r["sheet_asset_id"])
    asset_map: dict[str, dict[str, Any]] = {}
    if asset_ids:
        marks = ",".join("?" for _ in asset_ids)
        for arow in db.rows(conn, f"SELECT * FROM assets WHERE id IN ({marks})", list(asset_ids)):
            asset_map[arow["id"]] = lineage.asset_brief(arow)

    out: list[dict[str, Any]] = []
    for r in rows:
        primary_id = r.get("primary_asset_id")
        sheet_id = r.get("sheet_asset_id")
        out.append(
            {
                "id": r["id"],
                "project_id": r["project_id"],
                "kind": r["kind"],
                "name": r["name"],
                "summary": r.get("summary") or "",
                "appearance": r.get("appearance") or "",
                "voice_id": r.get("voice_id") or "",
                "voice_name": r.get("voice_name") or "",
                "voice_speed": float(r.get("voice_speed") or 1.0),
                "primary_asset_id": primary_id if primary_id in asset_map else None,
                "primary_asset": asset_map.get(primary_id) if primary_id else None,
                "sheet_asset_id": sheet_id if sheet_id in asset_map else None,
                "sheet_asset": asset_map.get(sheet_id) if sheet_id else None,
                "meta": db.loads(r.get("meta"), {}),
                "sort_order": int(r.get("sort_order") or 0),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
        )
    return out


@router.get("/{project_id}/entities")
def list_entities(
    project_id: str,
    kind: str = Query(default="", max_length=20),
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    if kind in ("character", "scene", "prop"):
        rows = db.rows(
            conn,
            "SELECT * FROM project_entities WHERE project_id = ? AND kind = ? ORDER BY sort_order, created_at",
            (project_id, kind),
        )
    else:
        rows = db.rows(
            conn,
            "SELECT * FROM project_entities WHERE project_id = ? ORDER BY kind, sort_order, created_at",
            (project_id,),
        )
    return {"items": serialize_entities(conn, rows)}


@router.post("/{project_id}/entities")
def create_entity(
    project_id: str,
    data: EntityIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    name = data.name.strip()
    if data.kind == "scene":
        loc = str((data.meta or {}).get("location") or name)
        tod = str((data.meta or {}).get("time_of_day") or "")
        if "_" not in name and tod:
            name = entity_core.normalize_scene_name(loc, tod)
    existing = db.one(
        conn,
        "SELECT id FROM project_entities WHERE project_id = ? AND kind = ? AND name = ?",
        (project_id, data.kind, name),
    )
    if existing:
        raise Conflict(f"同类型资产「{name}」已存在")

    next_order = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM project_entities WHERE project_id = ? AND kind = ?",
            (project_id, data.kind),
        )
        or 1
    )
    eid = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO project_entities
          (id, project_id, kind, name, summary, appearance, voice_id, voice_name, voice_speed,
           primary_asset_id, sheet_asset_id, meta, sort_order, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            eid,
            project_id,
            data.kind,
            name,
            data.summary.strip(),
            data.appearance.strip(),
            data.voice_id.strip(),
            data.voice_name.strip(),
            float(data.voice_speed),
            data.primary_asset_id,
            data.sheet_asset_id,
            db.dumps(data.meta or {}),
            next_order,
            stamp,
            stamp,
        ),
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    return serialize_entities(conn, [_entity_or_404(conn, project_id, eid)])[0]


@router.patch("/{project_id}/entities/{entity_id}")
def patch_entity(
    project_id: str,
    entity_id: str,
    data: EntityPatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _entity_or_404(conn, project_id, entity_id)
    fields = data.model_fields_set
    updates: list[str] = []
    args: list[Any] = []

    if "name" in fields and data.name is not None:
        new_name = data.name.strip()
        conflict = db.one(
            conn,
            "SELECT id FROM project_entities WHERE project_id = ? AND kind = ? AND name = ? AND id != ?",
            (project_id, row["kind"], new_name, entity_id),
        )
        if conflict:
            raise Conflict(f"同类型资产「{new_name}」已存在")
        updates.append("name = ?")
        args.append(new_name)
    for col in ("summary", "appearance", "voice_id", "voice_name"):
        if col in fields and getattr(data, col) is not None:
            updates.append(f"{col} = ?")
            args.append(str(getattr(data, col)).strip())
    if "voice_speed" in fields and data.voice_speed is not None:
        updates.append("voice_speed = ?")
        args.append(float(data.voice_speed))
    if "primary_asset_id" in fields:
        updates.append("primary_asset_id = ?")
        args.append(data.primary_asset_id or None)
    if "sheet_asset_id" in fields:
        updates.append("sheet_asset_id = ?")
        args.append(data.sheet_asset_id or None)
    if "meta" in fields and data.meta is not None:
        updates.append("meta = ?")
        args.append(db.dumps(data.meta))
    if "sort_order" in fields and data.sort_order is not None:
        updates.append("sort_order = ?")
        args.append(int(data.sort_order))

    if updates:
        stamp = db.now()
        updates.append("updated_at = ?")
        args.extend([stamp, entity_id, project_id])
        conn.execute(
            f"UPDATE project_entities SET {', '.join(updates)} WHERE id = ? AND project_id = ?",
            args,
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    return serialize_entities(conn, [_entity_or_404(conn, project_id, entity_id)])[0]


@router.delete("/{project_id}/entities/{entity_id}")
def delete_entity(
    project_id: str,
    entity_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _entity_or_404(conn, project_id, entity_id)
    conn.execute("DELETE FROM project_entities WHERE id = ? AND project_id = ?", (entity_id, project_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {"ok": True}


@router.post("/{project_id}/entities/extract")
async def extract_project_entities(
    project_id: str,
    data: EntityExtractIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    scenes = db.rows(
        conn,
        "SELECT * FROM story_scenes WHERE project_id = ? ORDER BY sort_order, scene_no",
        (project_id,),
    )
    if not scenes and not data.text.strip():
        raise Conflict("该项目还没有剧本场次，请先在导演台导入剧本或传入待提取文本")

    extracted, source, note = await entity_core.extract_entities(
        conn,
        scenes,
        data.text,
        use_llm=data.use_llm,
    )
    stamp = db.now()
    created_count = 0
    updated_count = 0

    for group_key in ("characters", "scenes", "props"):
        for item in extracted.get(group_key, []):
            kind = item["kind"]
            name = item["name"]
            existing = db.one(
                conn,
                "SELECT * FROM project_entities WHERE project_id = ? AND kind = ? AND name = ?",
                (project_id, kind, name),
            )
            if existing:
                # Preserve user's images, voices and custom descriptions; only fill blank fields.
                new_summary = existing.get("summary") or item.get("summary") or ""
                new_appearance = existing.get("appearance") or item.get("appearance") or ""
                if new_summary != (existing.get("summary") or "") or new_appearance != (existing.get("appearance") or ""):
                    conn.execute(
                        "UPDATE project_entities SET summary = ?, appearance = ?, updated_at = ? WHERE id = ?",
                        (new_summary, new_appearance, stamp, existing["id"]),
                    )
                    updated_count += 1
            else:
                next_order = int(
                    db.scalar(
                        conn,
                        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM project_entities WHERE project_id = ? AND kind = ?",
                        (project_id, kind),
                    )
                    or 1
                )
                conn.execute(
                    """
                    INSERT INTO project_entities
                      (id, project_id, kind, name, summary, appearance, voice_id, voice_name, voice_speed,
                       primary_asset_id, sheet_asset_id, meta, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, '', '', 1.0, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        db.new_id(),
                        project_id,
                        kind,
                        name,
                        item.get("summary") or "",
                        item.get("appearance") or "",
                        db.dumps(item.get("meta") or {}),
                        next_order,
                        stamp,
                        stamp,
                    ),
                )
                created_count += 1

    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    all_rows = db.rows(
        conn,
        "SELECT * FROM project_entities WHERE project_id = ? ORDER BY kind, sort_order, created_at",
        (project_id,),
    )
    return {
        "source": source,
        "note": note,
        "created": created_count,
        "updated": updated_count,
        "items": serialize_entities(conn, all_rows),
    }


@router.post("/{project_id}/entities/{entity_id}/generate")
def generate_entity_asset(
    project_id: str,
    entity_id: str,
    data: EntityGenerateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    entity = _entity_or_404(conn, project_id, entity_id)
    row = db.one(conn, "SELECT * FROM models WHERE id = ?", (data.model_id,))
    if not row or row["modality"] != "image":
        raise Conflict("请选择一个可用的图像模型")
    model = routing.load_model(conn, data.model_id)

    prompt_text = entity_core.build_entity_prompt(
        entity,
        mode=data.mode,
        style_id=data.style,
        extra_prompt=data.extra_prompt,
    )
    # If generating a sheet and a primary asset already exists, pass primary asset as reference if model supports refs.
    refs_payload: list[dict[str, Any]] = []
    max_refs = int(model.get("caps", {}).get("max_refs", 0) or 0)
    if data.mode == "sheet" and max_refs > 0 and entity.get("primary_asset_id"):
        ref_row = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (entity["primary_asset_id"],))
        if ref_row and ref_row["kind"] == "image":
            refs_payload.append(
                {
                    "asset_id": ref_row["id"],
                    "role": "character" if entity["kind"] == "character" else "reference",
                    "name": entity["name"],
                    "variant": "base",
                }
            )

    default_ratio = "3:2" if data.mode == "sheet" else ("16:9" if entity["kind"] == "scene" else "3:4")
    aspect_ratio = data.aspect_ratio.strip() or default_ratio
    params: dict[str, Any] = {
        "aspect_ratio": aspect_ratio,
        "resolution": data.resolution or "1K",
    }

    check_refs = [RefImage(name=r["name"], role=r["role"]) for r in refs_payload]
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=prompt_text,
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
        "prompt": prompt_text,
        "negative": "",
        "count": 1,
        "params": params,
        "refs": refs_payload,
        "model_id": data.model_id,
        "model_name": row["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": "image",
        "style": data.style,
        "source": "entity",
        "tool": "",
        "options": {},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "entity_id": entity_id,
        "entity_slot": data.mode,
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, 'image', ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            data.model_id,
            row["name"],
            model.get("channel_name") or "",
            project_id,
            db.dumps(snapshot),
            model["channel_id"],
            db.now(),
        ),
    )
    return {
        "job_id": job_id,
        "entity_id": entity_id,
        "slot": data.mode,
        "estimate": estimate,
        "target": target.public(),
    }
