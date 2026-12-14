"""Channel + key management endpoints."""

from __future__ import annotations

import sqlite3

import httpx
from fastapi import APIRouter, Depends, Request

from .. import config, crypto, db
from ..core import auth as auth_core, net
from ..errors import Conflict, NotFound
from ..providers import PROTOCOL_DOCS, catalog as protocol_catalog, get_preset
from . import models as models_api
from .deps import get_conn
from .schemas import ChannelIn, KeyIn, PresetChannelIn

router = APIRouter(prefix="/api/channels", tags=["channels"])


def serialize_key(row: dict) -> dict:
    secret = crypto.decrypt(row["secret"])
    return {
        "id": row["id"],
        "label": row["label"],
        "masked": crypto.mask(secret),
        "enabled": bool(row["enabled"]),
        "status": row["status"],
        "cooldown_until": row["cooldown_until"],
        "fail_count": row["fail_count"],
        "ok_count": row["ok_count"],
        "last_used_at": row["last_used_at"],
        "last_error": row["last_error"],
        "created_at": row["created_at"],
    }


def serialize_channel(conn: sqlite3.Connection, row: dict, with_keys: bool = True) -> dict:
    keys = db.rows(
        conn,
        "SELECT * FROM channel_keys WHERE channel_id = ? ORDER BY created_at",
        (row["id"],),
    )
    models = db.scalar(conn, "SELECT COUNT(*) FROM models WHERE channel_id = ?", (row["id"],))
    data = {
        "id": row["id"],
        "name": row["name"],
        "protocol": row["protocol"],
        "protocol_label": PROTOCOL_DOCS.get(row["protocol"], {}).get("label")
        or next((p["label"] for p in protocol_catalog() if p["id"] == row["protocol"]), row["protocol"]),
        "base_url": row["base_url"],
        "headers": db.loads(row["headers"], {}),
        "note": row["note"],
        "enabled": bool(row["enabled"]),
        "max_concurrency": row.get("max_concurrency"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "key_count": len(keys),
        "healthy_keys": sum(1 for key in keys if key["enabled"] and key["status"] == "ok"),
        "keys": [serialize_key(key) for key in keys] if with_keys else [],
        "models_count": int(models or 0),
    }
    return data


def _channel_or_404(conn: sqlite3.Connection, channel_id: str) -> dict:
    row = db.one(conn, "SELECT * FROM channels WHERE id = ?", (channel_id,))
    if not row:
        raise NotFound("渠道不存在")
    return row


@router.get("")
def list_channels(request: Request, conn: sqlite3.Connection = Depends(get_conn)):
    rows = db.rows(conn, "SELECT * FROM channels ORDER BY created_at")
    items = [serialize_channel(conn, row) for row in rows]
    user = getattr(request.state, "user", None)
    is_non_admin = auth_core.is_auth_enabled(conn) and (not isinstance(user, dict) or user.get("role") != "admin")
    if is_non_admin:
        for item in items:
            item["headers"] = {}
            item["keys"] = []
    return items


@router.post("")
def create_channel(data: ChannelIn, conn: sqlite3.Connection = Depends(get_conn)):
    known = {item["id"] for item in protocol_catalog()}
    if data.protocol not in known:
        raise Conflict("未知协议")
    channel_id = db.new_id()
    stamp = db.now()
    conn.execute(
        "INSERT INTO channels(id, name, protocol, base_url, headers, enabled, note, max_concurrency, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            channel_id,
            data.name.strip(),
            data.protocol,
            data.base_url,
            db.dumps(data.headers),
            int(data.enabled),
            data.note,
            data.max_concurrency,
            stamp,
            stamp,
        ),
    )
    for key in data.keys:
        _add_key(conn, channel_id, key)
    return serialize_channel(conn, _channel_or_404(conn, channel_id))


