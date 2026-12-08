"""SRT / WebVTT subtitle parser, normalizer and serializer."""

from __future__ import annotations

import re
from typing import Any

_TIMECODE_RE = re.compile(
    r"(?:(?P<h>\d{1,2}):)?(?P<m>\d{2}):(?P<s>\d{2})[.,](?P<ms>\d{1,3})"
)
_CUE_LINE_RE = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{1,3})\s*-->\s*(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{1,3})"
)
_TAG_RE = re.compile(r"</?(?:[a-zA-Z][a-zA-Z0-9._-]*|\d{2}:\d{2}[^>]*)[^>]*>")
_VTT_META_BLOCK_RE = re.compile(r"^(?:NOTE|STYLE|REGION)(?:\s|$)", re.IGNORECASE)


def _parse_tc_ms(raw: str) -> int | None:
    match = _TIMECODE_RE.fullmatch(raw.strip())
    if not match:
        return None
    hours = int(match.group("h") or 0)
    minutes = int(match.group("m"))
    seconds = int(match.group("s"))
    ms_text = match.group("ms")
    millis = int(ms_text.ljust(3, "0")[:3])
    return ((hours * 3600 + minutes * 60 + seconds) * 1000) + millis


def _format_tc(ms: int, sep: str) -> str:
    total = max(0, int(ms))
    hours, rem = divmod(total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


def normalize_segments(raw: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        try:
            start_ms = max(0, int(item.get("start_ms", 0)))
            end_ms = int(item.get("end_ms", 0))
        except (TypeError, ValueError):
            continue
        text = str(item.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        text = re.sub(r"\n\s*\n+", "\n", text)
        if not text:
            continue
        if end_ms <= start_ms:
            end_ms = start_ms + 500
        cleaned.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    cleaned.sort(key=lambda seg: (seg["start_ms"], seg["end_ms"]))
    return cleaned


def parse_subtitle_text(raw_text: str) -> list[dict[str, Any]]:
    """Parse either SRT or WebVTT content into normalized millisecond segments."""

    text = (raw_text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    segments: list[dict[str, Any]] = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx].strip()
        if _VTT_META_BLOCK_RE.match(line):
            idx += 1
            while idx < total and lines[idx].strip() != "":
                idx += 1
            continue
        match = _CUE_LINE_RE.search(line)
        if not match:
            idx += 1
            continue
        start_ms = _parse_tc_ms(match.group("start"))
        end_ms = _parse_tc_ms(match.group("end"))
        idx += 1
        body_lines: list[str] = []
        while idx < total and lines[idx].strip() != "":
            nxt = lines[idx].strip()
            # Stop before an adjacent cue lacking a blank separator line.
            if _CUE_LINE_RE.search(nxt):
                break
            if nxt.isdigit() and idx + 1 < total and _CUE_LINE_RE.search(lines[idx + 1].strip()):
                break
            body_lines.append(nxt)
            idx += 1
        cue_text = _TAG_RE.sub("", "\n".join(body_lines)).strip()
        if start_ms is not None and end_ms is not None and cue_text:
            segments.append(
                {
                    "start_ms": start_ms,
                    "end_ms": max(end_ms, start_ms + 200),
                    "text": cue_text,
                }
            )
    return normalize_segments(segments)


def format_srt(segments: list[dict[str, Any]]) -> str:
    norm = normalize_segments(segments)
    blocks: list[str] = []
    for index, seg in enumerate(norm, start=1):
        start = _format_tc(seg["start_ms"], ",")
        end = _format_tc(seg["end_ms"], ",")
        blocks.append(f"{index}\n{start} --> {end}\n{seg['text']}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def format_vtt(segments: list[dict[str, Any]]) -> str:
    norm = normalize_segments(segments)
    blocks: list[str] = ["WEBVTT"]
    for seg in norm:
        start = _format_tc(seg["start_ms"], ".")
        end = _format_tc(seg["end_ms"], ".")
        safe_text = seg["text"].replace("-->", "--&gt;")
        blocks.append(f"{start} --> {end}\n{safe_text}")
    return "\n\n".join(blocks) + "\n"
