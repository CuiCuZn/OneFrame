"""Generated asset library: listing, files, uploads, favourites, delete."""

from __future__ import annotations

import asyncio
import io
import sqlite3
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from .. import config, db
from ..core import auth as auth_core, library, lineage, net, storage
from ..errors import AppError, Conflict, NotFound
from . import projects as projects_api
from .deps import get_conn
from .schemas import AdoptIn, AssetPatch, AssignAssetsIn, BatchDeleteAssetsIn, CoverIn, ExtractAudioIn, FrameIn, LockAssetIn, SplitIn, TrimIn, UpscaleIn

router = APIRouter(prefix="/api/assets", tags=["assets"])

MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}


def serialize(row: dict) -> dict:
    meta = db.loads(row["meta"], {})
    return {
        "id": row["id"],
        "kind": row["kind"],
        "width": row["width"],
        "height": row["height"],
        "duration_ms": row["duration_ms"],
        "bytes": row["bytes"],
        "prompt": row["prompt"],
        "negative": row["negative"],
        "model_id": row["model_id"],
        "model_name": row["model_name"],
        "channel_name": row.get("channel_name") or str(meta.get("channel") or ""),
        "params": db.loads(row["params"], {}),
        "favorite": bool(row["favorite"]),
        "adopted": bool(row.get("adopted")),
        "locked": bool(row.get("locked")),
        "locked_at": row.get("locked_at"),
        "locked_by": row.get("locked_by") or "",
        "tags": row["tags"],
        "origin": row["origin"],
        "job_id": row["job_id"],
        "parent_id": row.get("parent_id"),
        "root_id": row.get("root_id"),
        "tool": row.get("tool") or "",
        "version": row.get("version") or 1,
        "project_id": row.get("project_id"),
        "folder_id": row.get("folder_id"),
        "created_at": row["created_at"],
        "meta": meta,
        "url": f"/api/assets/{row['id']}/file",
        "thumb_url": (
            f"/api/assets/{row['id']}/file?size=thumb&v={row['thumb_path'].rsplit('/', 1)[-1]}"
            if row.get("thumb_path")
            else f"/api/assets/{row['id']}/file?size=thumb"
        ),
        "poster_url": (
            f"/api/assets/{row['id']}/file?size=poster&v={row['poster_path'].rsplit('/', 1)[-1]}"
            if row.get("poster_path")
            else ""
        ),
        "download_url": f"/api/assets/{row['id']}/file?dl=1",
    }


def _asset_or_404(conn: sqlite3.Connection, asset_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (asset_id,))
    if not row:
        raise NotFound("作品不存在")
    return row


def _normalize_refs(raw: list[dict]) -> list[dict]:
    refs: list[dict] = []
    for ref in raw or []:
        if ref.get("source") in ("asset", "library"):
            refs.append(ref)
        elif ref.get("asset_id"):
            refs.append(
                {
                    "source": "asset",
                    "id": ref["asset_id"],
                    "role": ref.get("role") or "reference",
                    "name": ref.get("name") or "",
                    "variant": ref.get("variant") or "base",
                }
            )
        elif ref.get("library_id"):
            refs.append(
                {
                    "source": "library",
                    "id": ref["library_id"],
                    "role": ref.get("role") or "reference",
                    "name": ref.get("name") or "",
                    "variant": ref.get("variant") or "base",
                }
            )
    return refs


