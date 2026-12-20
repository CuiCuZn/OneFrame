"""Media storage: content-addressed-ish files, thumbnails, video posters."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from .. import config

MEDIA_TOOL_CACHE: dict[str, str | None] = {}


def media_tool(name: str) -> str | None:
    """Locate ffmpeg/ffprobe even when the interpreter's Scripts dir is off PATH."""

    if name in MEDIA_TOOL_CACHE:
        return MEDIA_TOOL_CACHE[name]
    found = shutil.which(name)
    if not found:
        for candidate in (
            Path(sys.executable).parent / f"{name}.exe",
            Path(sys.executable).parent / "Scripts" / f"{name}.exe",
            Path("C:/ffmpeg/bin") / f"{name}.exe",
        ):
            if candidate.exists():
                found = str(candidate)
                break
    MEDIA_TOOL_CACHE[name] = found
    return found

IMAGE_EXTS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
}

VIDEO_MIMES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}

AUDIO_MIMES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}

AUDIO_EXTS = {mime: ext for ext, mime in AUDIO_MIMES.items()}
AUDIO_EXTS["audio/x-wav"] = ".wav"
AUDIO_EXTS["audio/x-m4a"] = ".m4a"


def _month_dir(root: Path) -> Path:
    now = datetime.now(UTC)
    path = root / f"{now:%Y}" / f"{now:%m}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sniff_mime(data: bytes, fallback: str = "application/octet-stream") -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or (
        len(data) >= 2
        and data[0] == 0xFF
        and (data[1] & 0xE0) == 0xE0
        and data[1] != 0xFE  # Exclude UTF-16LE BOM (0xFF 0xFE)
        and (data[1] & 0x06) != 0x00  # Valid MPEG layer bits (00 is reserved)
    ):
        return "audio/mpeg"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"fLaC":
        return "audio/flac"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if brand in (b"M4A ", b"M4B ", b"M4P "):
            return "audio/mp4"
        return "video/mp4"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return fallback


def _thumb_path_for(source: Path) -> Path:
    rel = source.relative_to(config.DATA_DIR)
    target = config.THUMB_DIR / rel.with_suffix(".webp")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _save_image_thumb(image: Image.Image, source: Path, size: int = 640) -> Path:
    target = _thumb_path_for(source)
    thumb = image.convert("RGB")
    thumb.thumbnail((size, size), Image.LANCZOS)
    thumb.save(target, "WEBP", quality=84, method=4)
    return target


def make_image_thumb(source: Path, size: int = 640) -> Path:
    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image)
        return _save_image_thumb(image, source, size=size)


