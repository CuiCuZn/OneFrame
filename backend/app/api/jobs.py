"""Job listing, detail, cancel and retry."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, Query

from .. import db
from ..core import storage, worker
from ..errors import Conflict, NotFound
from .deps import get_conn

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

TERMINAL = ("succeeded", "failed", "canceled", "uncertain")

JOB_ASSET_COLUMNS = (
    "id, job_id, kind, path, thumb_path, poster_path, width, height, duration_ms, bytes, "
    "favorite, adopted, locked, locked_at, locked_by, tags, prompt, negative, model_name, params, meta, "
    "parent_id, root_id, tool, version, project_id, folder_id, created_at"
)


def duration_ms(row: dict) -> int | None:
    start = row.get("started_at") or row.get("created_at")
    end = row.get("finished_at")
    if not start or not end:
        return None
    try:
        seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    except ValueError:
        return None
    return max(0, int(seconds * 1000))


def _format_job_asset(asset: dict) -> dict:
    item = dict(asset)
    thumb_path = item.pop("thumb_path", None)
    poster_path = item.pop("poster_path", None)
    item.pop("path", None)
    item.pop("job_id", None)
    item["url"] = f"/api/assets/{item['id']}/file"
    item["thumb_url"] = (
        f"/api/assets/{item['id']}/file?size=thumb&v={thumb_path.rsplit('/', 1)[-1]}"
        if thumb_path
        else f"/api/assets/{item['id']}/file?size=thumb"
    )
    item["poster_url"] = (
        f"/api/assets/{item['id']}/file?size=poster&v={poster_path.rsplit('/', 1)[-1]}"
        if poster_path
        else ""
    )
    item["download_url"] = f"/api/assets/{item['id']}/file?dl=1"
    item["favorite"] = bool(item.get("favorite"))
    item["adopted"] = bool(item.get("adopted"))
    item["locked"] = bool(item.get("locked"))
    item["params"] = db.loads(item.get("params"), {})
    item["meta"] = db.loads(item.get("meta"), {})
    return item


def _build_job(
    row: dict,
    assets: list[dict],
    channel_names: dict[str, str],
    *,
    detail: bool = False,
) -> dict:
    req = db.loads(row.get("request"), {})
    channel_name = (
        row.get("channel_name")
        or req.get("channel_name", "")
        or channel_names.get(row.get("channel_id") or "", "")
    )
    data = {
        "id": row["id"],
        "model_id": row["model_id"],
        "model_name": row["model_name"],
        "channel_id": row.get("channel_id"),
        "channel_name": channel_name,
        "modality": row["modality"],
        "project_id": row.get("project_id") or req.get("project_id"),
        "folder_id": row.get("folder_id") or req.get("folder_id"),
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "error": row["error"],
        "price": row["price"],
        "currency": row["currency"],
        "external_url": row["external_url"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "duration_ms": duration_ms(row),
        "prompt": req.get("prompt", ""),
        "canceled": bool(row["canceled"]),
        "can_resume": bool(row["status"] == "uncertain" and row.get("upstream_job_id")),
        "assets": assets,
        "asset_count": len(assets),
    }
    if detail:
        data["request"] = req
        data["attempts"] = db.loads(row["attempts"], [])
    return data


def serialize_job(conn: sqlite3.Connection, row: dict, detail: bool = False) -> dict:
    raw_assets = db.rows(
        conn,
        f"SELECT {JOB_ASSET_COLUMNS} FROM assets WHERE job_id = ? ORDER BY created_at",
        (row["id"],),
    )
    assets = [_format_job_asset(asset) for asset in raw_assets]
    channel_names: dict[str, str] = {}
    if not row.get("channel_name") and row.get("channel_id"):
        ch = db.one(conn, "SELECT id, name FROM channels WHERE id = ?", (row["channel_id"],))
        if ch:
            channel_names[ch["id"]] = ch["name"]
    return _build_job(row, assets, channel_names, detail=detail)


def serialize_jobs_batch(conn: sqlite3.Connection, job_rows: list[dict]) -> list[dict]:
    if not job_rows:
        return []
    job_ids = [row["id"] for row in job_rows]
    marks = ",".join("?" for _ in job_ids)
    raw_assets = db.rows(
        conn,
        f"SELECT {JOB_ASSET_COLUMNS} FROM assets WHERE job_id IN ({marks}) ORDER BY created_at",
        job_ids,
    )
    assets_by_job: dict[str, list[dict]] = defaultdict(list)
    for asset in raw_assets:
        jid = asset.get("job_id")
        if jid:
            assets_by_job[jid].append(_format_job_asset(asset))

    missing_channel_ids = list(
        {
            row["channel_id"]
            for row in job_rows
            if not row.get("channel_name") and row.get("channel_id")
        }
    )
    channel_names: dict[str, str] = {}
    if missing_channel_ids:
        cmarks = ",".join("?" for _ in missing_channel_ids)
        for ch in db.rows(
            conn,
            f"SELECT id, name FROM channels WHERE id IN ({cmarks})",
            missing_channel_ids,
        ):
            channel_names[ch["id"]] = ch["name"]

    return [
        _build_job(row, assets_by_job.get(row["id"], []), channel_names)
        for row in job_rows
    ]


@router.get("")
def list_jobs(
    status: str = Query(default="", max_length=40),
    modality: str = Query(default="", max_length=10),
    project_id: str = Query(default="", max_length=64),
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: sqlite3.Connection = Depends(get_conn),
):
    clauses: list[str] = []
    args: list = []
    if status == "active":
        clauses.append("status IN ('queued','submitting','running')")
    elif status:
        clauses.append("status = ?")
        args.append(status)
    if modality:
        clauses.append("modality = ?")
        args.append(modality)
    if project_id == "__unassigned__":
        clauses.append("project_id IS NULL")
    elif project_id:
        clauses.append("project_id = ?")
        args.append(project_id)
    if q:
        clauses.append("(model_name LIKE ? OR channel_name LIKE ? OR request LIKE ?)")
        like = f"%{q}%"
        args.extend([like, like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = db.scalar(conn, f"SELECT COUNT(*) FROM jobs {where}", args) or 0
    rows = db.rows(
        conn,
        f"SELECT * FROM jobs {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        [*args, limit, offset],
    )
    return {"items": serialize_jobs_batch(conn, rows), "total": total}


@router.get("/{job_id}")
def get_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise NotFound("任务不存在")
    return serialize_job(conn, row, detail=True)


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise NotFound("任务不存在")
    if row["status"] in terminal_states():
        return {"ok": False, "message": "任务已结束"}
    if row["status"] == "queued":
        updated = conn.execute(
            "UPDATE jobs SET status='canceled', canceled=1, stage='已取消', finished_at=? "
            "WHERE id=? AND status='queued'",
            (db.now(), job_id),
        ).rowcount
        if updated:
            return {"ok": True, "message": "已取消"}
    conn.execute(
        "UPDATE jobs SET canceled=1, stage='取消中' "
        "WHERE id=? AND status NOT IN ('succeeded', 'failed', 'canceled', 'uncertain')",
        (job_id,),
    )
    return {"ok": True, "message": "已请求取消，将在下次轮询时停止"}


@router.post("/{job_id}/retry")
async def retry_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise NotFound("任务不存在")
    if row["status"] not in ("failed", "canceled", "uncertain"):
        raise Conflict("只有失败、取消或待核对的任务可以重试")
    try:
        await worker.runner.retry(job_id)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    return {"ok": True}


@router.post("/{job_id}/resume")
async def resume_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise NotFound("任务不存在")
    if row["status"] != "uncertain" or not row.get("upstream_job_id"):
        raise Conflict("只有保留了上游任务编号的待核对任务可以恢复查询")
    try:
        await worker.runner.resume(job_id)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    return {"ok": True}


@router.delete("/{job_id}")
def delete_job(job_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(conn, "SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise NotFound("任务不存在")
    if row["status"] not in terminal_states():
        raise Conflict("任务进行中，请先取消")
    req = db.loads(row.get("request"), {})
    mask_path = req.get("mask_path")
    count = db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE job_id = ?", (job_id,)) or 0
    deleted = conn.execute(
        "DELETE FROM jobs WHERE id = ? AND status IN ('succeeded', 'failed', 'canceled', 'uncertain')",
        (job_id,),
    ).rowcount
    if not deleted:
        raise Conflict("任务状态已变更，无法删除")
    conn.commit()
    if mask_path:
        storage.delete_files(mask_path)
    return {"ok": True, "kept_assets": int(count)}


def terminal_states() -> tuple[str, ...]:
    return ("succeeded", "failed", "canceled", "uncertain")
