"""Local authentication, access-protection toggle and member management."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request, Response

from .. import db
from ..core import auth as auth_core
from ..errors import AppError, Conflict, NotFound
from .deps import get_conn
from .schemas import AuthLoginIn, AuthModeIn, AuthSetupIn, UserCreateIn, UserPatchIn

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=auth_core.SESSION_COOKIE,
        value=token,
        max_age=auth_core.SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        path="/",
    )


def _require_admin_if_enabled(request: Request, conn: sqlite3.Connection) -> dict | None:
    user = auth_core.resolve_user(conn, auth_core.extract_token(request))
    if auth_core.is_auth_enabled(conn):
        if not user:
            raise AppError("请先登录管理员账号", status_code=401, code="auth_required")
        if user["role"] != "admin":
            raise AppError("仅管理员可执行此操作", status_code=403, code="forbidden")
    return user


@router.get("/status")
def auth_status(request: Request, conn: sqlite3.Connection = Depends(get_conn)):
    user = auth_core.resolve_user(conn, auth_core.extract_token(request))
    return {
        "auth_enabled": auth_core.is_auth_enabled(conn),
        "has_admin": auth_core.has_admin(conn),
        "user": user,
    }


@router.post("/setup")
def setup_admin(
    data: AuthSetupIn,
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
):
    conn.execute("BEGIN IMMEDIATE")
    if auth_core.has_admin(conn):
        # Once an admin exists, only a logged-in admin (or unprotected local mode) may call setup.
        if auth_core.is_auth_enabled(conn):
            _require_admin_if_enabled(request, conn)
        else:
            raise Conflict("已存在管理员账号，请直接开启访问保护或登录管理")

    username = data.username.strip().lower()
    if len(username) < 2:
        raise Conflict("用户名至少需要 2 个有效字符")
    if db.one(conn, "SELECT id FROM users WHERE username = ?", (username,)):
        raise Conflict("该用户名已存在")

    user_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, password_hash, enabled, created_at, updated_at)
        VALUES (?, ?, ?, 'admin', ?, 1, ?, ?)
        """,
        (
            user_id,
            username,
            data.display_name.strip() or username,
            auth_core.hash_password(data.password),
            stamp,
            stamp,
        ),
    )
    auth_core.set_auth_enabled(conn, True)
    token, _ = auth_core.create_session(conn, user_id)
    _set_cookie(response, token)
    user = auth_core.serialize_user(db.one(conn, "SELECT * FROM users WHERE id = ?", (user_id,)))
    return {
        "auth_enabled": True,
        "has_admin": True,
        "user": user,
        "token": token,
    }


@router.post("/login")
def login(
    data: AuthLoginIn,
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
):
    username = data.username.strip().lower()
    row = db.one(conn, "SELECT * FROM users WHERE username = ?", (username,))
    if not row or not row.get("enabled") or not auth_core.verify_password(data.password, row["password_hash"]):
        raise AppError("用户名或密码错误", status_code=401, code="invalid_credentials")
    token, _ = auth_core.create_session(conn, row["id"])
    _set_cookie(response, token)
    return {
        "user": auth_core.serialize_user(row),
        "token": token,
    }


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
):
    auth_core.revoke_session(conn, auth_core.extract_token(request))
    response.delete_cookie(auth_core.SESSION_COOKIE, path="/")
    return {"ok": True}


@router.put("/mode")
def set_auth_mode(
    data: AuthModeIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _require_admin_if_enabled(request, conn)
    if data.enabled and not auth_core.has_admin(conn):
        raise Conflict("开启访问保护前请先创建至少一个管理员账号")
    auth_core.set_auth_enabled(conn, data.enabled)
    return {
        "auth_enabled": auth_core.is_auth_enabled(conn),
        "has_admin": auth_core.has_admin(conn),
    }


@router.get("/users")
def list_users(request: Request, conn: sqlite3.Connection = Depends(get_conn)):
    _require_admin_if_enabled(request, conn)
    rows = db.rows(conn, "SELECT * FROM users ORDER BY created_at")
    return {"items": [auth_core.serialize_user(row) for row in rows]}


@router.post("/users")
def create_user(
    data: UserCreateIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _require_admin_if_enabled(request, conn)
    username = data.username.strip().lower()
    if db.one(conn, "SELECT id FROM users WHERE username = ?", (username,)):
        raise Conflict("用户名已存在")
    user_id = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO users (id, username, display_name, role, password_hash, enabled, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (
            user_id,
            username,
            data.display_name.strip() or username,
            data.role,
            auth_core.hash_password(data.password),
            stamp,
            stamp,
        ),
    )
    return auth_core.serialize_user(db.one(conn, "SELECT * FROM users WHERE id = ?", (user_id,)))


@router.patch("/users/{user_id}")
def patch_user(
    user_id: str,
    data: UserPatchIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _require_admin_if_enabled(request, conn)
    row = db.one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    if not row:
        raise NotFound("成员不存在")

    next_role = data.role if data.role is not None else row["role"]
    next_enabled = int(data.enabled) if data.enabled is not None else int(row["enabled"])
    if row["role"] == "admin" and row["enabled"] and (next_role != "admin" or not next_enabled):
        if auth_core.count_active_admins(conn) <= 1:
            raise Conflict("不能停用或降级最后一个可用管理员")

    updates = ["role = ?", "enabled = ?", "updated_at = ?"]
    args: list = [next_role, next_enabled, db.now()]
    if data.display_name is not None:
        updates.append("display_name = ?")
        args.append(data.display_name.strip() or row["username"])
    if data.password is not None:
        updates.append("password_hash = ?")
        args.append(auth_core.hash_password(data.password))
    args.append(user_id)
    conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", args)
    if not next_enabled or data.password is not None:
        conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
    return auth_core.serialize_user(db.one(conn, "SELECT * FROM users WHERE id = ?", (user_id,)))


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _require_admin_if_enabled(request, conn)
    row = db.one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))
    if not row:
        raise NotFound("成员不存在")
    if row["role"] == "admin" and row["enabled"] and auth_core.count_active_admins(conn) <= 1:
        raise Conflict("不能删除最后一个可用管理员")
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True}
