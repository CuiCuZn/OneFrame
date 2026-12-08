"""Fountain screenplay / novel parser, Fountain exporter and shot prompt composer."""

from __future__ import annotations

import re
from typing import Any

SHOT_SIZES = ["大特写", "特写", "近景", "中景", "中全景", "全景", "远景"]
CAMERA_ANGLES = ["平视", "俯拍", "仰拍", "过肩", "主观视角", "低角度", "鸟瞰"]
CAMERA_MOVES = ["固定", "推镜", "拉镜", "横摇", "跟拍", "环绕", "升降", "手持"]

_FOUNTAIN_HEADING_RE = re.compile(
    r"^(?:(?:\.(?!\.)\S)|(?:INT\.?/EXT\.?|EXT\.?/INT\.?|INT\.?|EXT\.?|I/E|EST\.?)\s+|(?:内景|外景|内外景|内/外)\s*[·.\-：:\s])",
    re.IGNORECASE,
)
_CHAPTER_RE = re.compile(r"^(?:#{1,3}\s+(.+)|第[一二三四五六七八九十百千万0-9]+[章节幕回][^\n]*)$")
_SCENE_PREFIX_RE = re.compile(r"^第[一二三四五六七八九十百千万0-9]+场[·.\-：:\s]*(.*)$")
_TITLE_META_RE = re.compile(
    r"^(?:Title|Credit|Author|Authors|Source|Draft date|Date|Contact|Notes|Copyright)\s*:",
    re.IGNORECASE,
)
_BONY_NOTE_RE = re.compile(r"^\[\[.*?\]\]$")


