"""Asset reference indexing and bidirectional lineage queries."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .. import db
from . import library, storage


def normalize_refs(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Normalize reference entries from either snapshot or job-request shapes."""

    refs: list[dict[str, Any]] = []
    for ref in raw or []:
        if not isinstance(ref, dict):
            continue
        source = ref.get("source")
        if source in ("asset", "library") and ref.get("id"):
            refs.append(
                {
                    "source": source,
                    "id": str(ref["id"]),
                    "role": str(ref.get("role") or "reference"),
                    "name": str(ref.get("name") or ""),
                    "variant": str(ref.get("variant") or "base"),
                }
            )
        elif ref.get("asset_id"):
            refs.append(
                {
                    "source": "asset",
                    "id": str(ref["asset_id"]),
                    "role": str(ref.get("role") or "reference"),
                    "name": str(ref.get("name") or ""),
                    "variant": str(ref.get("variant") or "base"),
                }
            )
        elif ref.get("library_id"):
            refs.append(
                {
                    "source": "library",
                    "id": str(ref["library_id"]),
                    "role": str(ref.get("role") or "reference"),
                    "name": str(ref.get("name") or ""),
                    "variant": str(ref.get("variant") or "base"),
                }
            )
    return refs


def record_refs(
    conn: sqlite3.Connection,
    source_asset_id: str,
    refs: list[dict[str, Any]] | None,
    *,
    created_at: str | None = None,
) -> int:
    """Persist structured asset_refs rows for ``source_asset_id`` idempotently."""

    normalized = normalize_refs(refs)
    if not normalized:
        return 0
    stamp = created_at or db.now()
    existing = {
        (row["target_type"], row["target_id"], row["role"], row["variant"])
        for row in db.rows(
            conn,
            "SELECT target_type, target_id, role, variant FROM asset_refs WHERE source_asset_id = ?",
            (source_asset_id,),
        )
    }
    inserted = 0
    for item in normalized:
        target_type = item["source"]
        target_id = item["id"]
        if not target_id or (target_type == "asset" and target_id == source_asset_id):
            continue
        key = (target_type, target_id, item["role"], item["variant"])
        if key in existing:
            continue
        conn.execute(
            """
            INSERT INTO asset_refs
              (source_asset_id, target_type, target_id, role, variant, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (source_asset_id, target_type, target_id, item["role"], item["variant"], stamp),
        )
        existing.add(key)
        inserted += 1
    return inserted


def backfill_refs(conn: sqlite3.Connection) -> int:
    """Populate ``asset_refs`` from existing ``assets.meta.refs_snapshot``."""

    rows = db.rows(conn, "SELECT id, job_id, meta, created_at FROM assets")
    total = 0
    for row in rows:
        meta = db.loads(row.get("meta"), {})
        refs = meta.get("refs_snapshot") or []
        if not refs and row.get("job_id"):
            job = db.one(conn, "SELECT request FROM jobs WHERE id = ?", (row["job_id"],))
            if job:
                refs = db.loads(job.get("request"), {}).get("refs", [])
        if refs:
            total += record_refs(conn, row["id"], refs, created_at=row.get("created_at"))
    return total


def _thumb_url(row: dict[str, Any]) -> str:
    thumb_path = row.get("thumb_path")
    if thumb_path:
        return f"/api/assets/{row['id']}/file?size=thumb&v={str(thumb_path).rsplit('/', 1)[-1]}"
    return f"/api/assets/{row['id']}/file?size=thumb"


def asset_brief(row: dict[str, Any], *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    data = {
        "id": row["id"],
        "kind": row["kind"],
        "prompt": row.get("prompt") or "",
        "model_name": row.get("model_name") or "",
        "origin": row.get("origin") or "generated",
        "tool": row.get("tool") or "",
        "version": int(row.get("version") or 1),
        "adopted": bool(row.get("adopted")),
        "locked": bool(row.get("locked")),
        "favorite": bool(row.get("favorite")),
        "url": f"/api/assets/{row['id']}/file",
        "thumb_url": _thumb_url(row),
        "created_at": row.get("created_at") or "",
    }
    if extra:
        data.update(extra)
    return data


def _resolve_use_item(
    conn: sqlite3.Connection,
    ref: dict[str, Any],
    *,
    asset_map: dict[str, dict[str, Any]] | None = None,
    library_map: dict[str, dict[str, Any]] | None = None,
    lib_roots: list[Path] | None = None,
) -> dict[str, Any]:
    source = ref["source"]
    ref_id = ref["id"]
    variant = ref.get("variant") or "base"
    item: dict[str, Any] = {
        "source": source,
        "id": ref_id,
        "role": ref.get("role") or "reference",
        "variant": variant,
        "name": ref.get("name") or "",
        "url": "",
        "thumb_url": "",
        "missing": True,
        "kind": "image",
        "adopted": False,
    }
    if source == "asset":
        target = (
            asset_map.get(ref_id)
            if asset_map is not None
            else db.one(conn, "SELECT * FROM assets WHERE id = ?", (ref_id,))
        )
        if target:
            path = storage.resolve_media(target["path"])
            item.update(
                {
                    "name": item["name"] or target.get("prompt") or target.get("model_name") or "作品参考",
                    "kind": target["kind"],
                    "adopted": bool(target.get("adopted")),
                    "url": f"/api/assets/{ref_id}/file",
                    "thumb_url": _thumb_url(target),
                    "missing": not bool(path),
                }
            )
    else:
        target = (
            library_map.get(ref_id)
            if library_map is not None
            else db.one(conn, "SELECT * FROM library_items WHERE id = ?", (ref_id,))
        )
        if target:
            path_value = (
                target.get("depth_path")
                if variant == "depth" and target.get("depth_path")
                else target.get("image_path")
            )
            path = library.resolve_item_path(path_value, roots=lib_roots, conn=conn)
            allowed = bool(path)
            query = "?variant=depth" if variant == "depth" else ""
            thumb = f"/api/library/{ref_id}/file{query}{'&' if query else '?'}size=thumb"
            item.update(
                {
                    "name": item["name"] or target.get("title") or "参考库素材",
                    "url": f"/api/library/{ref_id}/file{query}",
                    "thumb_url": thumb,
                    "missing": not allowed,
                }
            )
    return item


def build_lineage(conn: sqlite3.Connection, row: dict[str, Any]) -> dict[str, Any]:
    """Assemble forward refs, reverse references, parent/children and library adoption link."""

    asset_id = row["id"]

    # 1. Forward references (uses): prefer indexed asset_refs, fallback to meta.refs_snapshot.
    indexed_uses = db.rows(
        conn,
        """
        SELECT target_type AS source, target_id AS id, role, variant
        FROM asset_refs
        WHERE source_asset_id = ?
        ORDER BY id
        """,
        (asset_id,),
    )
    meta = db.loads(row.get("meta"), {})
    snapshot_names: dict[tuple[str, str, str], str] = {}
    for snap in normalize_refs(meta.get("refs_snapshot")):
        snapshot_names[(snap["source"], snap["id"], snap["role"])] = snap["name"]
    if indexed_uses:
        raw_uses = [
            {
                **entry,
                "name": snapshot_names.get((entry["source"], entry["id"], entry["role"]), ""),
            }
            for entry in indexed_uses
        ]
    else:
        refs = meta.get("refs_snapshot") or []
        if not refs and row.get("job_id"):
            job = db.one(conn, "SELECT request FROM jobs WHERE id = ?", (row["job_id"],))
            if job:
                refs = db.loads(job.get("request"), {}).get("refs", [])
        raw_uses = normalize_refs(refs)

    # Batch-fetch referenced assets & library_items to avoid N+1 queries.
    asset_ids = list({ref["id"] for ref in raw_uses if ref["source"] == "asset"})
    library_ids = list({ref["id"] for ref in raw_uses if ref["source"] != "asset"})
    asset_map: dict[str, dict[str, Any]] = {}
    if asset_ids:
        marks = ",".join("?" for _ in asset_ids)
        for arow in db.rows(conn, f"SELECT * FROM assets WHERE id IN ({marks})", asset_ids):
            asset_map[arow["id"]] = arow
    library_map: dict[str, dict[str, Any]] = {}
    lib_roots: list[Path] | None = None
    if library_ids:
        marks = ",".join("?" for _ in library_ids)
        for lrow in db.rows(conn, f"SELECT * FROM library_items WHERE id IN ({marks})", library_ids):
            library_map[lrow["id"]] = lrow
        lib_roots = [r.resolve() for r in library.allowed_roots(conn=conn)]

    uses = [
        _resolve_use_item(
            conn,
            ref,
            asset_map=asset_map,
            library_map=library_map,
            lib_roots=lib_roots,
        )
        for ref in raw_uses
    ]

    # 2. Library item link (if this asset was saved into reference library "我的作品").
    lib_row = db.one(
        conn,
        "SELECT id FROM library_items WHERE source = 'asset' AND external_id = ?",
        (asset_id,),
    )
    library_item_id = lib_row["id"] if lib_row else None

    # 3. Reverse references (used_by): other assets that referenced this asset directly
    #    or via its adopted library_items entry.
    used_by_rows = db.rows(
        conn,
        """
        SELECT a.*, r.role AS ref_role, r.variant AS ref_variant
        FROM asset_refs r
        JOIN assets a ON a.id = r.source_asset_id
        WHERE r.source_asset_id != ?
          AND (
            (r.target_type = 'asset' AND r.target_id = ?)
            OR (? IS NOT NULL AND r.target_type = 'library' AND r.target_id = ?)
          )
        ORDER BY a.created_at DESC
        """,
        (asset_id, asset_id, library_item_id, library_item_id),
    )
    seen_used_by: set[str] = set()
    used_by: list[dict[str, Any]] = []
    for item in used_by_rows:
        if item["id"] in seen_used_by:
            continue
        seen_used_by.add(item["id"])
        used_by.append(
            asset_brief(
                item,
                extra={
                    "role": item.get("ref_role") or "reference",
                    "variant": item.get("ref_variant") or "base",
                },
            )
        )

    # 4. Direct parent & derived children (split / upscale / trim / frame / tool derivatives).
    parent = None
    if row.get("parent_id"):
        parent_row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (row["parent_id"],))
        if parent_row:
            parent = asset_brief(parent_row)

    child_rows = db.rows(
        conn,
        "SELECT * FROM assets WHERE parent_id = ? AND id != ? ORDER BY created_at DESC",
        (asset_id, asset_id),
    )
    children = [asset_brief(item) for item in child_rows]

    return {
        "asset_id": asset_id,
        "adopted": bool(row.get("adopted")),
        "library_item_id": library_item_id,
        "parent": parent,
        "uses": uses,
        "used_by": used_by,
        "children": children,
        "used_by_count": len(used_by),
    }