def _asset_refs(conn: sqlite3.Connection, row: dict) -> list[dict]:
    meta = db.loads(row.get("meta"), {})
    refs = meta.get("refs_snapshot") or []
    if not refs and row.get("job_id"):
        job = db.one(conn, "SELECT request FROM jobs WHERE id = ?", (row["job_id"],))
        if job:
            refs = db.loads(job.get("request"), {}).get("refs", [])
    items: list[dict] = []
    for ref in _normalize_refs(refs):
        source = ref["source"]
        ref_id = ref.get("id") or ""
        variant = ref.get("variant") or "base"
        item = {
            "role": ref.get("role") or "reference",
            "name": ref.get("name") or "",
            "source": source,
            "id": ref_id,
            "variant": variant,
            "url": "",
            "thumb_url": "",
            "missing": True,
            "_path": None,
        }
        if source == "asset":
            target = db.one(conn, "SELECT * FROM assets WHERE id = ?", (ref_id,))
            if target:
                path = storage.resolve_media(target["path"])
                item.update(
                    {
                        "url": f"/api/assets/{ref_id}/file",
                        "thumb_url": f"/api/assets/{ref_id}/file?size=thumb",
                        "missing": not bool(path),
                        "_path": path,
                    }
                )
        else:
            target = db.one(conn, "SELECT * FROM library_items WHERE id = ?", (ref_id,))
            if target:
                path_value = (
                    target.get("depth_path")
                    if variant == "depth" and target.get("depth_path")
                    else target.get("image_path")
                )
                path = library.resolve_item_path(path_value, conn=conn)
                allowed = bool(path)
                query = "?variant=depth" if variant == "depth" else ""
                thumb = f"/api/library/{ref_id}/file{query}{'&' if query else '?'}size=thumb"
                item.update(
                    {
                        "url": f"/api/library/{ref_id}/file{query}",
                        "thumb_url": thumb,
                        "missing": not allowed,
                        "_path": path,
                    }
                )
        items.append(item)
    return items


