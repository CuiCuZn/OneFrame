"""Configurable OpenAI-compatible LLM text client (DeepSeek, Qwen, SiliconFlow, Ollama, etc.).

Credentials are stored encrypted in the local SQLite ``settings`` table and are
never returned in plaintext to the browser.  Local addresses (such as Ollama at
``http://127.0.0.1:11434/v1``) are allowed when ``ALLOW_LOCAL_UPSTREAMS`` is on,
while cloud metadata IPs remain blocked by ``core.net.validate_url_async``.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

import httpx

from .. import config, crypto, db
from ..errors import Conflict
from . import net

_THINK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.I | re.S)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", re.I | re.S)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.I | re.S)


def _decrypt_key(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    try:
        return crypto.decrypt(value).strip()
    except Exception:
        return value


def get_config(conn: sqlite3.Connection) -> dict[str, Any]:
    base_url = db.setting(conn, "llm_base_url", "").strip().rstrip("/")
    model = db.setting(conn, "llm_model", "").strip()
    api_key = _decrypt_key(db.setting(conn, "llm_api_key", ""))
    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "configured": bool(base_url and model),
    }


def is_configured(conn: sqlite3.Connection) -> bool:
    return bool(get_config(conn)["configured"])


def strip_reasoning(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").strip()
    cleaned = _THINK_RE.sub("", cleaned).strip()
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned).strip()
    return cleaned


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract and parse a JSON object from an LLM completion, tolerating think tags & code fences."""

    cleaned = strip_reasoning(raw)
    candidates: list[str] = []
    for match in _FENCE_RE.finditer(cleaned):
        inner = match.group(1).strip()
        if inner:
            candidates.append(inner)
    candidates.append(cleaned)

    for text in candidates:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            snippet = text[start : end + 1]
            try:
                parsed = json.loads(snippet)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
    raise ValueError("LLM 返回内容不是合法的 JSON 对象，请检查模型能力或重试")


def _extract_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


async def chat(
    conn: sqlite3.Connection,
    system: str,
    user: str,
    *,
    temperature: float = 0.7,
    max_tokens: int = 2048,
    timeout: float = 90.0,
    json_mode: bool = False,
    override: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Send a chat completion request to the configured OpenAI-compatible LLM.

    Returns ``(content_text, model_name)``.
    """

    saved = get_config(conn)
    base_url = saved["base_url"]
    model = saved["model"]
    api_key = saved["api_key"]

    if override:
        if "base_url" in override and override["base_url"] is not None:
            base_url = str(override["base_url"]).strip().rstrip("/")
        if "model" in override and override["model"] is not None:
            model = str(override["model"]).strip()
        if "api_key" in override and override["api_key"] is not None:
            raw_key = str(override["api_key"]).strip()
            if raw_key and "•" not in raw_key:
                api_key = raw_key
            elif raw_key == "":
                # Preserve saved key unless explicitly clearing? In test modal blank means use saved if present.
                pass

    if not base_url or not model:
        raise Conflict("请先在「设置 → AI 文本引擎」中填写 LLM 服务地址与模型名称")

    endpoint = f"{base_url}/chat/completions"
    endpoint = await net.validate_url_async(
        endpoint,
        allow_private=config.ALLOW_LOCAL_UPSTREAMS,
        error_cls=Conflict,
        label="LLM 服务地址",
    )

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        resp = await client.post(endpoint, headers=headers, json=body)
        if resp.status_code == 400 and json_mode and "response_format" in (resp.text or "").lower():
            body.pop("response_format", None)
            resp = await client.post(endpoint, headers=headers, json=body)
        resp.raise_for_status()
        payload = resp.json()

    if not isinstance(payload, dict):
        raise ValueError("LLM 接口返回了非对象 JSON 响应")
    content = _extract_content(payload)
    return content, model


async def test_connection(
    conn: sqlite3.Connection,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    override: dict[str, str] = {}
    if base_url is not None and base_url.strip():
        override["base_url"] = base_url.strip()
    if model is not None and model.strip():
        override["model"] = model.strip()
    if api_key is not None and api_key.strip() and "•" not in api_key:
        override["api_key"] = api_key.strip()

    try:
        reply, used_model = await chat(
            conn,
            "你是连通性检测助手。",
            "请只回复 OK",
            temperature=0.0,
            max_tokens=16,
            timeout=20.0,
            override=override or None,
        )
    except Conflict as exc:
        return {"ok": False, "model": model or "", "reply": "", "message": exc.message}
    except httpx.TimeoutException:
        return {"ok": False, "model": model or "", "reply": "", "message": "连接超时（20s）"}
    except httpx.HTTPStatusError as exc:
        snippet = (exc.response.text or "")[:180].strip()
        return {
            "ok": False,
            "model": model or "",
            "reply": "",
            "message": f"HTTP {exc.response.status_code}：{snippet or '上游返回错误'}",
        }
    except httpx.HTTPError as exc:
        return {"ok": False, "model": model or "", "reply": "", "message": f"连接失败：{type(exc).__name__}"}
    except Exception as exc:
        return {"ok": False, "model": model or "", "reply": "", "message": f"测试异常：{exc}"}

    clean = strip_reasoning(reply)[:80]
    return {
        "ok": True,
        "model": used_model,
        "reply": clean,
        "message": f"连接成功 · 模型 {used_model}（回复：{clean or '空'}）",
    }
