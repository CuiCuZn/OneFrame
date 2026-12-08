"""Projects / collections and per-project asset folders."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from .. import db
from ..errors import Conflict, NotFound
from .deps import get_conn
from .schemas import FolderIn, FolderPatch, ProjectIn, ProjectPatch

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _thumb_url(asset_id: str | None, thumb_path: str | None) -> str:
    if not asset_id:
        return ""
    if thumb_path:
        return f"/api/assets/{asset_id}/file?size=thumb&v={str(thumb_path).rsplit('/', 1)[-1]}"
    return f"/api/assets/{asset_id}/file?size=thumb"


def validate_target(
    conn: sqlite3.Connection,
    project_id: str | None,
    folder_id: str | None,
) -> tuple[str | None, str | None]:
    """Validate (project_id, folder_id) consistency and return normalized pair."""

    pid = (project_id or "").strip() or None
    fid = (folder_id or "").strip() or None

    if fid:
        folder = db.one(conn, "SELECT id, project_id FROM project_folders WHERE id = ?", (fid,))
        if not folder:
            raise Conflict("目标文件夹不存在")
        if pid and folder["project_id"] != pid:
            raise Conflict("所选文件夹不属于目标项目")
        pid = folder["project_id"]

    if pid:
        project = db.one(conn, "SELECT id FROM projects WHERE id = ?", (pid,))
        if not project:
            raise Conflict("目标项目不存在")

    return pid, fid


def _project_or_404(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM projects WHERE id = ?", (project_id,))
    if not row:
        raise NotFound("项目不存在")
    return row


def _folder_or_404(conn: sqlite3.Connection, project_id: str, folder_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM project_folders WHERE id = ? AND project_id = ?",
        (folder_id, project_id),
    )
    if not row:
        raise NotFound("文件夹不存在")
    return row


def _serialize_folders(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    folders = db.rows(
        conn,
        "SELECT * FROM project_folders WHERE project_id = ? ORDER BY sort_order, created_at",
        (project_id,),
    )
    if not folders:
        return []
    counts = {
        row["folder_id"]: int(row["cnt"] or 0)
        for row in db.rows(
            conn,
            "SELECT folder_id, COUNT(*) AS cnt FROM assets WHERE project_id = ? AND folder_id IS NOT NULL GROUP BY folder_id",
            (project_id,),
        )
    }
    cover_ids = {f["cover_asset_id"] for f in folders if f.get("cover_asset_id")}
    cover_thumbs: dict[str, str | None] = {}
    if cover_ids:
        marks = ",".join("?" for _ in cover_ids)
        for row in db.rows(
            conn,
            f"SELECT id, thumb_path FROM assets WHERE id IN ({marks})",
            list(cover_ids),
        ):
            cover_thumbs[row["id"]] = row.get("thumb_path")

    # Fallback latest asset per folder when no explicit cover is set (1 row per folder).
    fallback_covers: dict[str, tuple[str, str | None]] = {}
    for row in db.rows(
        conn,
        """
        SELECT folder_id, id, thumb_path
        FROM (
            SELECT folder_id, id, thumb_path,
                   ROW_NUMBER() OVER (PARTITION BY folder_id ORDER BY adopted DESC, created_at DESC) AS rn
            FROM assets
            WHERE project_id = ? AND folder_id IS NOT NULL
        )
        WHERE rn = 1
        """,
        (project_id,),
    ):
        fallback_covers[row["folder_id"]] = (row["id"], row.get("thumb_path"))

    items: list[dict[str, Any]] = []
    for folder in folders:
        fid = folder["id"]
        explicit_id = folder.get("cover_asset_id")
        if explicit_id and explicit_id in cover_thumbs:
            cover_url = _thumb_url(explicit_id, cover_thumbs[explicit_id])
        elif fid in fallback_covers:
            cover_url = _thumb_url(*fallback_covers[fid])
        else:
            cover_url = ""
        items.append(
            {
                "id": fid,
                "project_id": folder["project_id"],
                "name": folder["name"],
                "parent_id": folder.get("parent_id"),
                "cover_asset_id": explicit_id if (explicit_id and explicit_id in cover_thumbs) else None,
                "cover_url": cover_url,
                "sort_order": int(folder.get("sort_order") or 0),
                "asset_count": counts.get(fid, 0),
                "created_at": folder["created_at"],
                "updated_at": folder["updated_at"],
            }
        )
    return items


def _serialize_projects(
    conn: sqlite3.Connection,
    project_rows: list[dict[str, Any]],
    *,
    include_folders: bool = False,
) -> list[dict[str, Any]]:
    if not project_rows:
        return []
    ids = [row["id"] for row in project_rows]
    marks = ",".join("?" for _ in ids)

    asset_stats = {
        row["project_id"]: {
            "asset_count": int(row["total"] or 0),
            "adopted_count": int(row["adopted"] or 0),
        }
        for row in db.rows(
            conn,
            f"""
            SELECT project_id,
                   COUNT(*) AS total,
                   SUM(CASE WHEN adopted = 1 THEN 1 ELSE 0 END) AS adopted
            FROM assets
            WHERE project_id IN ({marks})
            GROUP BY project_id
            """,
            ids,
        )
    }
    job_counts = {
        row["project_id"]: int(row["cnt"] or 0)
        for row in db.rows(
            conn,
            f"SELECT project_id, COUNT(*) AS cnt FROM jobs WHERE project_id IN ({marks}) GROUP BY project_id",
            ids,
        )
    }
    folder_counts = {
        row["project_id"]: int(row["cnt"] or 0)
        for row in db.rows(
            conn,
            f"SELECT project_id, COUNT(*) AS cnt FROM project_folders WHERE project_id IN ({marks}) GROUP BY project_id",
            ids,
        )
    }

    explicit_ids = {row["cover_asset_id"] for row in project_rows if row.get("cover_asset_id")}
    explicit_thumbs: dict[str, str | None] = {}
    if explicit_ids:
        cmarks = ",".join("?" for _ in explicit_ids)
        for row in db.rows(
            conn,
            f"SELECT id, thumb_path FROM assets WHERE id IN ({cmarks})",
            list(explicit_ids),
        ):
            explicit_thumbs[row["id"]] = row.get("thumb_path")

    fallback_covers: dict[str, tuple[str, str | None]] = {}
    for row in db.rows(
        conn,
        f"""
        SELECT project_id, id, thumb_path
        FROM (
            SELECT project_id, id, thumb_path,
                   ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY adopted DESC, created_at DESC) AS rn
            FROM assets
            WHERE project_id IN ({marks})
        )
        WHERE rn = 1
        """,
        ids,
    ):
        fallback_covers[row["project_id"]] = (row["id"], row.get("thumb_path"))

    result: list[dict[str, Any]] = []
    for row in project_rows:
        pid = row["id"]
        explicit = row.get("cover_asset_id")
        if explicit and explicit in explicit_thumbs:
            cover_url = _thumb_url(explicit, explicit_thumbs[explicit])
            resolved_cover_id = explicit
        elif pid in fallback_covers:
            cover_url = _thumb_url(*fallback_covers[pid])
            resolved_cover_id = None
        else:
            cover_url = ""
            resolved_cover_id = None

        stats = asset_stats.get(pid, {"asset_count": 0, "adopted_count": 0})
        item: dict[str, Any] = {
            "id": pid,
            "name": row["name"],
            "description": row["description"],
            "cover_asset_id": resolved_cover_id,
            "cover_url": cover_url,
            "status": row["status"],
            "sort_order": int(row.get("sort_order") or 0),
            "meta": db.loads(row.get("meta"), {}),
            "asset_count": stats["asset_count"],
            "adopted_count": stats["adopted_count"],
            "job_count": job_counts.get(pid, 0),
            "folder_count": folder_counts.get(pid, 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_folders:
            item["folders"] = _serialize_folders(conn, pid)
        result.append(item)
    return result


@router.get("")
def list_projects(
    status: str = Query(default="", max_length=20),
    include_folders: bool = Query(default=False),
    conn: sqlite3.Connection = Depends(get_conn),
):
    if status in ("active", "archived"):
        rows = db.rows(
            conn,
            "SELECT * FROM projects WHERE status = ? ORDER BY sort_order, updated_at DESC",
            (status,),
        )
    else:
        rows = db.rows(
            conn,
            "SELECT * FROM projects ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, sort_order, updated_at DESC",
        )
    unassigned = db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE project_id IS NULL") or 0
    return {
        "items": _serialize_projects(conn, rows, include_folders=include_folders),
        "unassigned_assets": int(unassigned),
    }


@router.post("")
def create_project(data: ProjectIn, conn: sqlite3.Connection = Depends(get_conn)):
    name = data.name.strip()
    if not name:
        raise Conflict("项目名称不能为空")
    cover_id = (data.cover_asset_id or "").strip() or None
    if cover_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (cover_id,)):
        raise Conflict("封面作品不存在")
    project_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO projects
          (id, name, description, cover_asset_id, status, sort_order, meta, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'active', 0, '{}', ?, ?)
        """,
        (project_id, name, data.description.strip(), cover_id, stamp, stamp),
    )
    row = _project_or_404(conn, project_id)
    return _serialize_projects(conn, [row], include_folders=True)[0]