@router.get("/{asset_id}/versions")
def asset_versions(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    root = row.get("root_id") or row["id"]
    rows = db.rows(
        conn,
        "SELECT * FROM assets WHERE root_id = ? OR id = ? ORDER BY version, created_at",
        (root, root),
    )
    if not rows:
        rows = [row]
    return {
        "root_id": root,
        "current_id": row["id"],
        "items": [serialize(item) for item in rows],
    }


@router.get("/{asset_id}/refs")
def asset_refs(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    items = _asset_refs(conn, row)
    for item in items:
        item.pop("_path", None)
    return {"items": items}


@router.get("/{asset_id}/lineage")
def asset_lineage(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    return lineage.build_lineage(conn, row)


@router.post("/{asset_id}/adopt")
def adopt_asset(
    asset_id: str,
    data: AdoptIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _asset_or_404(conn, asset_id)
    if not data.adopted and row.get("locked"):
        raise Conflict("该版本已锁定为不可变定稿，请先解锁后再取消采纳")
    conn.execute(
        "UPDATE assets SET adopted = ? WHERE id = ?",
        (int(data.adopted), asset_id),
    )
    updated = _asset_or_404(conn, asset_id)
    lib_item = None
    lib_created = False
    if data.adopted and data.add_to_library:
        if updated["kind"] != "image":
            raise Conflict("只有图片作品可以同时加入参考库")
        item_id, lib_created = library.add_asset_reference(conn, updated)
        lib_row = db.one(conn, "SELECT * FROM library_items WHERE id = ?", (item_id,))
        if lib_row:
            lib_row["facets"] = library.item_facets(conn, item_id)
            lib_item = library.serialize_item(lib_row)
    return {
        "item": serialize(updated),
        "library_item": lib_item,
        "library_created": lib_created,
    }


@router.post("/{asset_id}/lock")
def lock_asset(
    asset_id: str,
    data: LockAssetIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _asset_or_404(conn, asset_id)
    user = getattr(request.state, "user", None)
    actor = (user.get("display_name") or user.get("username") or "") if isinstance(user, dict) else ""
    if data.locked:
        conn.execute(
            "UPDATE assets SET locked = 1, adopted = 1, locked_at = ?, locked_by = ? WHERE id = ?",
            (db.now(), actor, asset_id),
        )
    else:
        if row.get("locked") and auth_core.is_auth_enabled(conn):
            if not isinstance(user, dict) or user.get("role") != "admin":
                raise AppError("仅管理员可解锁已锁定的不可变定稿", status_code=403, code="forbidden")
        conn.execute(
            "UPDATE assets SET locked = 0, locked_at = NULL, locked_by = '' WHERE id = ?",
            (asset_id,),
        )
    return serialize(_asset_or_404(conn, asset_id))


@router.get("/{asset_id}/references.zip")
def references_zip(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    items = _asset_refs(conn, row)
    if not items:
        raise NotFound("这条作品没有参考图")
    if len(items) > 20:
        raise Conflict("参考图超过 20 张，无法打包")
    config.ensure_dirs()
    tmp = tempfile.NamedTemporaryFile(
        prefix=f"refs-{asset_id[:8]}-", suffix=".zip", dir=config.EXPORT_DIR, delete=False
    )
    tmp_path = Path(tmp.name)
    tmp.close()
    missing: list[str] = []
    total = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as bundle:
            for index, item in enumerate(items, start=1):
                path: Path | None = item.get("_path")
                if not path or not path.is_file():
                    missing.append(f"{index}. {item.get('role')} / {item.get('name') or item.get('id')}")
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                total += size
                if total > config.MAX_ZIP_BYTES:
                    raise Conflict("参考图总大小超过 100MB，无法打包")
                suffix = "".join(ch for ch in (path.suffix or ".png") if ch.isalnum() or ch == ".")[:10] or ".png"
                raw_role = str(item.get("role") or "reference")
                safe_role = "".join(ch if ch.isalnum() or ch in "_-" else "-" for ch in raw_role)[:24] or "reference"
                label = str(item.get("name") or safe_role or "reference")
                safe = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in label)[:48] or "reference"
                bundle.write(path, f"{index:02d}-{safe_role}-{safe}{suffix}")
            if missing:
                bundle.writestr("missing.txt", "以下参考图已丢失或不在允许目录内：\n" + "\n".join(missing))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return FileResponse(
        tmp_path,
        media_type="application/zip",
        filename=f"oneframe-references-{asset_id[:8]}.zip",
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(tmp_path.unlink, missing_ok=True),
    )


def _validate_public_url(raw: str) -> str:
    return net.validate_url(raw, allow_private=False, error_cls=Conflict, label="图片地址")


async def _download_remote_image(raw: str) -> tuple[bytes, str, str]:
    async with httpx.AsyncClient(
        follow_redirects=False, timeout=20.0, trust_env=False
    ) as client:
        data, _content_type, final_url = await net.stream_download(
            client,
            raw,
            max_bytes=config.MAX_URL_BYTES,
            timeout=20.0,
            headers={"Accept": "image/*"},
            allow_private=False,
            max_redirects=4,
            error_cls=Conflict,
            label="图片",
        )
    detected = storage.sniff_mime(data)
    if not detected.startswith("image/"):
        raise Conflict("该地址返回的不是受支持的图片格式")
    filename = Path(urlsplit(final_url).path).name or "remote"
    return data, detected, filename


@router.post("/import-url")
async def import_url(payload: dict):
    url = str(payload.get("url") or "")
    data, mime, filename = await _download_remote_image(url)
    record = await asyncio.to_thread(storage.save_upload, filename, data, mime)
    asset_id = db.new_id()
    try:
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, width, height, duration_ms, bytes, prompt, model_name,
                   origin, meta, root_id, version, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '远程素材', 'url', ?, ?, 1, ?)
                """,
                (
                    asset_id,
                    record.get("kind", "image"),
                    record["path"],
                    record.get("thumb_path"),
                    record.get("width"),
                    record.get("height"),
                    record.get("duration_ms"),
                    record.get("bytes"),
                    db.dumps({"source_url": url, "filename": filename}),
                    asset_id,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
            return serialize(_asset_or_404(conn, asset_id))
    except Exception:
        storage.delete_files(record.get("path"), record.get("thumb_path"))
        raise


def _next_version(conn: sqlite3.Connection, source: dict, root: str) -> int:
    base = int(source.get("version") or 1) if root == source["id"] else 0
    existing = int(
        db.scalar(
            conn,
            "SELECT COALESCE(MAX(version), 0) FROM assets WHERE root_id = ?",
            (root,),
        )
        or 0
    )
    return max(existing, base) + 1


def _insert_derived(
    conn: sqlite3.Connection,
    source: dict,
    record: dict,
    *,
    kind: str,
    origin: str,
    tool: str,
    meta: dict,
    parent_id: str | None = None,
    root_id: str | None = None,
    version: int | None = None,
) -> dict:
    asset_id = db.new_id()
    root = root_id or asset_id
    parent = parent_id or source["id"]
    if version is None:
        version = _next_version(conn, source, root)
    payload = {
        **meta,
        "source_asset_id": source["id"],
    }
    conn.execute(
        """
        INSERT INTO assets
          (id, kind, path, thumb_path, width, height, duration_ms, bytes, job_id, prompt,
           negative, model_id, model_name, params, origin, meta, parent_id, root_id, tool,
           version, project_id, folder_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            asset_id,
            kind,
            record["path"],
            record.get("thumb_path"),
            record.get("width"),
            record.get("height"),
            record.get("duration_ms"),
            record.get("bytes"),
            source.get("job_id"),
            source.get("prompt") or "",
            source.get("negative") or "",
            source.get("model_id"),
            source.get("model_name") or "",
            source.get("params") or "{}",
            origin,
            db.dumps(payload),
            parent,
            root,
            tool,
            version,
            source.get("project_id"),
            source.get("folder_id"),
            db.now(),
        ),
    )
    return serialize(_asset_or_404(conn, asset_id))


def _derived_asset(
    conn: sqlite3.Connection,
    source: dict,
    data: bytes,
    *,
    origin: str,
    tool: str,
    meta: dict,
    parent_id: str | None = None,
    root_id: str | None = None,
    version: int | None = None,
) -> dict:
    record = storage.save_output(data, "image")
    return _insert_derived(
        conn,
        source,
        record,
        kind="image",
        origin=origin,
        tool=tool,
        meta=meta,
        parent_id=parent_id,
        root_id=root_id,
        version=version,
    )


def _video_source(
    conn: sqlite3.Connection, asset_id: str
) -> tuple[dict, Path, int]:
    source = _asset_or_404(conn, asset_id)
    if source["kind"] != "video":
        raise Conflict("只有视频可以使用该工具")
    path = storage.resolve_media(source["path"])
    if not path:
        raise NotFound("源文件已丢失")
    duration = int(source.get("duration_ms") or 0)
    if not duration:
        duration = int(storage.probe_video(path).get("duration_ms") or 0)
    if not duration:
        raise Conflict("无法读取视频时长")
    return source, path, duration


@router.post("/{asset_id}/split")
def split_asset(
    asset_id: str,
    data: SplitIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source = _asset_or_404(conn, asset_id)
    if source["kind"] != "image":
        raise Conflict("只有图片可以拆分")
    path = storage.resolve_media(source["path"])
    if not path:
        raise NotFound("源文件已丢失")
    total = data.rows * data.columns
    cells = data.cells if data.cells is not None else list(range(total))
    cells = sorted({index for index in cells if 0 <= index < total})
    if not cells:
        raise Conflict("没有选择要拆分的格子")
    if len(cells) > config.MAX_SPLIT_CELLS:
        raise Conflict("一次最多拆分 16 个格子")
    try:
        crops = storage.split_image(path, data.rows, data.columns, cells)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    items = []
    for index, raw in crops:
        row, column = divmod(index, data.columns)
        items.append(
            _derived_asset(
                conn,
                source,
                raw,
                origin="split",
                tool="split",
                meta={
                    "grid": {
                        "rows": data.rows,
                        "columns": data.columns,
                        "row": row,
                        "col": column,
                        "index": index,
                    }
                },
            )
        )
    return {"items": items}


@router.post("/{asset_id}/upscale")
def upscale_asset(
    asset_id: str,
    data: UpscaleIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source = _asset_or_404(conn, asset_id)
    if source["kind"] != "image":
        raise Conflict("只有图片可以放大")
    path = storage.resolve_media(source["path"])
    if not path:
        raise NotFound("源文件已丢失")
    try:
        raw, width, height = storage.upscale_image(path, data.factor)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    root = source.get("root_id") or source["id"]
    version = _next_version(conn, source, root)
    return _derived_asset(
        conn,
        source,
        raw,
        origin="upscaled",
        tool="upscale",
        meta={"method": "lanczos", "factor": data.factor, "width": width, "height": height},
        parent_id=source["id"],
        root_id=root,
        version=version,
    )


@router.post("/{asset_id}/trim")
def trim_asset(
    asset_id: str,
    data: TrimIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source, path, duration = _video_source(conn, asset_id)
    if data.end_ms <= data.start_ms:
        raise Conflict("结束时间必须大于开始时间")
    if data.start_ms >= duration or data.end_ms > duration:
        raise Conflict("裁剪范围超出视频时长")
    if data.end_ms - data.start_ms < 200:
        raise Conflict("裁剪片段不能短于 0.2 秒")
    try:
        record = storage.trim_video(path, data.start_ms, data.end_ms, data.precise)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    root = source.get("root_id") or source["id"]
    item = _insert_derived(
        conn,
        source,
        record,
        kind="video",
        origin="trimmed",
        tool="trim",
        meta={
            "trim": {
                "start_ms": data.start_ms,
                "end_ms": data.end_ms,
                "precise": data.precise,
                "source_duration_ms": duration,
            }
        },
        parent_id=source["id"],
        root_id=root,
    )
    return {"item": item}


@router.post("/{asset_id}/frames")
def extract_frame(
    asset_id: str,
    data: FrameIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source, path, duration = _video_source(conn, asset_id)
    if data.at_ms >= duration:
        raise Conflict("时间点超出视频时长")
    try:
        raw = storage.extract_frame(path, data.at_ms)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    item = _derived_asset(
        conn,
        source,
        raw,
        origin="frame",
        tool="frame",
        meta={"frame": {"at_ms": data.at_ms, "source_duration_ms": duration}},
    )
    return {"item": item}


@router.post("/{asset_id}/cover")
def set_cover(
    asset_id: str,
    data: CoverIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source, path, duration = _video_source(conn, asset_id)
    if source.get("locked"):
        raise Conflict("该视频版本已锁定为不可变定稿，请先解锁后再修改封面")
    if data.at_ms >= duration:
        raise Conflict("时间点超出视频时长")
    try:
        cover = storage.make_cover(path, data.at_ms, asset_id)
        try:
            thumb = storage.make_image_thumb(cover, 640)
        except OSError:
            cover.unlink(missing_ok=True)
            raise
    except (ValueError, OSError) as exc:
        raise Conflict(str(exc) or "设置封面失败") from exc
    poster_rel = cover.relative_to(config.DATA_DIR).as_posix()
    thumb_rel = thumb.relative_to(config.DATA_DIR).as_posix()
    old_poster = source.get("poster_path")
    old_thumb = source.get("thumb_path")
    meta = db.loads(source.get("meta"), {})
    meta["cover"] = {"at_ms": data.at_ms}
    try:
        conn.execute(
            "UPDATE assets SET poster_path = ?, thumb_path = ?, meta = ? WHERE id = ?",
            (poster_rel, thumb_rel, db.dumps(meta), asset_id),
        )
    except Exception:
        storage.delete_files(poster_rel, thumb_rel)
        raise
    if old_poster and old_poster != poster_rel:
        storage.delete_files(old_poster)
    if old_thumb and old_thumb != thumb_rel:
        storage.delete_files(old_thumb)
    return serialize(_asset_or_404(conn, asset_id))


@router.post("/{asset_id}/extract-audio")
def extract_audio_track(
    asset_id: str,
    data: ExtractAudioIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    source = _asset_or_404(conn, asset_id)
    if source["kind"] != "video":
        raise Conflict("只有视频素材支持提取音轨")
    path = storage.resolve_media(source["path"])
    if not path:
        raise NotFound("源视频文件已丢失")
    try:
        record = storage.extract_audio(path, fmt=data.format)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    item = _insert_derived(
        conn,
        source,
        record,
        kind="audio",
        origin="audio",
        tool="extract_audio",
        meta={"audio": {"format": data.format, "source_duration_ms": source.get("duration_ms")}},
        version=1,
    )
    return {"item": item}


@router.get("")
def list_assets(
    kind: str = Query(default="", max_length=10),
    favorite: bool | None = None,
    adopted: bool | None = None,
    locked: bool | None = None,
    project_id: str = Query(default="", max_length=64),
    folder_id: str = Query(default="", max_length=64),
    q: str = Query(default="", max_length=200),
    model: str = Query(default="", max_length=80),
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: sqlite3.Connection = Depends(get_conn),
):
    clauses: list[str] = []
    args: list = []
    if kind:
        clauses.append("kind = ?")
        args.append(kind)
    if favorite is not None:
        clauses.append("favorite = ?")
        args.append(int(favorite))
    if adopted is not None:
        clauses.append("adopted = ?")
        args.append(int(adopted))
    if locked is not None:
        clauses.append("locked = ?")
        args.append(int(locked))
    if project_id == "__unassigned__":
        clauses.append("project_id IS NULL")
    elif project_id:
        clauses.append("project_id = ?")
        args.append(project_id)
    if folder_id == "__root__":
        clauses.append("folder_id IS NULL")
    elif folder_id:
        clauses.append("folder_id = ?")
        args.append(folder_id)
    if q:
        clauses.append("(prompt LIKE ? OR tags LIKE ? OR model_name LIKE ?)")
        like = f"%{q}%"
        args.extend([like, like, like])
    if model:
        clauses.append("model_id = ?")
        args.append(model)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total = db.scalar(conn, f"SELECT COUNT(*) FROM assets {where}", args) or 0
    rows = db.rows(
        conn,
        f"SELECT * FROM assets {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        [*args, limit, offset],
    )
    return {"items": [serialize(row) for row in rows], "total": total}


@router.post("/assign")
def assign_assets(data: AssignAssetsIn, conn: sqlite3.Connection = Depends(get_conn)):
    project_id, folder_id = projects_api.validate_target(conn, data.project_id, data.folder_id)
    unique_ids = list(dict.fromkeys(data.asset_ids))
    marks = ",".join("?" for _ in unique_ids)
    locked_count = int(
        db.scalar(
            conn,
            f"SELECT COUNT(*) FROM assets WHERE locked = 1 AND id IN ({marks})",
            unique_ids,
        )
        or 0
    )
    if locked_count > 0:
        raise Conflict("所选作品中包含已锁定的不可变定稿，请先解锁后再移动归属")
    updated = conn.execute(
        f"UPDATE assets SET project_id = ?, folder_id = ? WHERE id IN ({marks})",
        [project_id, folder_id, *unique_ids],
    ).rowcount
    if project_id:
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), project_id))
    return {
        "updated": int(updated or 0),
        "project_id": project_id,
        "folder_id": folder_id,
    }


@router.get("/stats")
def asset_stats(conn: sqlite3.Connection = Depends(get_conn)):
    by_kind = db.rows(conn, "SELECT kind, COUNT(*) AS count FROM assets GROUP BY kind")
    favorite = db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE favorite = 1") or 0
    adopted = db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE adopted = 1") or 0
    locked = db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE locked = 1") or 0
    return {
        "total": db.scalar(conn, "SELECT COUNT(*) FROM assets") or 0,
        "favorite": favorite,
        "adopted": adopted,
        "locked": locked,
        "by_kind": {row["kind"]: row["count"] for row in by_kind},
    }


@router.get("/{asset_id}")
def get_asset(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    return serialize(_asset_or_404(conn, asset_id))


@router.patch("/{asset_id}")
def patch_asset(
    asset_id: str, data: AssetPatch, conn: sqlite3.Connection = Depends(get_conn)
):
    row = _asset_or_404(conn, asset_id)
    if row.get("locked"):
        if data.adopted is False:
            raise Conflict("该版本已锁定为不可变定稿，请先解锁后再取消采纳")
        if data.tags is not None and data.tags != row.get("tags"):
            raise Conflict("该版本已锁定为不可变定稿，请先解锁后再修改标签")
        if "project_id" in data.model_fields_set or "folder_id" in data.model_fields_set:
            raise Conflict("该版本已锁定为不可变定稿，请先解锁后再修改项目或文件夹归属")
    if data.favorite is not None:
        conn.execute("UPDATE assets SET favorite = ? WHERE id = ?", (int(data.favorite), asset_id))
    if data.adopted is not None:
        conn.execute("UPDATE assets SET adopted = ? WHERE id = ?", (int(data.adopted), asset_id))
    if data.tags is not None:
        conn.execute("UPDATE assets SET tags = ? WHERE id = ?", (data.tags, asset_id))
    for field in ("width", "height", "duration_ms"):
        incoming = getattr(data, field)
        if incoming is not None and not (row.get(field) and int(row[field]) > 0):
            conn.execute(f"UPDATE assets SET {field} = ? WHERE id = ?", (int(incoming), asset_id))
    fields = data.model_fields_set
    if "project_id" in fields or "folder_id" in fields:
        next_project = data.project_id if "project_id" in fields else row.get("project_id")
        if "folder_id" in fields:
            next_folder = data.folder_id
        elif "project_id" in fields and next_project != row.get("project_id"):
            next_folder = None
        else:
            next_folder = row.get("folder_id")
        pid, fid = projects_api.validate_target(conn, next_project, next_folder)
        conn.execute(
            "UPDATE assets SET project_id = ?, folder_id = ? WHERE id = ?",
            (pid, fid, asset_id),
        )
        if pid:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), pid))
    return serialize(_asset_or_404(conn, asset_id))


def _purge_assets(conn: sqlite3.Connection, rows: list[dict]) -> list[str]:
    """Remove asset rows and clear all referencing foreign pointers inside DB."""

    if not rows:
        return []
    ids = [r["id"] for r in rows]
    marks = ",".join("?" for _ in ids)
    conn.execute(f"UPDATE projects SET cover_asset_id = NULL WHERE cover_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE project_folders SET cover_asset_id = NULL WHERE cover_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE storyboard_shots SET hero_asset_id = NULL WHERE hero_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE storyboard_shots SET audio_asset_id = NULL WHERE audio_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE storyboard_shots SET last_frame_asset_id = NULL WHERE last_frame_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE story_characters SET ref_asset_id = NULL WHERE ref_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE story_characters SET voice_ref_asset_id = NULL WHERE voice_ref_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE project_entities SET primary_asset_id = NULL WHERE primary_asset_id IN ({marks})", ids)
    conn.execute(f"UPDATE project_entities SET sheet_asset_id = NULL WHERE sheet_asset_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM library_items WHERE source = 'asset' AND external_id IN ({marks})", ids)
    conn.execute(f"DELETE FROM assets WHERE id IN ({marks})", ids)
    return ids


@router.post("/batch-delete")
def batch_delete_assets(data: BatchDeleteAssetsIn, conn: sqlite3.Connection = Depends(get_conn)):
    unique_ids = list(dict.fromkeys(aid.strip() for aid in data.asset_ids if aid.strip()))
    if not unique_ids:
        raise Conflict("请先选择要删除的作品")
    marks = ",".join("?" for _ in unique_ids)
    rows = db.rows(conn, f"SELECT * FROM assets WHERE id IN ({marks})", unique_ids)
    missing = max(0, len(unique_ids) - len(rows))
    locked_rows = [r for r in rows if r.get("locked")]
    deletable_rows = [r for r in rows if not r.get("locked")]
    if not deletable_rows:
        if locked_rows:
            raise Conflict("所选作品均为已锁定的不可变定稿，请先解锁后再删除")
        return {"deleted": 0, "deleted_ids": [], "skipped_locked": 0, "missing": missing}
    deleted_ids = _purge_assets(conn, deletable_rows)
    conn.commit()
    for row in deletable_rows:
        storage.delete_files(row["path"], row["thumb_path"], row["poster_path"])
    return {
        "deleted": len(deleted_ids),
        "deleted_ids": deleted_ids,
        "skipped_locked": len(locked_rows),
        "missing": missing,
    }


@router.delete("/{asset_id}")
def delete_asset(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    if row.get("locked"):
        raise Conflict("该版本已锁定为不可变定稿，请先解锁后再删除")
    _purge_assets(conn, [row])
    conn.commit()
    storage.delete_files(row["path"], row["thumb_path"], row["poster_path"])
    return {"ok": True}


@router.get("/{asset_id}/file")
def asset_file(
    asset_id: str,
    size: str = Query(default="full"),
    dl: int = Query(default=0),
    v: str | None = Query(default=None),
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _asset_or_404(conn, asset_id)
    if size == "poster":
        rel = row.get("poster_path") or row["thumb_path"] or row["path"]
    elif size == "thumb" and row["thumb_path"]:
        rel = row["thumb_path"]
    else:
        rel = row["path"]
    path = storage.resolve_media(rel) if rel else None
    if not path:
        path = storage.resolve_media(row["path"])
    if not path:
        raise HTTPException(status_code=404, detail="文件已丢失")
    media_type = MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
    filename = f"oneframe-{asset_id[:8]}{path.suffix}"
    private_mode = auth_core.is_auth_enabled(conn)
    if dl:
        return FileResponse(
            path,
            media_type=media_type,
            filename=filename,
            headers={"X-Content-Type-Options": "nosniff"},
        )
    scope = "private" if private_mode else "public"
    if size in ("thumb", "poster") and not v:
        cache_control = f"{scope}, max-age=300"
    else:
        cache_control = f"{scope}, max-age=31536000, immutable"
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": cache_control,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{asset_id}/draft")
def reuse_draft(asset_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = _asset_or_404(conn, asset_id)
    return {
        "prompt": row["prompt"],
        "negative": row["negative"],
        "model_id": row["model_id"],
        "params": db.loads(row["params"], {}),
        "refs": [{"asset_id": asset_id, "role": "reference", "name": "上一版结果"}],
    }


@router.post("/upload")
def upload(
    files: list[UploadFile] = File(...),
    project_id: str | None = Query(default=None, max_length=64),
    folder_id: str | None = Query(default=None, max_length=64),
    conn: sqlite3.Connection = Depends(get_conn),
):
    pid, fid = projects_api.validate_target(conn, project_id, folder_id)
    created = []
    written_files: list[str] = []
    try:
        for upload_file in files[:8]:
            data = upload_file.file.read(config.MAX_UPLOAD_BYTES + 1)
            if len(data) > config.MAX_UPLOAD_BYTES:
                raise Conflict(f"{upload_file.filename} 超过 {config.MAX_UPLOAD_BYTES // 1024 // 1024}MB 限制")
            if not data:
                continue
            sniffed = storage.sniff_mime(data)
            ext = Path(upload_file.filename or "").suffix.lower()
            allowed_media = (
                sniffed.startswith(("image/", "video/", "audio/"))
                or ext in storage.AUDIO_MIMES
                or ext in storage.VIDEO_MIMES
            )
            if not allowed_media:
                raise Conflict(f"{upload_file.filename or '上传文件'} 不是受支持的图片、视频或音频格式")
            record = storage.save_upload(upload_file.filename or "upload", data, sniffed if sniffed != "application/octet-stream" else upload_file.content_type)
            for p in (record.get("path"), record.get("thumb_path")):
                if p:
                    written_files.append(p)
            asset_id = db.new_id()
            stamp = datetime.now(UTC).isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO assets
                  (id, kind, path, thumb_path, width, height, duration_ms, bytes, prompt, model_name,
                   origin, meta, root_id, version, project_id, folder_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '上传素材', 'upload', ?, ?, 1, ?, ?, ?)
                """,
                (
                    asset_id,
                    record.get("kind", "image"),
                    record["path"],
                    record.get("thumb_path"),
                    record.get("width"),
                    record.get("height"),
                    record.get("duration_ms"),
                    record.get("bytes"),
                    db.dumps({"filename": upload_file.filename}),
                    asset_id,
                    pid,
                    fid,
                    stamp,
                ),
            )
            created.append(serialize(_asset_or_404(conn, asset_id)))
        if pid and created:
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (db.now(), pid))
        return {"items": created}
    except Exception:
        storage.delete_files(*written_files)
        raise