def video_poster(source: Path, at: float = 0.6) -> Path | None:
    target = _thumb_path_for(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        return None
    command = [
        ffmpeg, "-y", "-ss", str(at), "-i", str(source), "-frames:v", "1",
        "-vf", "scale='min(640,iw)':-2", "-q:v", "3", str(target.with_suffix(".jpg")),
    ]
    try:
        subprocess.run(command, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    jpg = target.with_suffix(".jpg")
    if not jpg.exists():
        try:
            subprocess.run(
                [ffmpeg, "-y", "-i", str(source), "-frames:v", "1",
                 "-vf", "scale='min(640,iw)':-2", str(jpg)],
                capture_output=True, timeout=60, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
    if not jpg.exists():
        return None
    try:
        with Image.open(jpg) as image:
            image = image.convert("RGB")
            image.save(target, "WEBP", quality=84, method=4)
        return target
    except Exception:
        return None
    finally:
        jpg.unlink(missing_ok=True)


def probe_video(source: Path) -> dict[str, Any]:
    ffprobe = media_tool("ffprobe")
    if not ffprobe:
        return {}
    command = [
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(source),
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=30, check=False)
        payload = json.loads(result.stdout or b"{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    duration = 0.0
    width = height = 0
    try:
        duration = float(payload.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    for stream in payload.get("streams", []):
        if stream.get("codec_type") == "video":
            width = int(stream.get("width") or 0)
            height = int(stream.get("height") or 0)
            break
    return {"duration_ms": int(duration * 1000), "width": width, "height": height}


def _run_media(command: list[str], timeout: float, label: str) -> None:
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{label}失败：{exc}") from exc
    if result.returncode != 0:
        lines = (result.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        detail = lines[-1] if lines else f"退出码 {result.returncode}"
        raise ValueError(f"{label}失败：{detail[:200]}")


def adopt_video_file(temp_path: Path) -> dict[str, Any]:
    suffix = temp_path.suffix.lower()
    if suffix not in VIDEO_MIMES:
        suffix = ".mp4"
    folder = _month_dir(config.MEDIA_DIR)
    target = folder / f"{datetime.now(UTC):%d}-{uuid.uuid4().hex[:12]}{suffix}"
    shutil.move(str(temp_path), target)
    record: dict[str, Any] = {
        "path": target.relative_to(config.DATA_DIR).as_posix(),
        "bytes": target.stat().st_size,
        "mime": VIDEO_MIMES[suffix],
        "width": None,
        "height": None,
        "duration_ms": None,
        "thumb_path": None,
    }
    info = probe_video(target)
    record.update({k: v for k, v in info.items() if v})
    poster = video_poster(target)
    if poster and poster.is_file():
        record["thumb_path"] = poster.relative_to(config.DATA_DIR).as_posix()
    return record


def _probe_wav_duration_ms(source: Path) -> int:
    try:
        with wave.open(str(source), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0 and frames > 0:
                return int(round((frames / rate) * 1000))
    except Exception:
        return 0
    return 0


def probe_audio(source: Path) -> dict[str, Any]:
    ffprobe = media_tool("ffprobe")
    if not ffprobe:
        wav_ms = _probe_wav_duration_ms(source) if source.suffix.lower() == ".wav" else 0
        return {"duration_ms": wav_ms, "has_audio": wav_ms > 0} if wav_ms > 0 else {}
    command = [
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(source),
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=30, check=False)
        payload = json.loads(result.stdout or b"{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        wav_ms = _probe_wav_duration_ms(source) if source.suffix.lower() == ".wav" else 0
        return {"duration_ms": wav_ms, "has_audio": wav_ms > 0} if wav_ms > 0 else {}
    duration = 0.0
    try:
        duration = float(payload.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    has_audio = any(s.get("codec_type") == "audio" for s in payload.get("streams", []))
    dur_ms = int(duration * 1000) if duration > 0 else 0
    if dur_ms <= 0 and source.suffix.lower() == ".wav":
        dur_ms = _probe_wav_duration_ms(source)
        if dur_ms > 0:
            has_audio = True
    return {"duration_ms": dur_ms, "has_audio": has_audio}


def save_audio_bytes(data: bytes, mime: str | None = None, ext_hint: str = ".wav") -> dict[str, Any]:
    """Persist synthesized or uploaded audio bytes under MEDIA_DIR and probe exact duration."""

    suffix = (ext_hint or ".wav").lower()
    if not suffix.startswith("."):
        suffix = f".{suffix}"
    if suffix not in AUDIO_MIMES:
        if mime:
            for ext, m in AUDIO_MIMES.items():
                if m == mime.lower():
                    suffix = ext
                    break
        if suffix not in AUDIO_MIMES:
            suffix = ".wav"
    folder = _month_dir(config.MEDIA_DIR)
    digest = hashlib.sha256(data).hexdigest()[:16]
    target = folder / f"{datetime.now(UTC):%d}-{digest}-{uuid.uuid4().hex[:6]}{suffix}"
    target.write_bytes(data)
    info = probe_audio(target)
    return {
        "path": target.relative_to(config.DATA_DIR).as_posix(),
        "bytes": len(data),
        "mime": mime or AUDIO_MIMES[suffix],
        "width": None,
        "height": None,
        "duration_ms": info.get("duration_ms") or None,
        "thumb_path": None,
    }


def adopt_audio_file(temp_path: Path) -> dict[str, Any]:
    suffix = temp_path.suffix.lower()
    if suffix not in AUDIO_MIMES:
        suffix = ".mp3"
    folder = _month_dir(config.MEDIA_DIR)
    target = folder / f"{datetime.now(UTC):%d}-{uuid.uuid4().hex[:12]}{suffix}"
    shutil.move(str(temp_path), target)
    info = probe_audio(target)
    return {
        "path": target.relative_to(config.DATA_DIR).as_posix(),
        "bytes": target.stat().st_size,
        "mime": AUDIO_MIMES[suffix],
        "width": None,
        "height": None,
        "duration_ms": info.get("duration_ms") or None,
        "thumb_path": None,
    }


def extract_audio_to_file(source: Path, target: Path, fmt: str = "mp3") -> None:
    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法提取音轨")
    info = probe_audio(source)
    if info and info.get("has_audio") is False:
        raise ValueError("该视频不包含音轨")
    if fmt == "wav":
        command = [
            ffmpeg, "-y", "-i", str(source), "-vn", "-acodec", "pcm_s16le",
            "-ar", "16000", "-ac", "1", str(target),
        ]
    else:
        command = [
            ffmpeg, "-y", "-i", str(source), "-vn", "-c:a", "libmp3lame",
            "-q:a", "4", str(target),
        ]
    _run_media(command, 120, "提取音轨")
    if not target.exists() or target.stat().st_size == 0:
        raise ValueError("未能提取出有效音频，请确认视频包含音轨")


def extract_audio(source: Path, fmt: str = "mp3") -> dict[str, Any]:
    suffix = ".wav" if fmt == "wav" else ".mp3"
    workdir = Path(tempfile.mkdtemp(prefix="oneframe-audio-", dir=config.DATA_DIR))
    target = workdir / f"track{suffix}"
    try:
        extract_audio_to_file(source, target, fmt="wav" if fmt == "wav" else "mp3")
        if target.stat().st_size > config.MAX_ASSET_BYTES:
            raise ValueError("提取后的音频超过单文件上限")
        return adopt_audio_file(target)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def trim_video(source: Path, start_ms: int, end_ms: int, precise: bool = False) -> dict[str, Any]:
    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法裁剪视频")
    seconds = (end_ms - start_ms) / 1000
    suffix = ".mp4" if precise else source.suffix.lower()
    if suffix not in VIDEO_MIMES:
        suffix = ".mp4"
    workdir = Path(tempfile.mkdtemp(prefix="oneframe-trim-", dir=config.DATA_DIR))
    target = workdir / f"clip{suffix}"
    try:
        start = f"{start_ms / 1000:.3f}"
        duration = f"{seconds:.3f}"
        if precise:
            command = [
                ffmpeg, "-y", "-i", str(source), "-ss", start, "-t", duration,
                "-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "20", "-c:a", "aac",
                "-movflags", "+faststart", str(target),
            ]
        else:
            command = [
                ffmpeg, "-y", "-ss", start, "-i", str(source), "-t", duration,
                "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                "-avoid_negative_ts", "make_zero", str(target),
            ]
        _run_media(command, max(60.0, seconds * 3), "裁剪视频")
        if not target.exists() or target.stat().st_size == 0:
            raise ValueError("裁剪没有产生有效文件，请调整时间范围")
        if target.stat().st_size > config.MAX_ASSET_BYTES:
            raise ValueError("裁剪结果超过单文件上限，请缩短片段")
        return adopt_video_file(target)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def extract_frame(source: Path, at_ms: int) -> bytes:
    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法抽帧")
    workdir = Path(tempfile.mkdtemp(prefix="oneframe-frame-", dir=config.DATA_DIR))
    target = workdir / "frame.jpg"
    try:
        command = [
            ffmpeg, "-y", "-ss", f"{at_ms / 1000:.3f}", "-i", str(source),
            "-frames:v", "1", "-q:v", "2", str(target),
        ]
        _run_media(command, 60, "抽取画面")
        if not target.exists() or target.stat().st_size == 0:
            raise ValueError("该时间点没有抽到画面，请换一个时间点")
        return target.read_bytes()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def extract_last_frame(source: Path, duration_ms: int | None = None) -> bytes:
    """Extract the final frame of a video clip for seamless shot-to-shot relay."""

    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法抽取尾帧")
    workdir = Path(tempfile.mkdtemp(prefix="oneframe-tail-", dir=config.DATA_DIR))
    target = workdir / "tail.png"
    try:
        # Try seeking from EOF first so we accurately grab the last decoded frame.
        command = [
            ffmpeg, "-y", "-sseof", "-0.25", "-i", str(source),
            "-vsync", "0", "-update", "1", str(target),
        ]
        try:
            _run_media(command, 60, "抽取尾帧")
        except ValueError:
            pass
        if target.exists() and target.stat().st_size > 0:
            return target.read_bytes()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    # Fallback: seek near the known or probed duration.
    dur = int(duration_ms or 0)
    if dur <= 0:
        dur = int((probe_video(source) or {}).get("duration_ms") or 0)
    return extract_frame(source, max(0, dur - 120))


def make_cover(source: Path, at_ms: int, asset_id: str) -> Path:
    ffmpeg = media_tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("本机缺少 ffmpeg，无法设置封面")
    folder = config.MEDIA_DIR / "covers"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{asset_id[:8]}-{at_ms}-{uuid.uuid4().hex[:6]}.jpg"
    command = [
        ffmpeg, "-y", "-ss", f"{at_ms / 1000:.3f}", "-i", str(source),
        "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "2", str(target),
    ]
    try:
        _run_media(command, 60, "设置封面")
    except ValueError:
        target.unlink(missing_ok=True)
        raise
    if not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        raise ValueError("该时间点没有可用画面，请换一个时间点")
    return target


def save_output(data: bytes, kind: str, mime: str | None = None) -> dict[str, Any]:
    mime = mime or sniff_mime(data)
    if kind == "image" and not mime.startswith("image/"):
        mime = sniff_mime(data, "image/png")
    elif kind == "audio" and not mime.startswith("audio/"):
        mime = sniff_mime(data, "audio/mpeg")
    if kind == "audio":
        ext = AUDIO_EXTS.get(mime) or ".mp3"
    else:
        ext = IMAGE_EXTS.get(mime) or (".mp4" if kind == "video" else ".png")
    folder = _month_dir(config.MEDIA_DIR)
    digest = hashlib.sha256(data).hexdigest()[:16]
    path = folder / f"{datetime.now(UTC):%d}-{digest}-{uuid.uuid4().hex[:6]}{ext}"
    path.write_bytes(data)

    record: dict[str, Any] = {
        "path": path.relative_to(config.DATA_DIR).as_posix(),
        "bytes": len(data),
        "mime": mime,
        "width": None,
        "height": None,
        "duration_ms": None,
        "thumb_path": None,
    }
    if kind == "image" or mime.startswith("image/"):
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                record["width"], record["height"] = image.size
                record["thumb_path"] = _save_image_thumb(image, path).relative_to(config.DATA_DIR).as_posix()
        except Exception:  # pragma: no cover - defensive for exotic formats
            pass
    elif kind == "audio" or mime.startswith("audio/"):
        info = probe_audio(path)
        if info.get("duration_ms"):
            record["duration_ms"] = info["duration_ms"]
        elif ext == ".wav":
            try:
                with wave.open(io.BytesIO(data), "rb") as wf:
                    rate = wf.getframerate() or 16000
                    record["duration_ms"] = max(100, int(wf.getnframes() * 1000 / rate))
            except Exception:
                pass
    else:
        info = probe_video(path)
        record.update({k: v for k, v in info.items() if v})
        poster = video_poster(path)
        if poster and poster.is_file():
            record["thumb_path"] = poster.relative_to(config.DATA_DIR).as_posix()
    return record


def save_upload(filename: str, data: bytes, mime: str | None = None) -> dict[str, Any]:
    raw_suffix = Path(filename or "").suffix.lower()
    sniffed = sniff_mime(data)
    if sniffed != "application/octet-stream":
        mime = sniffed
    elif not mime or mime == "application/octet-stream":
        mime = AUDIO_MIMES.get(raw_suffix) or VIDEO_MIMES.get(raw_suffix) or sniffed
    elif raw_suffix in AUDIO_MIMES and not mime.startswith("audio/"):
        mime = AUDIO_MIMES[raw_suffix]
    digest = hashlib.sha256(data).hexdigest()[:12]
    allowed_suffixes = set(IMAGE_EXTS.values()) | set(VIDEO_MIMES.keys()) | set(AUDIO_MIMES.keys())
    suffix = (
        IMAGE_EXTS.get(mime)
        or AUDIO_EXTS.get(mime)
        or (raw_suffix if raw_suffix in allowed_suffixes else None)
        or (".mp4" if mime.startswith("video/") else ".bin")
    )
    folder = config.UPLOAD_DIR / f"{datetime.now(UTC):%Y%m}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}-{uuid.uuid4().hex[:6]}{suffix}"
    path.write_bytes(data)
    record: dict[str, Any] = {
        "path": path.relative_to(config.DATA_DIR).as_posix(),
        "bytes": len(data),
        "mime": mime,
        "width": None,
        "height": None,
        "duration_ms": None,
        "thumb_path": None,
        "kind": "image",
    }
    if mime.startswith("image/"):
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                record["width"], record["height"] = image.size
                record["thumb_path"] = _save_image_thumb(image, path).relative_to(config.DATA_DIR).as_posix()
        except Exception:
            pass
    elif mime.startswith("video/"):
        record["kind"] = "video"
        info = probe_video(path)
        record.update({k: v for k, v in info.items() if v})
        poster = video_poster(path)
        if poster and poster.is_file():
            record["thumb_path"] = poster.relative_to(config.DATA_DIR).as_posix()
    elif mime.startswith("audio/") or suffix in AUDIO_MIMES:
        record["kind"] = "audio"
        info = probe_audio(path)
        if info.get("duration_ms"):
            record["duration_ms"] = info["duration_ms"]
    return record


def save_mask(data: bytes, job_id: str) -> str:
    folder = config.UPLOAD_DIR / "masks"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{job_id}.png"
    path.write_bytes(data)
    return path.relative_to(config.DATA_DIR).as_posix()


def _load_png(source: Path) -> Image.Image:
    with Image.open(source) as image:
        if image.width * image.height > 40_000_000 or max(image.size) > 8192:
            raise ValueError("图片超过 4000 万像素或单边 8192 像素")
        image = ImageOps.exif_transpose(image).convert("RGBA")
        return image.copy()


def _trim_dark_borders(crop: Image.Image) -> Image.Image:
    """Trim thin dark divider lines around a sliced storyboard grid cell."""

    width, height = crop.size
    if width < 24 or height < 24:
        return crop
    gray = crop.convert("L")
    px = gray.load()
    if px is None:
        return crop

    # Sample the interior region so genuinely dark frames are never over-trimmed.
    ix0, ix1 = width // 5, max(width // 5 + 1, width - width // 5)
    iy0, iy1 = height // 5, max(height // 5 + 1, height - height // 5)
    step_x = max(1, (ix1 - ix0) // 24)
    step_y = max(1, (iy1 - iy0) // 24)
    inner_vals = [px[x, y] for y in range(iy0, iy1, step_y) for x in range(ix0, ix1, step_x)]
    if not inner_vals:
        return crop
    inner_mean = sum(inner_vals) / len(inner_vals)
    if inner_mean < 48:
        return crop

    max_trim_y = max(2, int(height * 0.03))
    max_trim_x = max(2, int(width * 0.03))

    def _is_dark_row(y: int) -> bool:
        step = max(1, width // 64)
        vals = [px[x, y] for x in range(0, width, step)]
        mean = sum(vals) / len(vals)
        dark_ratio = sum(1 for v in vals if v < 45) / len(vals)
        return mean < 28 and (inner_mean - mean) >= 20 and dark_ratio >= 0.9

    def _is_dark_col(x: int) -> bool:
        step = max(1, height // 64)
        vals = [px[x, y] for y in range(0, height, step)]
        mean = sum(vals) / len(vals)
        dark_ratio = sum(1 for v in vals if v < 45) / len(vals)
        return mean < 28 and (inner_mean - mean) >= 20 and dark_ratio >= 0.9

    top = 0
    while top < max_trim_y and _is_dark_row(top):
        top += 1
    bottom = height
    while height - bottom < max_trim_y and bottom > top + 16 and _is_dark_row(bottom - 1):
        bottom -= 1
    left = 0
    while left < max_trim_x and _is_dark_col(left):
        left += 1
    right = width
    while width - right < max_trim_x and right > left + 16 and _is_dark_col(right - 1):
        right -= 1

    if top == 0 and left == 0 and bottom == height and right == width:
        return crop
    return crop.crop((left, top, right, bottom))


def split_image(
    source: Path,
    rows: int,
    columns: int,
    cells: list[int],
    *,
    trim_borders: bool = False,
) -> list[tuple[int, bytes]]:
    image = _load_png(source)
    width, height = image.size
    if width < columns or height < rows:
        raise ValueError("图片尺寸不足以拆分成所选行列")
    result: list[tuple[int, bytes]] = []
    for index in cells:
        row, column = divmod(index, columns)
        left = column * width // columns
        right = (column + 1) * width // columns
        top = row * height // rows
        bottom = (row + 1) * height // rows
        crop = image.crop((left, top, right, bottom))
        if trim_borders:
            crop = _trim_dark_borders(crop)
        buffer = io.BytesIO()
        crop.save(buffer, "PNG")
        result.append((index, buffer.getvalue()))
    return result


def upscale_image(source: Path, factor: int) -> tuple[bytes, int, int]:
    image = _load_png(source)
    width, height = image.width * factor, image.height * factor
    if width * height > 64_000_000 or max(width, height) > 8192:
        raise ValueError("放大后超过 6400 万像素或单边 8192 像素")
    resized = image.resize((width, height), Image.LANCZOS)
    buffer = io.BytesIO()
    resized.save(buffer, "PNG")
    return buffer.getvalue(), width, height


def resolve_media(rel_path: str) -> Path | None:
    """Return an absolute path only when it stays below allowed media directories."""
    if not rel_path:
        return None
    candidate = (config.DATA_DIR / rel_path).resolve() if not Path(rel_path).is_absolute() else Path(rel_path).resolve()
    allowed_dirs = (
        config.MEDIA_DIR.resolve(),
        config.UPLOAD_DIR.resolve(),
        config.THUMB_DIR.resolve(),
        config.EXPORT_DIR.resolve(),
    )
    if not any(candidate == root or root in candidate.parents for root in allowed_dirs):
        return None
    return candidate if candidate.is_file() else None


def delete_files(*paths: str | None) -> None:
    for rel in paths:
        if not rel:
            continue
        target = resolve_media(rel)
        if target and target.exists():
            try:
                target.unlink()
            except OSError:
                pass


_DISK_CACHE: tuple[float, dict[str, int]] | None = None
_DISK_CACHE_TTL = 30.0


def disk_usage(*, force: bool = False) -> dict[str, int]:
    global _DISK_CACHE
    now = time.monotonic()
    if not force and _DISK_CACHE is not None and (now - _DISK_CACHE[0]) < _DISK_CACHE_TTL:
        return dict(_DISK_CACHE[1])
    total = 0
    media = 0
    for path in config.DATA_DIR.rglob("*"):
        if path.is_file():
            try:
                size = path.stat().st_size
            except OSError:
                continue
            total += size
            if config.MEDIA_DIR in path.parents:
                media += size
    result = {"total": total, "media": media}
    _DISK_CACHE = (now, result)
    return dict(result)


def free_space(path: Path = config.DATA_DIR) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0