@router.post("/preset")
def create_from_preset(data: PresetChannelIn, conn: sqlite3.Connection = Depends(get_conn)):
    preset = get_preset(data.preset_id)
    if not preset:
        raise NotFound("厂商预设不存在")
    protocol = str(preset["protocol"])
    known = {item["id"] for item in protocol_catalog()}
    if protocol not in known:
        raise Conflict("预设协议不受支持")
    name = (data.name or preset["name"]).strip()
    if not name:
        raise Conflict("渠道名称不能为空")
    base_url = (data.base_url or preset.get("base_url") or "").strip().rstrip("/")
    headers = {**(preset.get("headers") or {}), **(data.headers or {})}
    stamp = db.now()
    channel_id = db.new_id()
    max_concurrency = (
        data.max_concurrency
        if data.max_concurrency is not None
        else preset.get("max_concurrency")
    )
    conn.execute(
        "INSERT INTO channels(id, name, protocol, base_url, headers, enabled, note, max_concurrency, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            channel_id,
            name,
            protocol,
            base_url,
            db.dumps(headers),
            int(data.enabled),
            data.note or preset.get("summary", ""),
            max_concurrency,
            stamp,
            stamp,
        ),
    )
    for key in data.keys:
        _add_key(conn, channel_id, key)

    preset_models = preset.get("models") or []
    if data.model_keys is None:
        selected = [m for m in preset_models if m.get("default_selected")]
    else:
        wanted = set(data.model_keys)
        selected = [m for m in preset_models if m.get("key") in wanted]

    created_models = []
    for item in selected:
        model_id = db.new_id()
        conn.execute(
            """
            INSERT INTO models
              (id, name, modality, channel_id, upstream_model, description, enabled,
               caps, params, price, overrides, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                model_id,
                str(item["name"]).strip(),
                item["modality"],
                channel_id,
                str(item["upstream_model"]).strip(),
                item.get("description", ""),
                db.dumps(item.get("caps") or {}),
                db.dumps(item.get("params") or {}),
                db.dumps(item.get("price") or {"mode": "unconfigured", "amount": 0, "currency": "CNY"}),
                db.dumps(item.get("overrides") or {}),
                stamp,
                stamp,
            ),
        )
        row = db.one(conn, "SELECT * FROM models WHERE id = ?", (model_id,))
        if row:
            created_models.append(models_api.serialize(conn, row))

    channel = serialize_channel(conn, _channel_or_404(conn, channel_id))
    return {
        "channel": channel,
        "models": created_models,
        "created_models": len(created_models),
    }


@router.put("/{channel_id}")
def update_channel(
    channel_id: str, data: ChannelIn, conn: sqlite3.Connection = Depends(get_conn)
):
    _channel_or_404(conn, channel_id)
    known = {item["id"] for item in protocol_catalog()} | {"mock"}
    if data.protocol not in known:
        raise Conflict(f"不支持的接入协议：{data.protocol}")
    if not data.name.strip():
        raise Conflict("渠道名称不能为空")
    conn.execute(
        "UPDATE channels SET name=?, protocol=?, base_url=?, headers=?, enabled=?, note=?, max_concurrency=?, updated_at=? WHERE id=?",
        (
            data.name.strip(),
            data.protocol,
            data.base_url,
            db.dumps(data.headers),
            int(data.enabled),
            data.note,
            data.max_concurrency,
            db.now(),
            channel_id,
        ),
    )
    return serialize_channel(conn, _channel_or_404(conn, channel_id))


@router.delete("/{channel_id}")
def delete_channel(channel_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _channel_or_404(conn, channel_id)
    active = int(
        db.scalar(
            conn,
            "SELECT COUNT(*) FROM jobs WHERE channel_id = ? AND status IN ('queued', 'submitting', 'running', 'downloading')",
            (channel_id,),
        )
        or 0
    )
    if active > 0:
        raise Conflict("该渠道下仍有进行中的任务，请等待完成或取消后再删除")
    model_ids = [
        row["id"] for row in db.rows(conn, "SELECT id FROM models WHERE channel_id = ?", (channel_id,))
    ]
    if model_ids:
        for setting_key in ("default_image_model", "default_video_model"):
            cur = db.scalar(conn, "SELECT v FROM settings WHERE k = ?", (setting_key,))
            if cur in model_ids:
                db.set_setting(conn, setting_key, "")
    conn.execute("DELETE FROM models WHERE channel_id = ?", (channel_id,))
    conn.execute("DELETE FROM channels WHERE id = ?", (channel_id,))
    return {"ok": True}


def _add_key(conn: sqlite3.Connection, channel_id: str, data: KeyIn) -> str:
    key_id = db.new_id()
    conn.execute(
        "INSERT INTO channel_keys(id, channel_id, label, secret, enabled, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            key_id,
            channel_id,
            data.label or f"密钥 {conn.execute('SELECT COUNT(*) FROM channel_keys WHERE channel_id=?', (channel_id,)).fetchone()[0] + 1}",
            crypto.encrypt(data.secret.strip()),
            int(data.enabled),
            db.now(),
        ),
    )
    return key_id


@router.post("/{channel_id}/keys")
def add_key(channel_id: str, data: KeyIn, conn: sqlite3.Connection = Depends(get_conn)):
    _channel_or_404(conn, channel_id)
    key_id = _add_key(conn, channel_id, data)
    row = db.one(conn, "SELECT * FROM channel_keys WHERE id = ?", (key_id,))
    return serialize_key(row)


@router.put("/{channel_id}/keys/{key_id}")
def update_key(
    channel_id: str, key_id: str, data: KeyIn, conn: sqlite3.Connection = Depends(get_conn)
):
    row = db.one(
        conn, "SELECT * FROM channel_keys WHERE id = ? AND channel_id = ?", (key_id, channel_id)
    )
    if not row:
        raise NotFound("密钥不存在")
    if data.secret.startswith("•") or not data.secret.strip():
        conn.execute(
            "UPDATE channel_keys SET label=?, enabled=? WHERE id=?",
            (data.label, int(data.enabled), key_id),
        )
    else:
        conn.execute(
            "UPDATE channel_keys SET label=?, secret=?, enabled=?, status='untested', "
            "cooldown_until=NULL, last_error=NULL WHERE id=?",
            (data.label, crypto.encrypt(data.secret.strip()), int(data.enabled), key_id),
        )
    return serialize_key(db.one(conn, "SELECT * FROM channel_keys WHERE id = ?", (key_id,)))


@router.delete("/{channel_id}/keys/{key_id}")
def delete_key(channel_id: str, key_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    conn.execute(
        "DELETE FROM channel_keys WHERE id = ? AND channel_id = ?", (key_id, channel_id)
    )
    return {"ok": True}


@router.post("/{channel_id}/keys/{key_id}/reset")
def reset_key(channel_id: str, key_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    row = db.one(
        conn, "SELECT id FROM channel_keys WHERE id = ? AND channel_id = ?", (key_id, channel_id)
    )
    if not row:
        raise NotFound("密钥不存在")
    conn.execute(
        "UPDATE channel_keys SET status='untested', cooldown_until=NULL, fail_count=0, last_error=NULL "
        "WHERE id=? AND channel_id=?",
        (key_id, channel_id),
    )
    return serialize_key(
        db.one(conn, "SELECT * FROM channel_keys WHERE id = ? AND channel_id = ?", (key_id, channel_id))
    )


async def _probe_comfyui(base: str, headers: dict[str, str], secret: str) -> dict:
    req_headers = dict(headers)
    if secret:
        req_headers.setdefault("Authorization", f"Bearer {secret}")
    stats_url = f"{base}/system_stats"
    try:
        stats_url = await net.validate_url_async(
            stats_url,
            allow_private=config.ALLOW_LOCAL_UPSTREAMS,
            error_cls=Conflict,
            label="服务地址",
        )
    except Conflict as exc:
        return {"ok": False, "models": [], "message": exc.message}

    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
            resp = await client.get(stats_url, headers=req_headers)
            if resp.status_code >= 400:
                text = (resp.text or "")[:200]
                return {"ok": False, "models": [], "message": f"HTTP {resp.status_code}：{text}"}
            try:
                stats = resp.json()
            except ValueError:
                return {"ok": False, "models": [], "message": "目标地址返回的不是 ComfyUI JSON 响应"}
            if not isinstance(stats, dict) or ("system" not in stats and "devices" not in stats):
                return {"ok": False, "models": [], "message": "目标地址似乎不是原版 ComfyUI 服务（缺少 system_stats 字段）"}

            models: list[str] = []
            seen: set[str] = set()
            for node_name, input_field in (
                ("UNETLoader", "unet_name"),
                ("UnetLoaderGGUF", "unet_name"),
                ("CheckpointLoaderSimple", "ckpt_name"),
            ):
                try:
                    info_resp = await client.get(
                        f"{base}/object_info/{node_name}", headers=req_headers, timeout=8
                    )
                    if info_resp.status_code != 200:
                        continue
                    info_json = info_resp.json()
                    node_info = info_json.get(node_name) if isinstance(info_json, dict) else None
                    required = ((node_info or {}).get("input") or {}).get("required") or {}
                    field_spec = required.get(input_field)
                    choices = field_spec[0] if isinstance(field_spec, list) and field_spec else []
                    if isinstance(choices, list):
                        for item in choices:
                            if isinstance(item, str) and item and item not in seen:
                                seen.add(item)
                                models.append(item)
                except Exception:
                    continue
    except httpx.HTTPError as exc:
        return {"ok": False, "models": [], "message": f"连接 ComfyUI 失败：{type(exc).__name__}"}

    system_info = stats.get("system") if isinstance(stats.get("system"), dict) else {}
    devices = stats.get("devices") if isinstance(stats.get("devices"), list) else []
    version = str(system_info.get("comfyui_version") or "").strip()
    parts: list[str] = [f"ComfyUI {version}" if version else "ComfyUI 已连接"]
    if devices and isinstance(devices[0], dict):
        dev = devices[0]
        dev_name = str(dev.get("name") or dev.get("type") or "").split(":")[0].strip()
        vram_total = dev.get("vram_total")
        vram_free = dev.get("vram_free")
        if isinstance(vram_total, (int, float)) and vram_total > 0:
            total_gb = vram_total / (1024 ** 3)
            if isinstance(vram_free, (int, float)) and vram_free >= 0:
                free_gb = vram_free / (1024 ** 3)
                parts.append(f"{dev_name or 'GPU'}（显存 {free_gb:.1f}/{total_gb:.1f} GB 可用）")
            else:
                parts.append(f"{dev_name or 'GPU'}（{total_gb:.1f} GB）")
        elif dev_name:
            parts.append(dev_name)
    if models:
        parts.append(f"发现 {len(models)} 个本地模型")
    return {
        "ok": True,
        "models": models,
        "message": " · ".join(parts),
        "system": system_info,
        "devices": devices,
    }


async def _probe(row: dict, secret: str) -> dict:
    if row["protocol"] == "mock":
        return {"ok": True, "models": ["mock-image", "mock-video"], "message": "离线演示渠道无需连接"}
    base = row["base_url"].rstrip("/")
    if not base:
        return {"ok": False, "models": [], "message": "请先填写服务地址"}
    headers = db.loads(row["headers"], {})
    if row["protocol"] == "comfyui":
        return await _probe_comfyui(base, headers, secret)
    if row["protocol"].startswith("gemini"):
        headers["x-goog-api-key"] = secret
        url = f"{base}/models"
    else:
        headers["Authorization"] = f"Bearer {secret}"
        url = f"{base}/models"
    try:
        url = await net.validate_url_async(
            url,
            allow_private=config.ALLOW_LOCAL_UPSTREAMS,
            error_cls=Conflict,
            label="服务地址",
        )
    except Conflict as exc:
        return {"ok": False, "models": [], "message": exc.message}
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            resp = await client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        return {"ok": False, "models": [], "message": f"连接失败：{type(exc).__name__}"}
    if resp.status_code >= 400:
        text = (resp.text or "")[:200]
        return {"ok": False, "models": [], "message": f"HTTP {resp.status_code}：{text}"}
    try:
        payload = resp.json()
    except ValueError:
        return {"ok": True, "models": [], "message": "地址可访问，但返回的不是模型列表"}
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("data") or payload.get("models") or []
    else:
        items = []
    models = []
    for item in items:
        if isinstance(item, str):
            models.append(item)
        elif isinstance(item, dict):
            name = str(item.get("id") or item.get("name") or "")
            if name:
                models.append(name.removeprefix("models/"))
    return {"ok": True, "models": models, "message": f"连接成功，读到 {len(models)} 个模型"}


@router.post("/{channel_id}/test")
async def test_channel(
    channel_id: str,
    key_id: str | None = None,
):
    with db.connect() as conn:
        row = _channel_or_404(conn, channel_id)
        keys = db.rows(conn, "SELECT * FROM channel_keys WHERE channel_id = ? AND enabled = 1", (channel_id,))
        if key_id:
            keys = [key for key in keys if key["id"] == key_id]
        if not keys and row["protocol"] not in ("mock", "comfyui"):
            raise Conflict("该渠道还没有启用中的密钥")
        secret = crypto.decrypt(keys[0]["secret"]) if keys else ""
        chosen_key_id = keys[0]["id"] if keys else None
    result = await _probe(row, secret)
    if chosen_key_id:
        with db.connect() as conn:
            conn.execute(
                "UPDATE channel_keys SET status=?, last_error=? WHERE id=?",
                ("ok" if result["ok"] else "error", None if result["ok"] else result["message"][:300], chosen_key_id),
            )
    return result


@router.post("/{channel_id}/discover")
async def discover_models(channel_id: str):
    with db.connect() as conn:
        row = _channel_or_404(conn, channel_id)
        key = db.one(conn, "SELECT * FROM channel_keys WHERE channel_id=? AND enabled=1", (channel_id,))
        secret = crypto.decrypt(key["secret"]) if key else ""
    result = await _probe(row, secret)
    return {"models": result["models"], "message": result["message"], "ok": result["ok"]}