def _split_heading(heading: str) -> tuple[str, str]:
    """Extract (location, time_of_day) from a scene heading."""

    clean = heading.lstrip(".").strip()
    clean = re.sub(
        r"^(?:INT\.?/EXT\.?|EXT\.?/INT\.?|INT\.?|EXT\.?|I/E|EST\.?|内景|外景|内外景|内/外)\s*[·.\-：:\s]*",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()
    if " - " in clean:
        loc, tod = clean.rsplit(" - ", 1)
        return loc.strip(), tod.strip()
    if "—" in clean:
        loc, tod = clean.rsplit("—", 1)
        return loc.strip(), tod.strip()
    for sep in (" / ", " · ", "，", ","):
        if sep in clean:
            loc, tod = clean.rsplit(sep, 1)
            if len(tod.strip()) <= 8:
                return loc.strip(), tod.strip()
    return clean, ""


def parse_fountain(raw_text: str) -> list[dict[str, Any]]:
    """Parse standard Fountain (and Chinese screenplay headings) into structured scenes."""

    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    scenes: list[dict[str, Any]] = []
    chapter = ""
    current: dict[str, Any] | None = None
    body_lines: list[str] = []

    # Skip leading Fountain title-page key: value header block (including indented continuation lines)
    idx = 0
    in_title_meta = False
    while idx < len(lines):
        raw_line = lines[idx]
        stripped_line = raw_line.strip()
        if not stripped_line:
            idx += 1
            if in_title_meta:
                break
            continue
        if _TITLE_META_RE.match(stripped_line):
            in_title_meta = True
            idx += 1
            continue
        if in_title_meta and (raw_line.startswith(" ") or raw_line.startswith("\t")):
            idx += 1
            continue
        break

    def flush() -> None:
        nonlocal current, body_lines
        if current is None:
            return
        body = "\n".join(body_lines).strip()
        first_para = next((p.strip() for p in body.split("\n\n") if p.strip()), "")
        current["body"] = body
        current["summary"] = first_para[:160]
        scenes.append(current)
        current = None
        body_lines = []

    for line in lines[idx:]:
        stripped = line.strip()
        chap_match = _CHAPTER_RE.match(stripped)
        if chap_match and not _SCENE_PREFIX_RE.match(stripped):
            chapter = (chap_match.group(1) or stripped).strip()
            continue

        is_heading = bool(_FOUNTAIN_HEADING_RE.match(stripped) or _SCENE_PREFIX_RE.match(stripped))
        if is_heading:
            flush()
            heading = stripped.lstrip(".").strip()
            location, time_of_day = _split_heading(heading)
            current = {
                "chapter": chapter,
                "heading": heading,
                "location": location,
                "time_of_day": time_of_day,
                "summary": "",
                "body": "",
            }
            continue

        if _BONY_NOTE_RE.match(stripped):
            continue
        if current is None:
            if not stripped:
                continue
            current = {
                "chapter": chapter,
                "heading": chapter or "第 1 场",
                "location": "",
                "time_of_day": "",
                "summary": "",
                "body": "",
            }
        body_lines.append(line.rstrip())

    flush()
    return scenes


def parse_story_text(raw_text: str) -> list[dict[str, Any]]:
    """Split novel / outline prose into scenes by chapter markers or blank-line paragraphs."""

    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    # If the text already looks like Fountain headings, delegate directly.
    if any(_FOUNTAIN_HEADING_RE.match(line.strip()) for line in text.split("\n")):
        return parse_fountain(text)

    blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
    scenes: list[dict[str, Any]] = []
    chapter = ""
    scene_idx = 0

    for block in blocks:
        first_line, _, rest = block.partition("\n")
        first_line = first_line.strip()
        chap_match = _CHAPTER_RE.match(first_line)
        synthetic_heading = False
        if chap_match and not _SCENE_PREFIX_RE.match(first_line):
            chapter = (chap_match.group(1) or first_line).strip()
            if not rest.strip():
                continue
            body = rest.strip()
            scene_idx += 1
            heading = f"{chapter} · 场次 {scene_idx}"
            synthetic_heading = True
        elif _SCENE_PREFIX_RE.match(first_line):
            scene_idx += 1
            heading = first_line
            body = rest.strip() or first_line
        else:
            scene_idx += 1
            heading = f"第 {scene_idx} 场" + (f" · {chapter}" if chapter else "")
            body = block
            synthetic_heading = True
        location, time_of_day = ("", "") if synthetic_heading else _split_heading(heading)
        scenes.append(
            {
                "chapter": chapter,
                "heading": heading,
                "location": location,
                "time_of_day": time_of_day,
                "summary": body.replace("\n", " ")[:160],
                "body": body,
            }
        )
    return scenes


def auto_shots_from_scene(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """Generate initial shot drafts from a scene's body paragraphs (capped at 6 per scene)."""

    body = (scene.get("body") or "").strip()
    if not body:
        return [
            {
                "title": "建立镜头",
                "shot_size": "全景",
                "camera_angle": "平视",
                "camera_move": "推镜",
                "duration_ms": 4000,
                "prompt": scene.get("heading") or "场景建立镜头",
                "dialogue": "",
            }
        ]
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", body) if p.strip()][:6]
    shots: list[dict[str, Any]] = []
    for index, para in enumerate(paragraphs, start=1):
        lines = [line.strip() for line in para.split("\n") if line.strip()]
        dialogue = ""
        visual_parts: list[str] = []
        for line in lines:
            if "：" in line or ":" in line:
                dialogue = (dialogue + "\n" + line).strip()
            visual_parts.append(line)
        visual = " ".join(visual_parts)[:400]
        shots.append(
            {
                "title": f"镜头 {index}",
                "shot_size": "全景" if index == 1 else "中景",
                "camera_angle": "平视",
                "camera_move": "固定" if index > 1 else "推镜",
                "duration_ms": 4000,
                "prompt": visual,
                "dialogue": dialogue,
            }
        )
    return shots


def export_fountain(
    project_name: str,
    scenes: list[dict[str, Any]],
    shots_by_scene: dict[str, list[dict[str, Any]]],
) -> str:
    """Export project scenes and shots into standard Fountain (.fountain) format."""

    safe_project = " ".join((project_name or "").splitlines()).strip()
    out: list[str] = [
        f"Title: {safe_project}",
        "Credit: Created with OneFrame Director",
        "",
    ]
    last_chapter = ""
    for scene in scenes:
        chapter = (scene.get("chapter") or "").strip()
        if chapter and chapter != last_chapter:
            out.append(f"# {chapter}")
            out.append("")
            last_chapter = chapter
        heading = (scene.get("heading") or f"第 {scene.get('scene_no', 1)} 场").strip()
        if not _FOUNTAIN_HEADING_RE.match(heading):
            out.append(f".{heading}")
        else:
            out.append(heading)
        out.append("")
        body = (scene.get("body") or "").strip()
        if body:
            out.append(body)
            out.append("")
        shots = shots_by_scene.get(scene["id"], [])
        for shot in shots:
            dur = (int(shot.get("duration_ms") or 4000)) / 1000
            meta = f"镜头 {shot.get('shot_no', 1)} · {shot.get('shot_size', '中景')} · {shot.get('camera_angle', '平视')} · {shot.get('camera_move', '固定')} · {dur:.1f}s"
            note = " ".join((shot.get("prompt") or shot.get("title") or "").splitlines()).replace("]]", "] ]").strip()
            out.append(f"[[{meta} | {note}]]" if note else f"[[{meta}]]")
        if shots:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def compose_shot_prompt(scene: dict[str, Any], shot: dict[str, Any], extra: str = "") -> str:
    """Compose a production-ready visual prompt from scene atmosphere + camera grammar + shot text."""

    parts: list[str] = []
    camera_bits = [
        bit
        for bit in (
            shot.get("shot_size"),
            shot.get("camera_angle"),
            shot.get("camera_move"),
        )
        if bit and bit != "固定"
    ]
    if camera_bits:
        parts.append("，".join(camera_bits))
    scene_bits = [bit for bit in (scene.get("location"), scene.get("time_of_day")) if bit]
    if scene_bits:
        parts.append("，".join(scene_bits))
    body = (shot.get("prompt") or shot.get("title") or scene.get("summary") or scene.get("heading") or "").strip()
    if body:
        parts.append(body)
    if extra.strip():
        parts.append(extra.strip())
    return "；".join(parts)
