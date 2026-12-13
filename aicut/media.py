"""素材接入与视听解析：远程下载、探测、音频 PCM、镜头切分、能量分析。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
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


def download_video(url: str, dest: Path, cfg: Config, tracer: Tracer) -> dict[str, Any]:
    """流式下载远程视频，边下边算哈希，带体积上限与超时；本地文件直接接入。

    本机存在系统代理，访问回环地址必须绕过代理，否则会得到 502。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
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
def probe(path: Path, cfg: Config, tracer: Tracer) -> dict[str, Any]:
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
    with tracer.span("probe", "ffprobe", budget_s=cfg.budget.probe_s) as sp:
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
        info = {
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
