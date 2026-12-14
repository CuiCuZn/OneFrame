"""Optional local user accounts, scrypt password hashing, sessions and RBAC."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request

from .. import db

SESSION_COOKIE = "oneframe_session"
SESSION_TTL_DAYS = 14

PUBLIC_PATHS = {
    "/api/health",
    "/api/ping",
    "/api/auth/status",
    "/api/auth/setup",
    "/api/auth/login",
    "/api/auth/logout",
}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    parts = stored.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(digest, expected)


def is_auth_enabled(conn: sqlite3.Connection) -> bool:
    row = db.one(conn, "SELECT v FROM settings WHERE k = 'auth_enabled'")
    return bool(row and row["v"] == "1")


def set_auth_enabled(conn: sqlite3.Connection, enabled: bool) -> None:
    db.set_setting(conn, "auth_enabled", "1" if enabled else "0")


def count_active_admins(conn: sqlite3.Connection) -> int:
    return int(
        db.scalar(conn, "SELECT COUNT(*) FROM users WHERE role = 'admin' AND enabled = 1") or 0
    )


def has_admin(conn: sqlite3.Connection) -> bool:
    return count_active_admins(conn) > 0


def serialize_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row.get("display_name") or row["username"],
        "role": row["role"],
        "enabled": bool(row.get("enabled", 1)),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _hash_token(token: str) -> str:
    return "sha256$" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: str) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    stored = _hash_token(token)
    now = datetime.now(UTC)
    expires_at = (now + timedelta(days=SESSION_TTL_DAYS)).isoformat(timespec="seconds")
    conn.execute("DELETE FROM user_sessions WHERE expires_at <= ?", (db.now(),))
    conn.execute(
        "INSERT INTO user_sessions(token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (stored, user_id, expires_at, now.isoformat(timespec="seconds")),
    )
    return token, expires_at


def revoke_session(conn: sqlite3.Connection, token: str | None) -> None:
    if not token:
        return
    conn.execute(
        "DELETE FROM user_sessions WHERE token = ? OR token = ?",
        (_hash_token(token), token),
    )


def extract_token(request: Request) -> str | None:
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie.strip()
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def resolve_user(conn: sqlite3.Connection, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    hashed = _hash_token(token)
    row = db.one(
        conn,
        """
        SELECT u.*, s.token AS session_token, s.expires_at AS session_expires
        FROM user_sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token = ? OR s.token = ?
        """,
        (hashed, token),
    )
    if not row:
        return None
    if not row.get("enabled"):
        return None
    if row["session_expires"] <= db.now():
        conn.execute("DELETE FROM user_sessions WHERE token = ?", (row["session_token"],))
        return None
    return serialize_user(row)


def _is_admin_only_request(method: str, path: str) -> bool:
    if path.startswith("/api/auth/users") or path == "/api/auth/mode":
        return True
    if path == "/api/system":
        return True
    if method != "GET":
        if (
            path.startswith("/api/channels")
            or path.startswith("/api/models")
            or path == "/api/settings"
            or path.startswith("/api/settings/")
            or path in ("/api/library/import", "/api/library/reclassify")
            or path.startswith("/api/library/packs/")
        ):
            return True
    return False


def check_access(
    conn: sqlite3.Connection, request: Request
) -> tuple[dict[str, Any] | None, int | None, str | None, str | None]:
    """Return ``(user, status_code, error_code, error_message)`` for an API request."""

    path = request.url.path
    method = request.method.upper()
    token = extract_token(request)
    user = resolve_user(conn, token)

    if not is_auth_enabled(conn):
        return user, None, None, None

    if path in PUBLIC_PATHS or method == "OPTIONS":
        return user, None, None, None

    if not user:
        return None, 401, "auth_required", "当前服务已开启访问保护，请先登录"

    role = user.get("role")
    if role == "admin":
        return user, None, None, None
    if role == "editor":
        if _is_admin_only_request(method, path):
            return user, 403, "forbidden", "仅管理员可修改渠道、模型、系统设置或成员权限"
        return user, None, None, None
    if role == "viewer":
        if method not in ("GET", "HEAD") or _is_admin_only_request(method, path):
            return user, 403, "forbidden", "只读成员无权执行此操作"
        return user, None, None, None

    return user, 403, "forbidden", "无权访问"
