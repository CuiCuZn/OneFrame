"""Free node-graph canvas, dependency execution and project offline ZIP bundle (D3-M3)."""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from .. import config, db
from ..core import lineage, prompt as prompt_engine, router as routing, storage, storyboard as sb
from ..errors import Conflict, NotFound
from ..providers import RefImage
from . import storyboard as storyboard_api
from .deps import get_conn
from .schemas import CanvasCreateIn, CanvasRunNodeIn, CanvasUpdateIn

router = APIRouter(prefix="/api/projects", tags=["canvases"])


def _project_or_404(conn: sqlite3.Connection, project_id: str) -> dict[str, Any]:
    row = db.one(conn, "SELECT * FROM projects WHERE id = ?", (project_id,))
    if not row:
        raise NotFound("项目不存在")
    return row


def _canvas_or_404(conn: sqlite3.Connection, project_id: str, canvas_id: str) -> dict[str, Any]:
    row = db.one(
        conn,
        "SELECT * FROM canvases WHERE id = ? AND project_id = ?",
        (canvas_id, project_id),
    )
    if not row:
        raise NotFound("画布不存在")
    return row


def _serialize_canvas(conn: sqlite3.Connection, row: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    nodes = db.loads(row.get("nodes"), [])
    edges = db.loads(row.get("edges"), [])
    viewport = db.loads(row.get("viewport"), {"x": 0, "y": 0, "zoom": 1})
    data: dict[str, Any] = {
        "id": row["id"],
        "project_id": row["project_id"],
        "name": row["name"],
        "nodes": nodes,
        "edges": edges,
        "viewport": viewport,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if detail:
        asset_ids: set[str] = set()
        for node in nodes:
            ndata = node.get("data") or {}
            for key in ("asset_id", "output_asset_id"):
                val = ndata.get(key)
                if isinstance(val, str) and val:
                    asset_ids.add(val)
        asset_map: dict[str, dict[str, Any]] = {}
        if asset_ids:
            marks = ",".join("?" for _ in asset_ids)
            for arow in db.rows(conn, f"SELECT * FROM assets WHERE id IN ({marks})", list(asset_ids)):
                asset_map[arow["id"]] = lineage.asset_brief(arow)
        data["asset_map"] = asset_map
    return data


def _default_nodes() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    p_id = "node_prompt_1"
    g_id = "node_gen_1"
    nodes = [
        {
            "id": p_id,
            "type": "prompt",
            "title": "核心设定提示词",
            "x": 60,
            "y": 90,
            "data": {"text": "电影质感，霓虹雨夜，高细节构图"},
        },
        {
            "id": g_id,
            "type": "generate",
            "title": "生成节点",
            "x": 380,
            "y": 80,
            "data": {"prompt": "", "model_id": "", "aspect_ratio": "16:9", "resolution": "1K"},
        },
    ]
    edges = [{"id": "edge_1", "source": p_id, "target": g_id, "label": "prompt"}]
    return nodes, edges


@router.get("/{project_id}/canvases")
def list_canvases(project_id: str, conn: sqlite3.Connection = Depends(get_conn)):
    _project_or_404(conn, project_id)
    rows = db.rows(
        conn,
        "SELECT * FROM canvases WHERE project_id = ? ORDER BY updated_at DESC",
        (project_id,),
    )
    return {"items": [_serialize_canvas(conn, row) for row in rows]}


@router.post("/{project_id}/canvases")
def create_canvas(
    project_id: str,
    data: CanvasCreateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    nodes, edges = _default_nodes()
    cid = db.new_id()
    stamp = db.now()
    conn.execute(
        """
        INSERT INTO canvases(id, project_id, name, nodes, edges, viewport, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (cid, project_id, data.name.strip(), db.dumps(nodes), db.dumps(edges), db.dumps({"x": 0, "y": 0, "zoom": 1}), stamp, stamp),
    )
    return _serialize_canvas(conn, _canvas_or_404(conn, project_id, cid), detail=True)


@router.get("/{project_id}/canvases/{canvas_id}")
def get_canvas(
    project_id: str,
    canvas_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    return _serialize_canvas(conn, _canvas_or_404(conn, project_id, canvas_id), detail=True)


@router.put("/{project_id}/canvases/{canvas_id}")
def update_canvas(
    project_id: str,
    canvas_id: str,
    data: CanvasUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = _canvas_or_404(conn, project_id, canvas_id)
    name = (data.name.strip() if data.name is not None else row["name"]) or "创意画布"
    nodes = (
        [n.model_dump() for n in data.nodes]
        if data.nodes is not None
        else db.loads(row.get("nodes"), [])
    )
    edges = (
        [e.model_dump() for e in data.edges]
        if data.edges is not None
        else db.loads(row.get("edges"), [])
    )
    viewport = data.viewport if data.viewport is not None else db.loads(row.get("viewport"), {})
    conn.execute(
        """
        UPDATE canvases SET name = ?, nodes = ?, edges = ?, viewport = ?, updated_at = ?
        WHERE id = ? AND project_id = ?
        """,
        (name, db.dumps(nodes), db.dumps(edges), db.dumps(viewport), db.now(), canvas_id, project_id),
    )
    return _serialize_canvas(conn, _canvas_or_404(conn, project_id, canvas_id), detail=True)


@router.delete("/{project_id}/canvases/{canvas_id}")
def delete_canvas(
    project_id: str,
    canvas_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _canvas_or_404(conn, project_id, canvas_id)
    conn.execute("DELETE FROM canvases WHERE id = ? AND project_id = ?", (canvas_id, project_id))
    return {"ok": True}


def _collect_upstream_order(
    nodes_by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    target_id: str,
) -> list[dict[str, Any]]:
    """Return upstream nodes in topological order; raise Conflict on cycles."""

    incoming: dict[str, list[str]] = {}
    for edge in edges:
        src, dst = edge.get("source"), edge.get("target")
        if src in nodes_by_id and dst in nodes_by_id:
            incoming.setdefault(dst, []).append(src)

    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[dict[str, Any]] = []

    def dfs(nid: str) -> None:
        if nid in visiting:
            raise Conflict("画布存在循环依赖连线，无法按依赖执行")
        if nid in visited:
            return
        visiting.add(nid)
        for parent in incoming.get(nid, []):
            dfs(parent)
        visiting.remove(nid)
        visited.add(nid)
        if nid != target_id:
            ordered.append(nodes_by_id[nid])

    dfs(target_id)
    return ordered


@router.post("/{project_id}/canvases/{canvas_id}/nodes/{node_id}/run")
def run_canvas_node(
    project_id: str,
    canvas_id: str,
    node_id: str,
    data: CanvasRunNodeIn,
    conn: sqlite3.Connection = Depends(get_conn),
):
    _project_or_404(conn, project_id)
    canvas = _canvas_or_404(conn, project_id, canvas_id)
    nodes = db.loads(canvas.get("nodes"), [])
    edges = db.loads(canvas.get("edges"), [])
    nodes_by_id = {n["id"]: n for n in nodes if isinstance(n, dict) and n.get("id")}
    target_node = nodes_by_id.get(node_id)
    if not target_node:
        raise NotFound("画布节点不存在")
    if target_node.get("type") != "generate":
        raise Conflict("只有生成节点可以执行任务")

    upstream = _collect_upstream_order(nodes_by_id, edges, node_id)
    ndata = dict(target_node.get("data") or {})

    model_id = (data.model_id or ndata.get("model_id") or "").strip()
    if not model_id:
        raise Conflict("请先为该生成节点选择可用模型")
    model_row = db.one(conn, "SELECT * FROM models WHERE id = ?", (model_id,))
    if not model_row:
        raise Conflict("所选模型不存在")
    model = routing.load_model(conn, model_id)
    modality = model_row["modality"]

    # Aggregate upstream prompts and image asset references
    prompt_parts: list[str] = []
    candidate_refs: list[tuple[str, str, str]] = []  # (asset_id, name, role)
    for up in upstream:
        udata = up.get("data") or {}
        utype = up.get("type")
        utitle = str(up.get("title") or "").strip()
        if utype in ("prompt", "note"):
            text = str(udata.get("text") or "").strip()
            if text:
                prompt_parts.append(text)
        elif utype == "asset" and udata.get("asset_id"):
            role = str(udata.get("ref_role") or ("first_frame" if modality == "video" else "reference"))
            candidate_refs.append((str(udata["asset_id"]), utitle or "画布参考", role))
        elif utype == "generate" and udata.get("output_asset_id"):
            role = "first_frame" if modality == "video" else "reference"
            candidate_refs.append((str(udata["output_asset_id"]), utitle or "上游生成", role))

    own_prompt = str(ndata.get("prompt") or "").strip()
    if own_prompt:
        prompt_parts.append(own_prompt)
    camera_preset_id = (data.camera_preset or ndata.get("camera_preset") or "").strip()
    cam_preset = prompt_engine.CAMERA_PRESET_BY_ID.get(camera_preset_id)
    if cam_preset:
        prompt_parts.append(f"运镜：{cam_preset['zh']}")
    prompt_text = "；".join(prompt_parts).strip()
    if not prompt_text:
        raise Conflict("节点提示词为空，请填写提示词或连接上游提示词节点")

    max_refs = int(model.get("caps", {}).get("max_refs", 0) or 0)
    refs_payload: list[dict[str, Any]] = []
    seen_aids: set[str] = set()
    for aid, rname, rrole in candidate_refs:
        if aid in seen_aids or len(refs_payload) >= max_refs:
            continue
        arow = db.one(conn, "SELECT id, kind FROM assets WHERE id = ?", (aid,))
        if arow and arow["kind"] == "image":
            seen_aids.add(aid)
            final_role = rrole
            if final_role == "first_frame" and modality == "video" and len(refs_payload) > 0:
                final_role = "reference"
            refs_payload.append({"asset_id": arow["id"], "role": final_role, "name": rname, "variant": "base"})

    if refs_payload:
        resolved = prompt_engine.resolve_at_refs(
            prompt_text,
            refs_payload,
            first_frame_mode=(modality == "video" and any(r["role"] == "first_frame" for r in refs_payload)),
        )
        prompt_text = resolved["prompt"]
        refs_payload = resolved["refs"]

    aspect = (data.aspect_ratio or ndata.get("aspect_ratio") or "16:9").strip()
    resolution = (data.resolution or ndata.get("resolution") or "1K").strip()
    params: dict[str, Any] = {"aspect_ratio": aspect}
    if modality == "image":
        params["resolution"] = resolution
    else:
        params["duration"] = "5"

    check_refs = [RefImage(name=r["name"], role=r["role"]) for r in refs_payload]
    req = routing.build_request(
        upstream_model=model["upstream_model"],
        prompt=prompt_text,
        negative="",
        refs=check_refs,
        count=1,
        params=params,
    )
    routing.check(conn, model, req)
    estimate = routing.estimate(model, req)
    target = routing.target(model)

    job_id = db.new_id()
    snapshot: dict[str, Any] = {
        "prompt": prompt_text,
        "negative": "",
        "count": 1,
        "params": params,
        "refs": refs_payload,
        "model_id": model_id,
        "model_name": model_row["name"],
        "channel_id": model["channel_id"],
        "channel_name": model.get("channel_name", ""),
        "upstream_model": model["upstream_model"],
        "modality": modality,
        "style": "none",
        "source": "canvas",
        "tool": "",
        "options": {},
        "mask_path": None,
        "matrix_id": None,
        "project_id": project_id,
        "folder_id": None,
        "canvas_id": canvas_id,
        "canvas_node_id": node_id,
    }
    conn.execute(
        "INSERT INTO jobs(id, model_id, model_name, channel_name, modality, project_id, folder_id, request, status, stage, channel_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 'queued', '排队中', ?, ?)",
        (
            job_id,
            model_id,
            model_row["name"],
            model.get("channel_name") or "",
            modality,
            project_id,
            db.dumps(snapshot),
            model["channel_id"],
            db.now(),
        ),
    )
    ndata["last_job_id"] = job_id
    ndata["model_id"] = model_id
    target_node["data"] = ndata
    conn.execute(
        "UPDATE canvases SET nodes = ?, updated_at = ? WHERE id = ?",
        (db.dumps(nodes), db.now(), canvas_id),
    )
    return {
        "job_id": job_id,
        "node_id": node_id,
        "prompt": prompt_text,
        "ref_count": len(refs_payload),
        "estimate": estimate,
        "target": target.public(),
    }


@router.post("/{project_id}/canvases/{canvas_id}/nodes/{node_id}/extract-last-frame")
def extract_node_last_frame(
    project_id: str,
    canvas_id: str,
    node_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Extract the tail frame of a video node and append a connected reference node for shot relay."""

    _project_or_404(conn, project_id)
    canvas = _canvas_or_404(conn, project_id, canvas_id)
    nodes = db.loads(canvas.get("nodes"), [])
    edges = db.loads(canvas.get("edges"), [])
    target = next((n for n in nodes if isinstance(n, dict) and n.get("id") == node_id), None)
    if not target:
        raise NotFound("画布节点不存在")

    ndata = target.get("data") or {}
    video_asset_id = str(ndata.get("output_asset_id") or ndata.get("asset_id") or "").strip()
    if not video_asset_id:
        raise Conflict("该节点尚未产出或绑定视频")
    video_row = db.one(conn, "SELECT * FROM assets WHERE id = ?", (video_asset_id,))
    if not video_row or video_row["kind"] != "video":
        raise Conflict("只有视频结果支持提取尾帧接力")
    src_path = storage.resolve_media(video_row["path"])
    if not src_path:
        raise NotFound("源视频文件已丢失")

    duration_ms = int(video_row.get("duration_ms") or 0)
    if not duration_ms:
        duration_ms = int(storage.probe_video(src_path).get("duration_ms") or 0)
    at_ms = max(0, duration_ms - 120) if duration_ms > 150 else 0

    try:
        frame_bytes = storage.extract_frame(src_path, at_ms)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc

    record = storage.save_output(frame_bytes, "image", "image/jpeg")
    frame_asset_id = db.new_id()
    stamp = db.now()
    root_id = video_row.get("root_id") or video_row["id"]
    conn.execute(
        """
        INSERT INTO assets
          (id, kind, path, thumb_path, width, height, bytes, job_id, prompt, model_id, model_name,
           params, origin, meta, parent_id, root_id, tool, version, project_id, folder_id, created_at)
        VALUES (?, 'image', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'frame', ?, ?, ?, 'canvas_last_frame', 1, ?, ?, ?)
        """,
        (
            frame_asset_id,
            record["path"],
            record.get("thumb_path"),
            record.get("width"),
            record.get("height"),
            record.get("bytes"),
            video_row.get("job_id"),
            f"尾帧接力 · {target.get('title') or video_row.get('prompt') or ''}".strip()[:300],
            video_row.get("model_id"),
            video_row.get("model_name") or "",
            video_row.get("params") or "{}",
            db.dumps({"source_asset_id": video_row["id"], "at_ms": at_ms, "canvas_id": canvas_id}),
            video_row["id"],
            root_id,
            project_id,
            video_row.get("folder_id"),
            stamp,
        ),
    )

    new_node_id = f"n_asset_{db.new_id()[:8]}"
    new_node = {
        "id": new_node_id,
        "type": "asset",
        "title": f"{target.get('title') or '视频'} · 尾帧",
        "x": int(target.get("x") or 0) + 290,
        "y": int(target.get("y") or 0),
        "data": {"asset_id": frame_asset_id, "ref_role": "first_frame"},
    }
    new_edge = {
        "id": f"e_{db.new_id()[:8]}",
        "source": node_id,
        "target": new_node_id,
    }
    nodes.append(new_node)
    edges.append(new_edge)
    conn.execute(
        "UPDATE canvases SET nodes = ?, edges = ?, updated_at = ? WHERE id = ? AND project_id = ?",
        (db.dumps(nodes), db.dumps(edges), stamp, canvas_id, project_id),
    )
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (stamp, project_id))
    return {
        "asset": lineage.asset_brief(db.one(conn, "SELECT * FROM assets WHERE id = ?", (frame_asset_id,))),
        "node": new_node,
        "canvas": _serialize_canvas(conn, _canvas_or_404(conn, project_id, canvas_id), detail=True),
    }


@router.get("/{project_id}/export.zip")
def export_project_bundle(
    project_id: str,
    include_media: bool = Query(default=True),
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Export an offline archive ZIP of the project (metadata, script, storyboard, timelines, canvases, media)."""

    project = _project_or_404(conn, project_id)
    board = storyboard_api._serialize_storyboard(conn, project)
    shots_by_scene = {scene["id"]: scene["shots"] for scene in board["scenes"]}
    fountain_text = sb.export_fountain(project["name"], board["scenes"], shots_by_scene)

    folders = db.rows(conn, "SELECT * FROM project_folders WHERE project_id = ? ORDER BY sort_order, created_at", (project_id,))
    timelines = db.rows(conn, "SELECT * FROM timelines WHERE project_id = ? ORDER BY updated_at DESC", (project_id,))
    canvases = db.rows(conn, "SELECT * FROM canvases WHERE project_id = ? ORDER BY updated_at DESC", (project_id,))
    assets = db.rows(conn, "SELECT * FROM assets WHERE project_id = ? ORDER BY created_at DESC", (project_id,))

    config.ensure_dirs()
    tmp = tempfile.NamedTemporaryFile(
        prefix=f"project-{project_id[:8]}-", suffix=".zip", dir=config.EXPORT_DIR, delete=False
    )
    tmp_path = Path(tmp.name)
    tmp.close()
    packed_bytes = 0
    skipped_media: list[str] = []
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "project.json",
                json.dumps(
                    {
                        "project": project,
                        "folders": folders,
                        "storyboard": board,
                        "timelines": [{**t, "tracks": db.loads(t.get("tracks"), [])} for t in timelines],
                        "canvases": [
                            {
                                **c,
                                "nodes": db.loads(c.get("nodes"), []),
                                "edges": db.loads(c.get("edges"), []),
                            }
                            for c in canvases
                        ],
                        "asset_count": len(assets),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
            zf.writestr("script.fountain", fountain_text)

            if include_media:
                for idx, asset in enumerate(assets, start=1):
                    path = storage.resolve_media(asset.get("path") or "")
                    if not path or not path.is_file():
                        continue
                    try:
                        size = path.stat().st_size
                    except OSError:
                        continue
                    if packed_bytes + size > config.MAX_ZIP_BYTES:
                        skipped_media.append(f"{asset['id']}{path.suffix} ({size} bytes)")
                        continue
                    packed_bytes += size
                    zf.write(path, f"media/{idx:03d}-{asset['kind']}-{asset['id'][:8]}{path.suffix}")
            if skipped_media:
                zf.writestr(
                    "media/skipped.txt",
                    "以下文件因超出单包 100MB 上限未打包进离线 ZIP：\n" + "\n".join(skipped_media),
                )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    ascii_name = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "-" for ch in project["name"]).strip("-")[:40] or "project"
    utf8_name = quote(f"{project['name']}-bundle.zip")
    return FileResponse(
        tmp_path,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}-bundle.zip\"; filename*=UTF-8''{utf8_name}",
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(tmp_path.unlink, missing_ok=True),
    )