@router.get("/{project_id}")
def get_project(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _project_or_404(conn, project_id)
    return _serialize_projects(conn, [row], include_folders=True)[0]


@router.patch("/{project_id}")
def patch_project(
    project_id: str,
    data: ProjectPatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    fields = data.model_fields_set
    updates: list[str] = []
    args: list[Any] = []
    if "name" in fields and data.name is not None:
        name = data.name.strip()
        if not name:
            raise Conflict("项目名称不能为空")
        updates.append("name = ?")
        args.append(name)
    if "description" in fields and data.description is not None:
        updates.append("description = ?")
        args.append(data.description.strip())
    if "status" in fields and data.status is not None:
        updates.append("status = ?")
        args.append(data.status)
    if "sort_order" in fields and data.sort_order is not None:
        updates.append("sort_order = ?")
        args.append(int(data.sort_order))
    if "cover_asset_id" in fields:
        cover_id = (data.cover_asset_id or "").strip() or None
        if cover_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (cover_id,)):
            raise Conflict("封面作品不存在")
        updates.append("cover_asset_id = ?")
        args.append(cover_id)
    if updates:
        updates.append("updated_at = ?")
        args.append(db.now())
        args.append(project_id)
        conn.execute(f"UPDATE projects SET {', '.join(updates)} WHERE id = ?", args)
    row = _project_or_404(conn, project_id)
    return _serialize_projects(conn, [row], include_folders=True)[0]


@router.delete("/{project_id}")
def delete_project(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _project_or_404(conn, project_id)
    locked_count = int(
        db.scalar(
            conn,
            "SELECT COUNT(*) FROM assets WHERE project_id = ? AND locked = 1",
            (project_id,),
        )
        or 0
    )
    if locked_count > 0:
        raise Conflict("该项目下包含已锁定的不可变定稿，请先解锁后再删除项目")
    # Safe delete: detach assets & jobs instead of deleting media files.
    conn.execute(
        "UPDATE assets SET project_id = NULL, folder_id = NULL WHERE project_id = ?",
        (project_id,),
    )
    conn.execute(
        "UPDATE jobs SET project_id = NULL, folder_id = NULL WHERE project_id = ?",
        (project_id,),
    )
    conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return {"ok": True}


@router.post("/{project_id}/folders")
def create_folder(
    project_id: str,
    data: FolderIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    name = data.name.strip()
    if not name:
        raise Conflict("文件夹名称不能为空")
    parent_id = (data.parent_id or "").strip() or None
    if parent_id:
        _folder_or_404(conn, project_id, parent_id)
    cover_id = (data.cover_asset_id or "").strip() or None
    if cover_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (cover_id,)):
        raise Conflict("封面作品不存在")
    folder_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO project_folders
          (id, project_id, name, parent_id, cover_asset_id, sort_order, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (folder_id, project_id, name, parent_id, cover_id, stamp, stamp),
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    folders = _serialize_folders(conn, project_id)
    created = next(item for item in folders if item["id"] == folder_id)
    return created


@router.patch("/{project_id}/folders/{folder_id}")
def patch_folder(
    project_id: str,
    folder_id: str,
    data: FolderPatch,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _folder_or_404(conn, project_id, folder_id)
    fields = data.model_fields_set
    updates: list[str] = []
    args: list[Any] = []
    if "name" in fields and data.name is not None:
        name = data.name.strip()
        if not name:
            raise Conflict("文件夹名称不能为空")
        updates.append("name = ?")
        args.append(name)
    if "sort_order" in fields and data.sort_order is not None:
        updates.append("sort_order = ?")
        args.append(int(data.sort_order))
    if "cover_asset_id" in fields:
        cover_id = (data.cover_asset_id or "").strip() or None
        if cover_id and not db.one(conn, "SELECT id FROM assets WHERE id = ?", (cover_id,)):
            raise Conflict("封面作品不存在")
        updates.append("cover_asset_id = ?")
        args.append(cover_id)
    if updates:
        stamp = db.now()
        updates.append("updated_at = ?")
        args.append(stamp)
        args.append(folder_id)
        conn.execute(f"UPDATE project_folders SET {', '.join(updates)} WHERE id = ?", args)
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    folders = _serialize_folders(conn, project_id)
    return next(item for item in folders if item["id"] == folder_id)


@router.delete("/{project_id}/folders/{folder_id}")
def delete_folder(
    project_id: str,
    folder_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    folder = _folder_or_404(conn, project_id, folder_id)
    locked_count = int(
        db.scalar(
            conn,
            "SELECT COUNT(*) FROM assets WHERE folder_id = ? AND locked = 1",
            (folder_id,),
        )
        or 0
    )
    if locked_count > 0:
        raise Conflict("该文件夹下包含已锁定的不可变定稿，请先解锁后再删除")
    # Re-parent child folders so none are orphaned.
    conn.execute(
        "UPDATE project_folders SET parent_id = ? WHERE parent_id = ? AND project_id = ?",
        (folder.get("parent_id"), folder_id, project_id),
    )
    conn.execute("UPDATE assets SET folder_id = NULL WHERE folder_id = ?", (folder_id,))
    conn.execute("UPDATE jobs SET folder_id = NULL WHERE folder_id = ?", (folder_id,))
    conn.execute("DELETE FROM project_folders WHERE id = ? AND project_id = ?", (folder_id, project_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {"ok": True}
