"""Usage insights, settings and system info."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends

from .. import config, crypto, db
from ..core import library, llm, storage, tts
from ..errors import Conflict
from .deps import get_conn
from .schemas import LlmTestIn, SettingsIn, TtsTestIn

SECRET_SETTINGS = {"llm_api_key", "tts_api_key"}

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/stats")
def stats(conn: sqlite3.Connection = Depends(get_conn)):
    since = (datetime.now(UTC) - timedelta(days=30)).isoformat(timespec="seconds")
    assets_total = db.scalar(conn, "SELECT COUNT(*) FROM assets") or 0
    by_kind = {
        row["kind"]: row["count"]
        for row in db.rows(conn, "SELECT kind, COUNT(*) AS count FROM assets GROUP BY kind")
    }
    jobs_total = db.scalar(conn, "SELECT COUNT(*) FROM jobs") or 0
    succeeded = db.scalar(conn, "SELECT COUNT(*) FROM jobs WHERE status='succeeded'") or 0
    failed = db.scalar(conn, "SELECT COUNT(*) FROM jobs WHERE status='failed'") or 0
    today = datetime.now(UTC).date().isoformat()
    jobs_today = db.scalar(
        conn, "SELECT COUNT(*) FROM jobs WHERE substr(created_at,1,10) = ?", (today,)
    ) or 0
    spend = db.scalar(conn, "SELECT COALESCE(SUM(price),0) FROM jobs WHERE status='succeeded'") or 0
    spend_30d = db.scalar(
        conn,
        "SELECT COALESCE(SUM(price),0) FROM jobs WHERE status='succeeded' AND created_at >= ?",
        (since,),
    ) or 0
    by_currency_rows = db.rows(
        conn,
        """
        SELECT COALESCE(NULLIF(currency, ''), 'CNY') AS currency,
               COALESCE(SUM(price), 0) AS total,
               COALESCE(SUM(CASE WHEN created_at >= ? THEN price ELSE 0 END), 0) AS last_30d
        FROM jobs
        WHERE status = 'succeeded'
        GROUP BY COALESCE(NULLIF(currency, ''), 'CNY')
        """,
        (since,),
    )
    by_currency = {
        row["currency"]: {
            "total": round(float(row["total"]), 4),
            "last_30d": round(float(row["last_30d"]), 4),
        }
        for row in by_currency_rows
    }
    daily_rows = db.rows(
        conn,
        """
        SELECT substr(created_at,1,10) AS day, COUNT(*) AS jobs,
               SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS ok,
               COALESCE(SUM(CASE WHEN status='succeeded' THEN price ELSE 0 END),0) AS spend
        FROM jobs WHERE created_at >= ? GROUP BY day ORDER BY day
        """,
        ((datetime.now(UTC) - timedelta(days=13)).isoformat(timespec="seconds"),),
    )
    days = {row["day"]: row for row in daily_rows}
    series = []
    for offset in range(13, -1, -1):
        day = (datetime.now(UTC) - timedelta(days=offset)).date().isoformat()
        row = days.get(day, {})
        series.append(
            {
                "day": day,
                "jobs": row.get("jobs", 0),
                "ok": row.get("ok", 0),
                "spend": round(float(row.get("spend", 0)), 4),
            }
        )
    top_models = db.rows(
        conn,
        "SELECT model_name, COUNT(*) AS count FROM assets WHERE model_name <> '' "
        "GROUP BY model_name ORDER BY count DESC LIMIT 6",
    )
    channels = db.rows(
        conn,
        """
        SELECT c.id, c.name, c.protocol,
               (SELECT COUNT(*) FROM channel_keys k WHERE k.channel_id = c.id) AS keys,
               (SELECT COUNT(*) FROM channel_keys k WHERE k.channel_id = c.id AND k.status='ok') AS ok_keys,
               (SELECT COUNT(*) FROM jobs j WHERE j.channel_id = c.id) AS jobs,
               (SELECT COALESCE(SUM(j.price),0) FROM jobs j WHERE j.channel_id = c.id AND j.status='succeeded') AS spend
        FROM channels c ORDER BY jobs DESC
        """,
    )
    return {
        "assets": {"total": assets_total, "by_kind": by_kind,
                   "favorite": db.scalar(conn, "SELECT COUNT(*) FROM assets WHERE favorite=1") or 0},
        "jobs": {
            "total": jobs_total,
            "today": jobs_today,
            "succeeded": succeeded,
            "failed": failed,
            "success_rate": round(succeeded / max(succeeded + failed, 1) * 100, 1),
        },
        "spend": {
            "total": round(float(spend), 4),
            "last_30d": round(float(spend_30d), 4),
            "by_currency": by_currency,
        },
        "series": series,
        "top_models": top_models,
        "channels": channels,
        "disk": storage.disk_usage(),
    }


@router.get("/system")
def system():
    usage = shutil.disk_usage(config.DATA_DIR)
    storage_usage = storage.disk_usage()
    return {
        "name": config.APP_NAME,
        "version": config.APP_VERSION,
        "data_dir": str(config.DATA_DIR),
        "db_path": str(config.DB_PATH),
        "media_dir": str(config.MEDIA_DIR),
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "data_bytes": storage_usage["total"],
        "media_bytes": storage_usage["media"],
        "ffmpeg": storage.media_tool("ffmpeg") or "",
        "host": config.HOST,
        "port": config.PORT,
        "library_roots": [str(path) for path in library.allowed_roots()],
        "workers": {"image": config.IMAGE_WORKERS, "video": config.VIDEO_WORKERS},
    }


def _public_settings(conn: sqlite3.Connection) -> dict[str, str]:
    data = db.settings_all(conn)
    for key in SECRET_SETTINGS:
        raw = (data.get(key) or "").strip()
        if raw:
            try:
                plain = crypto.decrypt(raw)
            except Exception:
                plain = raw
            data[key] = crypto.mask(plain)
            data[f"{key}_configured"] = "1"
        else:
            data[key] = ""
            data[f"{key}_configured"] = "0"
    return data


@router.get("/settings")
def get_settings(conn: sqlite3.Connection = Depends(get_conn)):
    return _public_settings(conn)


@router.put("/settings")
def put_settings(data: SettingsIn, conn: sqlite3.Connection = Depends(get_conn)):
    allowed = set(config.DEFAULT_SETTINGS)
    for key, value in data.values.items():
        if key not in allowed:
            continue
        text = str(value).strip()
        if key in SECRET_SETTINGS:
            if not text:
                db.set_setting(conn, key, "")
            elif "•" not in text:
                db.set_setting(conn, key, crypto.encrypt(text))
            continue
        if key in ("llm_base_url", "tts_base_url"):
            text = text.rstrip("/")
            if text and not text.startswith(("http://", "https://")):
                raise Conflict("服务地址必须以 http:// 或 https:// 开头")
        if key == "tts_provider" and text not in tts.TTS_PROVIDERS:
            raise Conflict("不支持的 TTS 协议")
        db.set_setting(conn, key, text)
    return _public_settings(conn)


@router.post("/settings/llm/test")
async def test_llm_settings(data: LlmTestIn, conn: sqlite3.Connection = Depends(get_conn)):
    return await llm.test_connection(
        conn,
        base_url=data.base_url,
        api_key=data.api_key,
        model=data.model,
    )


@router.post("/settings/tts/test")
async def test_tts_settings(data: TtsTestIn, conn: sqlite3.Connection = Depends(get_conn)):
    return await tts.test_connection(
        conn,
        provider=data.provider,
        base_url=data.base_url,
        api_key=data.api_key,
        model=data.model,
        voice=data.voice,
        text=data.text,
    )

