"""Standard MCP (Model Context Protocol) JSON-RPC 2.0 HTTP gateway for external agents."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request

from .. import config, db
from ..core import library as library_core
from ..errors import AppError
from . import assets as assets_api
from . import entities as entities_api
from . import generate as generate_api
from . import jobs as jobs_api
from . import models as models_api
from . import projects as projects_api
from . import storyboard as storyboard_api
from .deps import get_conn
from .schemas import EntityExtractIn, GenerateIn, ProjectIn, StoryImportIn

router = APIRouter(prefix="/api/mcp", tags=["mcp"])

MCP_PROTOCOL_VERSION = "2024-11-05"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "oneframe_list_models",
        "description": "列出 OneFrame 中已配置的图像与视频模型及其可用状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "modality": {"type": "string", "enum": ["image", "video", "audio", ""], "description": "可选按模态过滤"},
            },
        },
    },
    {
        "name": "oneframe_list_projects",
        "description": "列出 OneFrame 项目/作品集及其作品与文件夹统计。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "oneframe_create_project",
        "description": "新建一个 OneFrame 创作项目。",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "description": "项目名称"},
                "description": {"type": "string", "description": "项目简介"},
            },
        },
    },
    {
        "name": "oneframe_search_library",
        "description": "按关键词与分类搜索本地参考库（姿势、服装、人像等）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "空格分隔多关键词"},
                "kind": {"type": "string", "description": "pose / costume / portrait / other"},
                "limit": {"type": "integer", "default": 12},
            },
        },
    },
    {
        "name": "oneframe_generate",
        "description": "提交一次图像或视频生成任务到 OneFrame 队列。",
        "inputSchema": {
            "type": "object",
            "required": ["model_id", "prompt"],
            "properties": {
                "model_id": {"type": "string"},
                "prompt": {"type": "string"},
                "negative": {"type": "string"},
                "aspect_ratio": {"type": "string", "default": "1:1"},
                "resolution": {"type": "string", "default": "1K"},
                "project_id": {"type": "string"},
            },
        },
    },
    {
        "name": "oneframe_get_job",
        "description": "查询生成任务的状态、进度、错误信息与产出的作品列表。",
        "inputSchema": {
            "type": "object",
            "required": ["job_id"],
            "properties": {"job_id": {"type": "string"}},
        },
    },
    {
        "name": "oneframe_list_assets",
        "description": "查询 OneFrame 作品库（支持按项目、类型、已采纳、已锁定筛选）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["image", "video", "audio", ""]},
                "adopted": {"type": "boolean"},
                "locked": {"type": "boolean"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "oneframe_get_storyboard",
        "description": "获取指定项目的完整剧本场次与分镜镜头表。",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {"project_id": {"type": "string"}},
        },
    },
    {
        "name": "oneframe_import_script",
        "description": "向指定项目导入 Fountain 剧本或小说文本，自动拆分为场次与初始镜头。",
        "inputSchema": {
            "type": "object",
            "required": ["project_id", "text"],
            "properties": {
                "project_id": {"type": "string"},
                "mode": {"type": "string", "enum": ["fountain", "novel"], "default": "fountain"},
                "text": {"type": "string"},
                "auto_shots": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "oneframe_list_entities",
        "description": "列出指定项目的 RPS 角色、场景与道具资产库（含绑定定妆图与音色）。",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
                "kind": {"type": "string", "enum": ["character", "scene", "prop", ""]},
            },
        },
    },
    {
        "name": "oneframe_extract_entities",
        "description": "从项目剧本或指定文本中自动提取去重的角色、场景与道具资产。",
        "inputSchema": {
            "type": "object",
            "required": ["project_id"],
            "properties": {
                "project_id": {"type": "string"},
                "text": {"type": "string"},
                "use_llm": {"type": "boolean", "default": False},
            },
        },
    },
]


def _execute_tool(conn: sqlite3.Connection, name: str, args: dict[str, Any]) -> Any:
    if name == "oneframe_list_models":
        items = models_api.list_models(conn=conn)
        mod = str(args.get("modality") or "")
        if mod:
            items = [m for m in items if m["modality"] == mod]
        return {"models": items}

    if name == "oneframe_list_projects":
        return projects_api.list_projects(status="", include_folders=True, conn=conn)

    if name == "oneframe_create_project":
        payload = ProjectIn(name=str(args.get("name") or ""), description=str(args.get("description") or ""))
        return projects_api.create_project(payload, conn=conn)

    if name == "oneframe_search_library":
        return library_core.list_items(
            conn,
            kind=str(args.get("kind") or ""),
            query=str(args.get("q") or ""),
            limit=max(1, min(50, int(args.get("limit") or 12))),
            offset=0,
            include_nsfw=False,
        )

    if name == "oneframe_generate":
        params: dict[str, Any] = {}
        if args.get("aspect_ratio"):
            params["aspect_ratio"] = str(args["aspect_ratio"])
        if args.get("resolution"):
            params["resolution"] = str(args["resolution"])
        payload = GenerateIn(
            model_id=str(args.get("model_id") or ""),
            prompt=str(args.get("prompt") or ""),
            negative=str(args.get("negative") or ""),
            params=params,
            project_id=args.get("project_id") or None,
            source="mcp",
        )
        return generate_api.generate(payload, conn=conn)

    if name == "oneframe_get_job":
        return jobs_api.get_job(str(args.get("job_id") or ""), conn=conn)

    if name == "oneframe_list_assets":
        return assets_api.list_assets(
            kind=str(args.get("kind") or ""),
            favorite=None,
            adopted=args.get("adopted"),
            locked=args.get("locked"),
            project_id=str(args.get("project_id") or ""),
            folder_id="",
            q="",
            model="",
            limit=max(1, min(100, int(args.get("limit") or 20))),
            offset=0,
            conn=conn,
        )

    if name == "oneframe_get_storyboard":
        return storyboard_api.get_storyboard(str(args.get("project_id") or ""), conn=conn)

    if name == "oneframe_import_script":
        payload = StoryImportIn(
            mode="novel" if args.get("mode") == "novel" else "fountain",
            text=str(args.get("text") or ""),
            auto_shots=bool(args.get("auto_shots", True)),
        )
        return storyboard_api.import_storyboard(str(args.get("project_id") or ""), payload, conn=conn)

    if name == "oneframe_list_entities":
        return entities_api.list_entities(
            str(args.get("project_id") or ""),
            kind=str(args.get("kind") or ""),
            conn=conn,
        )

    if name == "oneframe_extract_entities":
        payload = EntityExtractIn(
            text=str(args.get("text") or ""),
            use_llm=bool(args.get("use_llm", False)),
        )
        return asyncio.run(
            entities_api.extract_project_entities(str(args.get("project_id") or ""), payload, conn=conn)
        )

    raise KeyError(f"Unknown MCP tool: {name}")


@router.get("/info")
def mcp_info():
    endpoint = f"http://{config.HOST}:{config.PORT}/api/mcp"
    return {
        "name": "OneFrame MCP Gateway",
        "version": config.APP_VERSION,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "endpoint": endpoint,
        "tools": [{"name": t["name"], "description": t["description"]} for t in MCP_TOOLS],
        "client_config": {
            "mcpServers": {
                "oneframe": {
                    "url": endpoint,
                    "transport": "http",
                }
            }
        },
    }


def _run_tool_in_tx(tool_name: str, tool_args: dict[str, Any]) -> Any:
    with db.connect() as conn:
        return _execute_tool(conn, tool_name, tool_args)


@router.post("")
async def mcp_rpc(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}}
    if not isinstance(body, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    req_id = body.get("id")
    method = str(body.get("method") or "")
    params = body.get("params")
    if params is None:
        params = {}
    elif not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "oneframe", "version": config.APP_VERSION},
            },
        }
    if method in ("notifications/initialized", "ping"):
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        tool_args = params.get("arguments")
        if tool_args is None:
            tool_args = {}
        elif not isinstance(tool_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid tool arguments"}}
        try:
            result = await asyncio.to_thread(_run_tool_in_tx, tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                    "structuredContent": result,
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": str(exc)}}
        except (AppError, ValueError, TypeError) as exc:
            msg = exc.message if isinstance(exc, AppError) else str(exc)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": msg}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }
