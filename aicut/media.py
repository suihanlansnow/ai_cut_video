"""素材接入与视听解析：远程下载、探测、音频 PCM、镜头切分、能量分析。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from .config import Config
from .tracing import Tracer


# ---------------------------------------------------------------- 下载
def _is_loopback(url: str) -> bool:
    return "://127.0.0.1" in url or "://localhost" in url or "://[::1]" in url


def resolve_local_path(url: str) -> Path | None:
    """识别本地文件输入（普通路径或 file:// URI），不是本地路径则返回 None。"""
    raw = url[7:] if url.lower().startswith("file://") else url
    if not url.lower().startswith("file://") and re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        return None
    p = Path(raw)
    return p if p.is_file() else None


MEDIA_SUFFIXES = {".vob", ".mpg", ".mpeg", ".ts", ".m2ts", ".mp4", ".mkv", ".mov", ".avi", ".webm"}


def resolve_parts(source: str) -> list[Path]:
    """把目录、通配符或 DVD 分片解析成按序拼接的文件列表；非分片输入返回空列表。

    DVD 的几份 VOB 是同一码流的连续片段，只取其中一份会丢掉另外部分，
    所以传入单个 .VOB 时自动补齐同目录的其它分片。
    """
    raw = source[7:] if source.lower().startswith("file://") else source
    raw = raw.strip()
    if not raw:
        return []
    if not source.lower().startswith("file://") and re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        return []
    if re.search(r"[*?]", raw):
        pattern = Path(raw)
        base = pattern.parent if str(pattern.parent) not in ("", ".") else Path(".")
        try:
            found = sorted(base.glob(pattern.name))
        except (OSError, ValueError):
            return []
    else:
        path = Path(raw)
        if path.is_dir():
            found = sorted(path.iterdir())
        elif path.is_file() and path.suffix.lower() == ".vob":
            found = sorted(path.parent.glob("*.vob"))
        else:
            return []
    files = [f for f in found if f.is_file() and f.suffix.lower() in MEDIA_SUFFIXES]
    return files if len(files) > 1 else []


def _concat_parts(parts: list[Path], dest: Path, cfg: Config, tracer: Tracer) -> dict[str, Any]:
    """把 DVD 分片按序无损拼接成一个 TS，得到连续时间轴后再进流水线。"""
    target = dest.with_suffix(".ts")
    list_file = target.with_suffix(".concat.txt")
    list_file.write_text(
        "".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8"
    )
    started = time.perf_counter()
    with tracer.span("download", "vob_concat", budget_s=cfg.budget.download_s, parts=len(parts)) as sp:
        proc = subprocess.run(
            [
                cfg.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-c", "copy", "-fflags", "+genpts", str(target),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0 or not target.exists():
            raise RuntimeError(f"DVD 分片拼接失败：{proc.stderr.strip()[:400]}")
        list_file.unlink(missing_ok=True)
        sha = hashlib.sha256()
        with target.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                sha.update(chunk)
        size = target.stat().st_size
        sp.attrs.update({"names": [p.name for p in parts], "bytes": size, "source": "dvd_concat"})
    return {
        "path": str(target),
        "bytes": size,
        "sha256": sha.hexdigest(),
        "content_type": "local/vob-concat",
        "download_s": round(time.perf_counter() - started, 2),
    }


def download_video(url: str, dest: Path, cfg: Config, tracer: Tracer) -> dict[str, Any]:
    """流式下载远程视频，边下边算哈希，带体积上限与超时；本地文件直接接入。

    本机存在系统代理，访问回环地址必须绕过代理，否则会得到 502。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    parts = resolve_parts(url)
    if parts:
        return _concat_parts(parts, dest, cfg, tracer)
    local = resolve_local_path(url)
    if local is not None:
        started = time.perf_counter()
        with tracer.span("download", "local_copy", budget_s=cfg.budget.download_s) as sp:
            if local.resolve() != dest.resolve():
                shutil.copyfile(local, dest)
            data = dest.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            sp.attrs.update({"url": str(local), "bytes": len(data), "source": "local"})
        return {
            "path": str(dest),
            "bytes": len(data),
            "sha256": sha,
            "content_type": "local/file",
            "download_s": round(time.perf_counter() - started, 2),
        }
    max_bytes = cfg.max_download_mb * 1024 * 1024
    sha = hashlib.sha256()
    written = 0
    started = time.perf_counter()
    prefer_no_proxy = _is_loopback(url)
    with tracer.span("download", "http_stream", budget_s=cfg.budget.download_s) as sp:
        errors: list[str] = []
        content_type = ""
        content_length = 0
        for attempt, use_proxy in enumerate((not prefer_no_proxy, prefer_no_proxy)):
            try:
                sha = hashlib.sha256()
                written = 0
                with httpx.Client(
                    trust_env=use_proxy,
                    follow_redirects=True,
                    timeout=httpx.Timeout(60.0, connect=20.0),
                ) as client:
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        content_type = resp.headers.get("content-type", "")
                        total = int(resp.headers.get("content-length") or 0)
                        sp.attrs.update(
                            {
                                "url": url,
                                "content_type": content_type,
                                "content_length": total,
                                "attempt": attempt + 1,
                                "via_proxy": use_proxy,
                            }
                        )
                        with dest.open("wb") as f:
                            for chunk in resp.iter_bytes(1024 * 256):
                                if not chunk:
                                    continue
                                written += len(chunk)
                                if written > max_bytes:
                                    raise ValueError(f"文件超过下载上限 {cfg.max_download_mb}MB")
                                sha.update(chunk)
                                f.write(chunk)
                errors = []
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{'代理' if use_proxy else '直连'}：{type(exc).__name__} {exc}")
        if errors:
            # 失败时清理半成品，避免后续误用残缺文件
            dest.unlink(missing_ok=True)
            raise RuntimeError("视频下载失败｜" + "；".join(errors))
        elapsed = time.perf_counter() - started
        sp.attrs.update(
            {
                "bytes": written,
                "sha256": sha.hexdigest(),
                "speed_mbps": round(written / 1024 / 1024 / max(elapsed, 1e-6), 2),
            }
        )
    return {
        "path": str(dest),
        "bytes": written,
        "sha256": sha.hexdigest(),
        "content_type": content_type,
        "download_s": round(elapsed, 2),
    }


# ---------------------------------------------------------------- 探测
def probe_info(path: Path, cfg: Config) -> dict[str, Any]:
    """只用 ffprobe 读取容器与流信息，不依赖 tracer。

    素材入库时的「基础信息」就靠它：几毫秒出时长/分辨率/帧率/音轨，不占 GPU。
    """
    cmd = [
        cfg.ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    out = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.probe_s
    )
    if out.returncode != 0:
        raise RuntimeError(f"ffprobe 失败：{out.stderr[-500:]}")
    data = json.loads(out.stdout)
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "duration": float(fmt.get("duration") or 0.0),
        "size": int(fmt.get("size") or 0),
        "bit_rate": int(fmt.get("bit_rate") or 0),
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
        "fps": _parse_fps(video.get("avg_frame_rate") if video else None),
        "video_codec": video.get("codec_name") if video else None,
        "has_audio": audio is not None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "audio_sample_rate": int(audio.get("sample_rate") or 0) if audio else 0,
    }


def probe(path: Path, cfg: Config, tracer: Tracer) -> dict[str, Any]:
    with tracer.span("probe", "ffprobe", budget_s=cfg.budget.probe_s) as sp:
        info = probe_info(path, cfg)
        sp.attrs.update(
            {
                "duration_s": round(info["duration"], 2),
                "resolution": f"{info['width']}x{info['height']}",
                "fps": info["fps"],
                "has_audio": info["has_audio"],
            }
        )
    return info


def _parse_fps(raw: str | None) -> float:
    if not raw or "/" not in raw:
        return 0.0
    num, den = raw.split("/", 1)
    try:
        return round(float(num) / float(den), 3) if float(den) else 0.0
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- 音频 PCM
def extract_pcm(path: Path, cfg: Config, tracer: Tracer, sample_rate: int = 16000) -> np.ndarray:
    """抽取单声道 PCM（int16），用于停顿/能量/语速分析。"""
    cmd = [
        cfg.ffmpeg,
        "-v",
        "error",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-",
    ]
    with tracer.span("audio_extract", "pcm_decode", budget_s=cfg.budget.audio_s, sample_rate=sample_rate) as sp:
        out = subprocess.run(
            cmd, capture_output=True, timeout=cfg.budget.audio_s
        )
        if out.returncode != 0:
            raise RuntimeError(f"音频抽取失败：{out.stderr.decode('utf-8', 'replace')[-500:]}")
        samples = np.frombuffer(out.stdout, dtype=np.int16)
        sp.attrs.update(
            {
                "samples": int(samples.size),
                "duration_s": round(samples.size / sample_rate, 2),
                "rms": round(float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))), 2) if samples.size else 0.0,
            }
        )
    return samples


def frame_energy(samples: np.ndarray, sample_rate: int, hop_ms: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """按 hop 计算 RMS 能量（dBFS）。"""
    hop = max(int(sample_rate * hop_ms / 1000), 1)
    if samples.size < hop:
        return np.array([], dtype=np.float32), np.array([], dtype=np.float32)
    n = samples.size // hop
    frames = samples[: n * hop].astype(np.float32).reshape(n, hop)
    rms = np.sqrt(np.mean(frames**2, axis=1) + 1e-9)
    db = 20 * np.log10(np.maximum(rms, 1e-6) / 32768.0)
    times = (np.arange(n) * hop + hop / 2) / sample_rate
    return times, db.astype(np.float32)


def detect_pauses(
    times: np.ndarray,
    db: np.ndarray,
    threshold_db: float = -38.0,
    min_pause_s: float = 0.35,
) -> list[tuple[float, float, float]]:
    """从能量序列里找停顿区间，返回 [(start, end, duration)]。"""
    if db.size == 0:
        return []
    quiet = db < threshold_db
    pauses: list[tuple[float, float, float]] = []
    i = 0
    n = quiet.size
    step = float(times[1] - times[0]) if times.size > 1 else 0.02
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            start = float(times[i] - step / 2)
            end = float(times[min(j, n - 1)] + step / 2)
            dur = end - start
            if dur >= min_pause_s:
                pauses.append((max(start, 0.0), end, dur))
            i = j
        else:
            i += 1
    return pauses


def estimate_bpm(samples: np.ndarray, sample_rate: int, max_seconds: float = 240.0) -> float:
    """用能量包络自相关粗估 BPM，只用于节奏参考，不追求精确。"""
    if samples.size == 0:
        return 0.0
    limit = int(min(samples.size, sample_rate * max_seconds))
    hop = max(int(sample_rate * 0.02), 1)
    n = limit // hop
    if n < 100:
        return 0.0
    frames = samples[: n * hop].astype(np.float32).reshape(n, hop)
    env = np.sqrt(np.mean(frames**2, axis=1) + 1e-9)
    env = env - env.mean()
    if not np.any(env):
        return 0.0
    spec = np.fft.rfft(env, n=2 * n)
    corr = np.fft.irfft(np.abs(spec) ** 2)[:n]
    min_lag = int(60 / 200 / 0.02)  # 200 BPM
    max_lag = int(60 / 60 / 0.02)  # 60 BPM
    if max_lag >= corr.size:
        return 0.0
    lag = int(np.argmax(corr[min_lag:max_lag]) + min_lag)
    return round(60.0 / (lag * 0.02), 1) if lag else 0.0


# ---------------------------------------------------------------- 镜头切分
_SCENE_RE = re.compile(r"pts_time:([0-9.]+)")


def detect_scenes(path: Path, cfg: Config, tracer: Tracer, threshold: float = 0.32) -> list[float]:
    """用 ffmpeg scene 分数检测镜头切换点，返回切点时间列表。"""
    cmd = [
        cfg.ffmpeg,
        "-v",
        "info",
        "-i",
        str(path),
        "-filter:v",
        f"select='gt(scene,{threshold})',showinfo",
        "-an",
        "-f",
        "null",
        "-",
    ]
    with tracer.span("scene", "ffmpeg_scene", budget_s=cfg.budget.scene_s, threshold=threshold) as sp:
        out = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.scene_s
        )
        cuts = sorted({round(float(m), 3) for m in _SCENE_RE.findall(out.stderr)})
        sp.attrs.update({"cuts": len(cuts), "threshold": threshold})
    return cuts


# ---------------------------------------------------------------- 视觉采样
def sample_frames(
    path: Path,
    cfg: Config,
    tracer: Tracer,
    info: dict[str, Any],
    max_frames: int = 4000,
) -> tuple[np.ndarray, np.ndarray]:
    """一次解码把全片压成低分辨率帧序列，返回 (times, frames[n,h,w,3])。

    只用于画面变化分析：2fps / 160px 下 10 分钟素材约 1200 帧、内存 20MB 左右。
    """
    vcfg = cfg.vision
    fps = float(vcfg.sample_fps)
    width = int(vcfg.sample_width)
    duration = float(info.get("duration") or 0.0)
    src_w = int(info.get("width") or 0)
    src_h = int(info.get("height") or 0)
    if fps <= 0 or duration <= 0 or src_w <= 0 or src_h <= 0:
        return np.zeros(0, dtype=np.float32), np.zeros((0, 1, 1, 3), dtype=np.uint8)
    # 超长素材自动降采样率，避免帧序列把内存打满
    if duration * fps > max_frames:
        fps = max(round(max_frames / duration, 3), 0.1)
    height = max(2, int(round(src_h * width / src_w / 2)) * 2)
    cmd = [
        cfg.ffmpeg,
        "-v",
        "error",
        "-i",
        str(path),
        "-an",
        "-vf",
        f"fps={fps},scale={width}:{height}",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    with tracer.span(
        "visual_sample", "ffmpeg_rawvideo", budget_s=cfg.budget.vision_s, fps=fps, width=width
    ) as sp:
        out = subprocess.run(cmd, capture_output=True, timeout=cfg.budget.vision_s)
        if out.returncode != 0:
            raise RuntimeError(f"视觉采样失败：{out.stderr.decode('utf-8', 'replace')[-500:]}")
        frame_bytes = width * height * 3
        buf = np.frombuffer(out.stdout, dtype=np.uint8)
        n = buf.size // frame_bytes if frame_bytes else 0
        frames = buf[: n * frame_bytes].reshape(n, height, width, 3)
        times = ((np.arange(n, dtype=np.float32) + 0.5) / np.float32(fps)).astype(np.float32)
        sp.attrs.update({"frames": int(n), "fps": fps, "resolution": f"{width}x{height}"})
    return times, frames


def frame_stats(times: np.ndarray, frames: np.ndarray) -> dict[str, np.ndarray]:
    """逐帧统计亮度/细节/饱和度/帧间差与颜色直方图，作为视觉边界信号。"""
    n = int(frames.shape[0])
    empty = {
        "brightness": np.zeros(n, dtype=np.float32),
        "detail": np.zeros(n, dtype=np.float32),
        "saturation": np.zeros(n, dtype=np.float32),
        "motion": np.zeros(n, dtype=np.float32),
        "hist": np.zeros((n, 48), dtype=np.float32),
    }
    if n == 0:
        return empty
    gray = frames.astype(np.float32).mean(axis=3)
    brightness = gray.mean(axis=(1, 2)) / 255.0
    detail = np.clip(gray.std(axis=(1, 2)) / 64.0, 0.0, 1.0)
    saturation = (
        frames.max(axis=3).astype(np.float32) - frames.min(axis=3).astype(np.float32)
    ).mean(axis=(1, 2)) / 255.0
    motion = np.zeros(n, dtype=np.float32)
    if n > 1:
        motion[1:] = np.abs(np.diff(gray, axis=0)).mean(axis=(1, 2)) / 32.0
    motion = np.clip(motion, 0.0, 1.0)
    hist = np.zeros((n, 48), dtype=np.float32)
    for i in range(n):
        for c in range(3):
            counts, _ = np.histogram(frames[i, :, :, c], bins=16, range=(0, 256))
            total = float(counts.sum()) or 1.0
            hist[i, c * 16 : (c + 1) * 16] = counts / total
    return {
        "brightness": brightness.astype(np.float32),
        "detail": detail.astype(np.float32),
        "saturation": saturation.astype(np.float32),
        "motion": motion,
        "hist": hist,
    }


def visual_cuts(
    times: np.ndarray,
    stats: dict[str, np.ndarray],
    hist_threshold: float = 0.22,
    brightness_threshold: float = 0.12,
) -> list[float]:
    """从采样帧里补检镜头切点。

    ffmpeg 的 scene/scdet 依赖亮度方差的块统计，纯色卡片、PPT、录屏这类
    低细节画面的翻页常常得分接近 0，只靠它会漏掉大量真实切换。这里用颜色
    直方图距离与亮度跳变兜底，精度受采样率限制（2fps 下约 ±0.5s）。
    """
    n = int(times.size)
    if n < 2:
        return []
    hist = stats["hist"]
    bright = stats["brightness"]
    cuts: list[float] = []
    for i in range(n - 1):
        a = hist[i]
        b = hist[i + 1]
        na = float(np.linalg.norm(a))
        nb = float(np.linalg.norm(b))
        sim = float(np.dot(a, b) / (na * nb)) if na > 0 and nb > 0 else 0.0
        jump = abs(float(bright[i + 1]) - float(bright[i]))
        if (1.0 - sim) >= hist_threshold or jump >= brightness_threshold:
            cuts.append(round(float(times[i + 1]), 3))
    return cuts


def attach_unit_stats(units: list[dict[str, Any]], times: np.ndarray, stats: dict[str, np.ndarray]) -> None:
    """把逐帧统计聚合到镜头单元上，供边界打分与规则描述使用。"""
    n = int(times.size)
    for u in units:
        if n == 0:
            u.update({"brightness": 0.0, "detail": 0.0, "saturation": 0.0, "motion": 0.0})
            u["hist"] = np.zeros(48, dtype=np.float32)
            u["tokens"] = set()
            continue
        mask = (times >= u["start"]) & (times < u["end"])
        if not mask.any():
            mask = np.zeros(n, dtype=bool)
            mask[int(np.argmin(np.abs(times - (u["start"] + u["end"]) / 2)))] = True
        u["brightness"] = float(stats["brightness"][mask].mean())
        u["detail"] = float(stats["detail"][mask].mean())
        u["saturation"] = float(stats["saturation"][mask].mean())
        u["motion"] = float(stats["motion"][mask].mean())
        u["hist"] = stats["hist"][mask].mean(axis=0)
        u["samples"] = int(mask.sum())
        u["tokens"] = set()


def extract_frame(
    path: Path,
    t: float,
    out_path: Path,
    cfg: Config,
    tracer: Tracer,
) -> Path | None:
    """按时间点抽单帧 JPG，供 OCR 与人工抽检。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        cfg.ffmpeg,
        "-v",
        "error",
        "-ss",
        f"{max(t, 0.0):.3f}",
        "-i",
        str(path),
        "-frames:v",
        "1",
        "-vf",
        f"scale={cfg.vision.frame_width}:-2",
        "-q:v",
        "3",
        "-y",
        str(out_path),
    ]
    with tracer.span("visual_frame", "ffmpeg_image", budget_s=cfg.budget.vision_s, t=round(t, 3)):
        out = subprocess.run(cmd, capture_output=True, timeout=cfg.budget.vision_s)
    if out.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
        return None
    return out_path


_OCR_LOCK = threading.Lock()
_OCR_ENGINE: Any = None
_OCR_FAILED = False


def _get_ocr_engine() -> Any:
    """懒加载 RapidOCR（CPU + onnxruntime），缺失时返回 None 而不是阻断作业。"""
    global _OCR_ENGINE, _OCR_FAILED
    if _OCR_ENGINE is not None or _OCR_FAILED:
        return _OCR_ENGINE
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        _OCR_ENGINE = RapidOCR()
    except Exception:  # noqa: BLE001
        _OCR_FAILED = True
        _OCR_ENGINE = None
    return _OCR_ENGINE


def _ocr_tokens(text: str) -> set[str]:
    tokens: set[str] = set(re.findall(r"[a-zA-Z0-9]{2,}", text.lower()))
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def ocr_image(img_path: Path, cfg: Config) -> dict[str, Any]:
    """识别单帧文字，返回 {text, lines, ok}；引擎缺失时 ok=False。"""
    engine = _get_ocr_engine()
    if engine is None:
        return {"ok": False, "text": "", "lines": [], "error": "rapidocr 未安装"}
    with _OCR_LOCK:
        result, _ = engine(str(img_path))
    lines: list[dict[str, Any]] = []
    for item in result or []:
        try:
            _box, text, score = item[0], item[1], float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if score < cfg.vision.ocr_min_conf or not str(text).strip():
            continue
        lines.append({"text": str(text).strip(), "score": round(score, 3)})
    return {"ok": True, "text": " ".join(x["text"] for x in lines), "lines": lines}


def ocr_units(
    path: Path,
    units: list[dict[str, Any]],
    cfg: Config,
    tracer: Tracer,
    frames_dir: Path,
) -> dict[str, Any]:
    """对每个镜头单元抽一帧做 OCR，把文字与词元挂到单元上。"""
    stats = {"enabled": cfg.vision.ocr_enabled, "frames": 0, "texts": 0, "skipped": 0}
    if not cfg.vision.ocr_enabled:
        stats["reason"] = "已关闭 OCR"
        return stats
    engine = _get_ocr_engine()
    if engine is None:
        stats["reason"] = "rapidocr 未安装"
        tracer.log("visual_ocr_unavailable", note="缺少 rapidocr_onnxruntime，退化为纯画面统计")
        return stats
    deadline = time.perf_counter() + cfg.budget.vision_s
    with tracer.span("visual_ocr", "rapidocr", budget_s=cfg.budget.vision_s, units=len(units)) as sp:
        for u in units:
            if stats["frames"] >= cfg.vision.ocr_max_units or time.perf_counter() > deadline:
                stats["skipped"] += 1
                u["ocr_skipped"] = True
                continue
            mid = (u["start"] + u["end"]) / 2
            img = extract_frame(path, mid, frames_dir / f"{u['block_id']}.jpg", cfg, tracer)
            if img is None:
                stats["skipped"] += 1
                continue
            got = ocr_image(img, cfg)
            u["frame"] = str(img)
            u["frame_t"] = round(mid, 3)
            u["text"] = got["text"]
            u["ocr_lines"] = got["lines"]
            u["tokens"] = _ocr_tokens(got["text"])
            stats["frames"] += 1
            if got["text"]:
                stats["texts"] += 1
        sp.attrs.update(stats)
    return stats

