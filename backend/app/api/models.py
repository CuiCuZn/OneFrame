"""Creative models: every (vendor, upstream model) pair is its own entry."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from .. import db
from ..core import router as routing
from ..errors import Conflict, NotFound
from ..providers import get_adapter
from .deps import get_conn
from .schemas import ModelIn

router = APIRouter(prefix="/api/models", tags=["models"])


def _format_model(model: dict, available: bool, reason: str) -> dict:
    params = db.loads(model["params"], {}) if isinstance(model["params"], str) else dict(model["params"])
    params.pop("size", None)
    if model.get("modality") == "image":
        params.pop("aspect_ratio", None)
        params.pop("resolution", None)
    return {
        "id": model["id"],
        "name": model["name"],
        "modality": model["modality"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name") or "",
        "protocol": model.get("protocol") or "",
        "upstream_model": model["upstream_model"],
        "description": model["description"],
        "enabled": bool(model["enabled"]),
        "caps": db.loads(model["caps"], {}) if isinstance(model["caps"], str) else model["caps"],
        "params": params,
        "price": db.loads(model["price"], {}) if isinstance(model["price"], str) else model["price"],
        "overrides": db.loads(model["overrides"], {}) if isinstance(model["overrides"], str) else model["overrides"],
        "available": available,
        "reason": reason,
        "created_at": model["created_at"],
        "updated_at": model["updated_at"],
    }


def serialize(conn: sqlite3.Connection, row: dict) -> dict:
    model = routing.load_model(conn, row["id"])
    return _format_model(model, model["available"], model["reason"])


def _availability_from_counts(row: dict, key_counts: dict[str, tuple[int, int]]) -> tuple[bool, str]:
    if not row.get("enabled"):
        return False, "模型已停用"
    if not row.get("channel_id") or not row.get("channel_name"):
        return False, "未绑定服务渠道"
    if not row.get("channel_enabled"):
        return False, "渠道已停用"
    try:
        adapter = get_adapter(row["protocol"]) if row.get("protocol") else None
    except KeyError:
        adapter = None
    if not adapter:
        return False, "未知协议"
    if row["modality"] not in adapter.modalities:
        return False, "协议不支持该类型"
    if row.get("protocol") != "mock" and not row.get("base_url"):
        return False, "缺少服务地址"
    if routing.needs_key(row):
        enabled_keys, ready_keys = key_counts.get(row["channel_id"], (0, 0))
        if not enabled_keys:
            return False, "没有可用密钥"
        if not ready_keys:
            return False, "密钥全部冷却中"
    return True, ""


def serialize_models_batch(conn: sqlite3.Connection, model_rows: list[dict]) -> list[dict]:
    if not model_rows:
        return []
    channel_ids = list({row["channel_id"] for row in model_rows if row.get("channel_id")})
    key_counts: dict[str, tuple[int, int]] = {}
    if channel_ids:
        marks = ",".join("?" for _ in channel_ids)
        stamp = routing.now_iso()
        for item in db.rows(
            conn,
            f"""
            SELECT channel_id,
                   COUNT(*) AS enabled_keys,
                   SUM(CASE WHEN cooldown_until IS NULL OR cooldown_until <= ? THEN 1 ELSE 0 END) AS ready_keys
            FROM channel_keys
            WHERE enabled = 1 AND channel_id IN ({marks})
            GROUP BY channel_id
            """,
            [stamp, *channel_ids],
        ):
            key_counts[item["channel_id"]] = (
                int(item["enabled_keys"] or 0),
                int(item["ready_keys"] or 0),
            )
    return [
        _format_model(row, *_availability_from_counts(row, key_counts))
        for row in model_rows
    ]


def _get(conn: sqlite3.Connection, model_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM models WHERE id = ?", (model_id,))
    if not row:
        raise NotFound("模型不存在")
    return row


def _normalized_params(data: ModelIn) -> dict:
    params = dict(data.params)
    params.pop("size", None)
    if data.modality == "image":
        params.pop("aspect_ratio", None)
        params.pop("resolution", None)
    return params


def _validate(conn: sqlite3.Connection, data: ModelIn) -> None:
    channel = db.one(conn, "SELECT * FROM channels WHERE id = ?", (data.channel_id,))
    if not channel:
        raise NotFound("所选服务渠道不存在")
    try:
        adapter = get_adapter(channel["protocol"])
    except KeyError:
        raise Conflict("渠道协议未知") from None
    if data.modality not in adapter.modalities:
        raise Conflict(f"{adapter.label} 不支持{data.modality}类型")
    if data.caps.max_refs and not adapter.supports_reference:
        raise Conflict(f"{adapter.label} 不支持参考图，请把参考图上限设为 0")


@router.get("")
def list_models(conn: sqlite3.Connection = Depends(get_conn)):
    rows = db.rows(
        conn,
        f"SELECT {routing.CHANNEL_FIELDS} FROM models m "
        "LEFT JOIN channels c ON c.id = m.channel_id "
        "ORDER BY (c.created_at IS NULL), c.created_at, m.channel_id, m.created_at",
    )
    return serialize_models_batch(conn, rows)


@router.get("/{model_id}")
def get_model(model_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    return serialize(conn, _get(conn, model_id))


@router.post("")
def create_model(data: ModelIn, conn: sqlite3.Connection = Depends(get_conn)):
    _validate(conn, data)
    model_id = db.new_id()
    stamp = db.now()
    conn.execute(
        "INSERT INTO models(id, name, modality, channel_id, upstream_model, description, enabled, "
        "caps, params, price, overrides, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            model_id,
            data.name.strip(),
            data.modality,
            data.channel_id,
            data.upstream_model.strip(),
            data.description,
            int(data.enabled),
            db.dumps(data.caps.model_dump()),
            db.dumps(_normalized_params(data)),
            db.dumps(data.price.model_dump()),
            db.dumps(data.overrides),
            stamp,
            stamp,
        ),
    )
    return serialize(conn, _get(conn, model_id))


@router.put("/{model_id}")
def update_model(model_id: str, data: ModelIn, conn: sqlite3.Connection = Depends(get_conn)):
    _get(conn, model_id)
    _validate(conn, data)
    conn.execute(
        "UPDATE models SET name=?, modality=?, channel_id=?, upstream_model=?, description=?, "
        "enabled=?, caps=?, params=?, price=?, overrides=?, updated_at=? WHERE id=?",
        (
            data.name.strip(),
            data.modality,
            data.channel_id,
            data.upstream_model.strip(),
            data.description,
            int(data.enabled),
            db.dumps(data.caps.model_dump()),
            db.dumps(_normalized_params(data)),
            db.dumps(data.price.model_dump()),
            db.dumps(data.overrides),
            db.now(),
            model_id,
        ),
    )
    return serialize(conn, _get(conn, model_id))


@router.delete("/{model_id}")
def delete_model(model_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _get(conn, model_id)
    active = int(
        db.scalar(
            conn,
            "SELECT COUNT(*) FROM jobs WHERE model_id = ? AND status IN ('queued', 'submitting', 'running', 'downloading')",
            (model_id,),
        )
        or 0
    )
    if active > 0:
        raise Conflict("该模型仍有进行中的任务，请等待完成或取消后再删除")
    for setting_key in ("default_image_model", "default_video_model"):
        cur = db.scalar(conn, "SELECT v FROM settings WHERE k = ?", (setting_key,))
        if cur == model_id:
            db.set_setting(conn, setting_key, "")
    conn.execute("DELETE FROM models WHERE id = ?", (model_id,))
    return {"ok": True}
