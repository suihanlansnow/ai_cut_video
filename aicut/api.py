"""HTTP 服务：提交远程链接，异步跑完整混剪，并对外暴露与客户端 SQLite 同构的资源接口。

数据落地：`<工程根>/work/mixcut.db`（与 Flutter 客户端共用同一份库）。
接口规范见 `docs/SQLite数据接口文档.md`。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import media, understand
from .config import load_config
from .llm import LLMClient
from .pipeline import (
    SEGMENT_MODE_LABELS,
    TEMPLATE_LABELS,
    run_pipeline,
    run_pipeline_from_analysis,
)
from .store import (
    STAGE_KEYS,
    STAGE_LABELS,
    STAGE_META,
    Store,
    now_label,
)
from .tracing import Tracer, aggregate_stats, new_run_id, read_trace

app = FastAPI(title="AI 智能混剪", version="0.2.0")

_cfg = load_config()
_store = Store(Path(_cfg.work_dir) / "mixcut.db")
# 只能串行：一次运行会占满 GPU（whisper + 7B），并发会互相抢显存导致双双失败
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aicut")
_jobs: Dict[str, Dict[str, Any]] = {}
_jobs_max = 50
_lock = threading.Lock()

# 客户端阶段名 ← 流水线 notify / trace 的 stage 名
NOTIFY_STAGE = {
    "llm_ready": "llm_probe",
    "download": "download",
    "downloaded": "download",
    "probe": "probe",
    "audio": "audio",
    "scene": "scene",
    "asr": "asr",
    "segment": "segment",
    "describe": "describe",
    "describe_repair": "describe",
    "outline": "outline",
    "recall": "outline",
    "timeline": "timeline",
    "render": "render",
}

# 统计聚合里的 stage 名 → 客户端 11 个阶段
LATENCY_GROUPS = {
    "llm_probe": ["llm_probe", "llm_ready"],
    "download": ["download"],
    "probe": ["probe"],
    "audio": ["audio"],
    "scene": ["scene", "visual_sample", "visual_frame"],
    "asr": ["asr"],
    "segment": ["segment"],
    "describe": [
        "describe",
        "describe_batch",
        "describe_retry",
        "describe_repair",
        "describe_visual",
        "describe_visual_vlm",
        "describe_visual_batch",
        "visual_ocr",
    ],
    "outline": ["outline", "recall"],
    "timeline": ["timeline", "timeline_validate"],
    "render": ["render_clip", "render_assemble"],
}

# 复用素材已有分析结果出片时，这些阶段不用再跑（分段与理解直接取产物）
ANALYSIS_STAGES = {"download", "probe", "audio", "scene", "asr", "segment", "describe"}
# 只做分析时跳过的出片阶段
EDIT_STAGES = {"outline", "timeline", "render"}

ARTIFACT_DESC = {
    "input.json": "运行输入与配置快照",
    "probe.json": "视频规格",
    "audio.json": "停顿数、停顿总时长、BPM、能量帧数",
    "shots.json": "镜头切点",
    "asr.json": "语种、词块（词级时间戳）",
    "segments.json": "分段 + 边界分数",
    "descriptions.json": "分段理解（含 coverage）",
    "visual.json": "视觉分支：镜头单元数、采样帧、OCR 统计",
    "frames/": "视觉分支抽帧（OCR 与抽检）",
    "manifest.json": "运行清单",
    "latency.json": "分阶段耗时 / 预算 / 吞吐 / 降级",
    "trace.jsonl": "全链路 span",
    "outline.json": "叙事主线",
    "timeline.json": "最终时间轴",
    "output.mp4": "成片",
}

# 配置项 → 环境变量（PATCH 后写入 os.environ，下一次作业重新 load_config 生效）
ENV_MAP = {
    "LLM_ENABLED": "AICUT_LLM_ENABLED",
    "LLM_HOST": "AICUT_LLM_HOST",
    "LLM_MODEL": "AICUT_LLM_MODEL",
    "LLM_MODEL_OUTLINE": "AICUT_LLM_MODEL_OUTLINE",
    "LLM_DESCRIBE_WORKERS": "AICUT_LLM_DESCRIBE_WORKERS",
    "LLM_NUM_CTX": "AICUT_LLM_NUM_CTX",
    "LLM_NUM_PREDICT": "AICUT_LLM_NUM_PREDICT",
    "LLM_TEMPERATURE": "AICUT_LLM_TEMPERATURE",
    "LLM_KEEP_ALIVE": "AICUT_LLM_KEEP_ALIVE",
    "LLM_TRUST_ENV_PROXY": "AICUT_LLM_TRUST_ENV_PROXY",
    "LLM_MAX_RETRIES": "AICUT_LLM_MAX_RETRIES",
    "LLM_TIMEOUT": "AICUT_LLM_TIMEOUT",
    "ASR_MODEL_SIZE": "AICUT_ASR_MODEL",
    "ASR_DEVICE": "AICUT_ASR_DEVICE",
    "ASR_COMPUTE_TYPE": "AICUT_ASR_COMPUTE",
    "ASR_LANGUAGE": "AICUT_ASR_LANG",
    "ASR_BEAM_SIZE": "AICUT_ASR_BEAM",
    "ASR_VAD_FILTER": "AICUT_ASR_VAD",
    "SEGMENT_MIN_SEGMENT_S": "AICUT_SEG_MIN",
    "SEGMENT_MAX_SEGMENT_S": "AICUT_SEG_MAX",
    "SEGMENT_MIN_SENTENCES": "AICUT_SEG_MIN_SENTENCES",
    "RENDER_TARGET_DURATION_S": "AICUT_EDIT_TARGET",
    "RENDER_CANDIDATES_PER_BEAT": "AICUT_EDIT_TOPK",
    "RENDER_MAX_BLOCKS_TOTAL": "AICUT_EDIT_MAX_BLOCKS",
    "RENDER_SAME_SOURCE_STREAK_S": "AICUT_EDIT_STREAK",
    "RENDER_FPS": "AICUT_RENDER_FPS",
    "RENDER_CRF": "AICUT_RENDER_CRF",
    "RENDER_PRESET": "AICUT_RENDER_PRESET",
    "RENDER_ENCODER": "AICUT_RENDER_ENCODER",
    "RENDER_NVENC_PRESET": "AICUT_RENDER_NVENC_PRESET",
    "RENDER_NVENC_CQ": "AICUT_RENDER_NVENC_CQ",
    "RENDER_CLIP_WORKERS": "AICUT_RENDER_CLIP_WORKERS",
    "RENDER_FAST_CUTS": "AICUT_RENDER_FAST_CUTS",
    "RENDER_PARALLEL_AV": "AICUT_RENDER_PARALLEL_AV",
    "RENDER_SCALE_MODE": "AICUT_RENDER_SCALE_MODE",
    "RENDER_LOUDNESS_LUFS": "AICUT_RENDER_LUFS",
    "RENDER_HANDLE_MS": "AICUT_RENDER_HANDLE_MS",
    "VIS_MIN": "AICUT_VIS_MIN",
    "VIS_MAX": "AICUT_VIS_MAX",
    "VIS_MIN_UNITS": "AICUT_VIS_MIN_UNITS",
    "VIS_SAMPLE_FPS": "AICUT_VIS_SAMPLE_FPS",
    "VIS_OCR": "AICUT_VIS_OCR",
    "VIS_OCR_MAX_UNITS": "AICUT_VIS_OCR_MAX_UNITS",
    "VIS_VLM": "AICUT_VIS_VLM",
    "VIS_VLM_MODEL": "AICUT_VIS_VLM_MODEL",
    "VIS_VLM_FRAMES": "AICUT_VIS_VLM_FRAMES",
    "VIS_VLM_MAX_SEGMENTS": "AICUT_VIS_VLM_MAX_SEGMENTS",
}


# ─────────────────────────── 通用工具 ───────────────────────────


def _time_label(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0))
    m, s = divmod(int(round(seconds)), 60)
    return f"{m:02d}:{s:02d}"


def _ratio_checked(ratio: str) -> str:
    if ratio not in {"16:9", "9:16"}:
        raise HTTPException(status_code=400, detail="ratio 仅支持 16:9 / 9:16")
    return ratio


def _source_usable(source: str) -> bool:
    """提前判断素材地址能否接入，避免一路走到下载阶段才报 httpx 协议错误。"""
    if source.startswith(("http://", "https://")):
        return True
    if media.resolve_local_path(source) is not None:
        return True
    return bool(media.resolve_parts(source))


def _job_view(job_id: str, with_children: bool = True) -> Optional[Dict[str, Any]]:
    job = _store.job_get(job_id)
    if not job:
        return None
    if with_children:
        job["stages"] = _store.stages(job_id)
        job["artifacts"] = _store.artifacts(job_id)
    with _lock:
        memory = _jobs.get(job_id)
    if memory:
        # 逐阶段进度只给最近若干条：ASR 这类长阶段会持续上报
        job["progress"] = memory.get("progress", [])[-40:]
        job["stage_started"] = memory.get("stage_started", {})
        job["running_stage"] = memory.get("running_stage")
    return job


def _require_job(job_id: str) -> Dict[str, Any]:
    job = _job_view(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job 不存在")
    return job


def _prune_jobs() -> None:
    """只保留最近 50 条已结束的作业状态，避免内存无限增长。"""
    with _lock:
        overflow = len(_jobs) - _jobs_max
        if overflow <= 0:
            return
        finished = [jid for jid, j in _jobs.items() if j["status"] in {"success", "failed"}]
        for jid in finished[:overflow]:
            _jobs.pop(jid, None)


# ─────────────────────────── 请求模型 ───────────────────────────


class JobRequest(BaseModel):
    url: Optional[str] = Field(None, description="远程视频直链")
    source: Optional[str] = Field(None, description="url 的等价字段")
    source_id: Optional[str] = Field(None, description="复用素材库已有分析结果出片")
    segment_indexes: Optional[List[int]] = Field(
        None, description="参与出片的分段下标；为空表示使用全部分段"
    )
    instruction: str = Field("", description="用户剪辑意图（可选，模板已给出默认方向）")
    target_duration: Optional[float] = Field(None, description="目标时长（秒）")
    ratio: str = Field("9:16")
    must_include: List[str] = Field(default_factory=list)
    no_edit: bool = Field(False, description="仅分段+理解，不出成片")
    narration: bool = Field(False, description="生成旁白")
    source_type: Optional[str] = Field(None, description="url / local / dvd")
    template: str = Field("auto", description="成片模板：talk/review/vlog/music/wedding/highlight/auto")
    segment_mode: str = Field("auto", description="分段策略：auto/speech/visual")


class SourceRequest(BaseModel):
    name: str
    path: str
    type: str = "local"
    id: Optional[str] = Field(None, description="上传时客户端已生成并用于落盘命名的素材 ID")


class SegmentRequest(BaseModel):
    idx: Optional[int] = None
    time: str = ""
    dur: float = 0
    title: str = ""
    summary: str = ""
    coverage: float = 0
    roles: List[str] = Field(default_factory=list)
    signals: Dict[str, float] = Field(default_factory=dict)
    rating: int = 0


class StageRequest(BaseModel):
    stage_key: str
    status: str = "pend"
    dur: Optional[float] = None


class ArtifactRequest(BaseModel):
    name: str
    desc: str = ""
    is_output: bool = False


class ConfigPatch(BaseModel):
    value: str


class SettingValue(BaseModel):
    value: str


class RepairRequest(BaseModel):
    threshold: float = 0.7
    indices: Optional[List[int]] = None


# ─────────────────────────── 健康检查 ───────────────────────────


@app.get("/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "runs_dir": str(_cfg.runs_dir),
        "db": str(_store.path),
        "llm": {"model": _cfg.llm.model, "host": _cfg.llm.host},
        "asr": {"model": _cfg.asr.model_size},
    }


# ─────────────────────────── 素材 ───────────────────────────


def _source_view(src: Dict[str, Any]) -> Dict[str, Any]:
    """老素材没有记分析运行 ID 时补一次：界面据此判断能否直接出片。"""
    if src.get("analysis_run_id"):
        return src
    found = _analysis_dir_for(src, _cfg)
    if not found:
        return src
    patched = _store.source_patch(src["id"], {"analysis_run_id": found.name})
    return patched or src


@app.get("/sources")
def list_sources(
    type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> List[Dict[str, Any]]:
    return [_source_view(s) for s in _store.sources(type, status, limit, offset)]


@app.get("/sources/{source_id}")
def get_source(source_id: str) -> Dict[str, Any]:
    src = _store.source_get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材不存在")
    return _source_view(src)


@app.post("/sources", status_code=201)
def create_source(req: SourceRequest) -> Dict[str, Any]:
    if req.type not in {"url", "local", "dvd"}:
        raise HTTPException(status_code=400, detail="type 仅支持 url / local / dvd")
    source_id = (req.id or "").strip() or f"src_{int(datetime.now().timestamp() * 1000)}"
    return _store.source_upsert(
        {
            "id": source_id,
            "name": req.name,
            "path": req.path,
            "type": req.type,
            "duration_s": None,
            "dur_label": "待探测",
            "res": "待探测",
            "fps": "—",
            "size_label": "—",
            "audio": "—",
            "lang": "—",
            "status": "pending",
            "shots": None,
            "segments_total": 0,
            "avg_seg": None,
            "asr_words": None,
            "asr_blocks": None,
            "asr_rtf": None,
            "note": "上传后待跑流水线",
            "created_at": now_label(),
        }
    )


def _uploads_dir() -> Path:
    d = Path(_cfg.work_dir) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _size_label(size: int) -> str:
    size = max(int(size or 0), 0)
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.2f}GB"
    if size >= 1024 ** 2:
        return f"{size / 1024 ** 2:.0f}MB"
    if size >= 1024:
        return f"{size / 1024:.0f}KB"
    return f"{size}B"


def _audio_label(info: Dict[str, Any]) -> str:
    if not info.get("has_audio"):
        return "无音轨"
    rate = int(info.get("audio_sample_rate") or 0)
    codec = info.get("audio_codec") or "—"
    return f"{rate / 1000:.1f}kHz {codec}" if rate else str(codec)


def _basic_info(source_id: str, path: Path) -> Dict[str, Any]:
    """读基础信息并回写素材行：时长 / 分辨率 / 帧率 / 音轨 / 体积。

    只跑 ffprobe，不碰 GPU，也不产生运行目录，所以上传后可以立刻执行。
    """
    info = media.probe_info(path, _cfg)
    duration = float(info.get("duration") or 0)
    width, height = int(info.get("width") or 0), int(info.get("height") or 0)
    return _store.source_patch(
        source_id,
        {
            "duration_s": duration,
            "dur_label": _time_label(duration) if duration else "—",
            "res": f"{width}×{height}" if width and height else "—",
            "fps": info.get("fps") or "—",
            "audio": _audio_label(info),
            "size_label": _size_label(int(info.get("size") or path.stat().st_size)),
            "note": "基础信息已解析，待分析分段",
        },
    ) or {}


@app.post("/sources/{source_id}/probe")
def probe_source(source_id: str) -> Dict[str, Any]:
    src = _store.source_get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材不存在")
    local = media.resolve_local_path(str(src.get("path") or ""))
    if local is None:
        raise HTTPException(status_code=400, detail="该素材不是本机文件，无法直接解析基础信息")
    return _basic_info(source_id, local) or src


def _source_local(src: Dict[str, Any]) -> Optional[Path]:
    return media.resolve_local_path(str(src.get("path") or ""))


def _span_of(label: str) -> Optional[tuple[float, float]]:
    """解析分段的时间标签 `00:36–01:12`，取出（起点秒，终点秒）。"""
    parts = re.split(r"[–\-~—]", str(label or ""))
    if len(parts) != 2:
        return None
    try:
        def sec(x: str) -> float:
            m, s = x.strip().split(":")
            return float(m) * 60 + float(s)

        a, b = sec(parts[0]), sec(parts[1])
    except (ValueError, TypeError):
        return None
    return (a, b) if b > a else None


def _segment_span(src: Dict[str, Any], index: int) -> Optional[tuple[float, float]]:
    for seg in _store.segments(str(src["id"])):
        if int(seg.get("idx", -1)) == index:
            span = _span_of(str(seg.get("time") or ""))
            if span:
                return span
            start = _sec_of_label(str(seg.get("time") or ""))
            if start is not None:
                return (start, start + float(seg.get("dur") or 0))
    return None


def _sec_of_label(label: str) -> Optional[float]:
    span = _span_of(label)
    return span[0] if span else None


# 系统（Media Foundation）自带解码器的编码；其余编码内嵌播放器只有声音没画面
PLAYABLE_CODECS = {"h264", "avc1"}


def _video_codec(path: Path) -> str:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return (out.stdout or "").strip().lower()


def _playable_copy(path: Path, source_id: str, tag: str) -> Path:
    """把系统解不了的编码转成 H.264，转好的副本按需缓存，避免每次预览都重转。"""
    codec = _video_codec(path)
    if codec == "" or codec in PLAYABLE_CODECS:
        return path
    dest = Path(_cfg.work_dir) / "previews" / source_id / f"play_{tag}.mp4"
    if dest.exists() and dest.stat().st_mtime >= path.stat().st_mtime:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(path),
        "-vf",
        "scale=1280:-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "24",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        str(dest),
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if out.returncode != 0 or not dest.exists():
        raise HTTPException(status_code=500, detail=f"转为可播放格式失败：{out.stderr[-200:]}")
    return dest


@app.get("/sources/{source_id}/thumb")
def source_thumb(source_id: str, index: Optional[int] = None) -> FileResponse:
    """分段缩略图（index 为空时取封面帧），生成后缓存，供列表直接显示。"""
    src = _store.source_get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材不存在")
    local = _source_local(src)
    if local is None:
        raise HTTPException(status_code=404, detail="素材不是本机文件，无法取帧")
    key = f"cover" if index is None else f"seg_{index}"
    dest = Path(_cfg.work_dir) / "thumbs" / source_id / f"{key}.jpg"
    if not dest.exists():
        if index is None:
            at = min(float(src.get("duration_s") or 0) * 0.1, 5.0)
        else:
            span = _segment_span(src, index)
            if span is None:
                raise HTTPException(status_code=404, detail="分段不存在")
            at = (span[0] + span[1]) / 2
        dest.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{max(at, 0):.2f}",
            "-i",
            str(local),
            "-frames:v",
            "1",
            "-vf",
            "scale=360:-2",
            "-q:v",
            "4",
            str(dest),
        ]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if out.returncode != 0 or not dest.exists():
            raise HTTPException(status_code=500, detail=f"取帧失败：{out.stderr[-200:]}")
    return FileResponse(dest, media_type="image/jpeg")


@app.get("/sources/{source_id}/preview")
def source_preview(source_id: str, index: Optional[int] = None) -> Dict[str, Any]:
    """返回可供应用内播放的本地文件：整片给源文件，分段给切好的小片子。

    系统（Media Foundation）解不了的编码（HEVC / AV1 等）会先转出一份 H.264 副本，
    否则客户端内嵌播放器只有声音没有画面。
    """
    src = _store.source_get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材不存在")
    local = _source_local(src)
    if local is None:
        # 有些记录是「本地」素材但文件已被移走 / 删除，这和直链、DVD 分片不是一回事
        if str(src.get("type") or "") == "local":
            raise HTTPException(
                status_code=400,
                detail=f"源文件不存在：{src.get('path')}（可能已被移动或删除，请重新上传或移除该素材）",
            )
        raise HTTPException(
            status_code=400, detail="该素材不是本机文件（直链 / DVD 分片），暂不能预览"
        )
    if index is None:
        playable = _playable_copy(local, source_id, "full")
        return {"path": str(playable.resolve()), "start": 0.0, "dur": float(src.get("duration_s") or 0)}
    span = _segment_span(src, index)
    if span is None:
        raise HTTPException(status_code=404, detail="分段不存在")
    start, end = span
    dest = Path(_cfg.work_dir) / "previews" / source_id / f"seg_{index}_{start:.0f}-{end:.0f}.mp4"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            f"{start:.2f}",
            "-t",
            f"{max(end - start, 0.4):.2f}",
            "-i",
            str(local),
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            str(dest),
        ]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if out.returncode != 0 or not dest.exists():
            # 关键帧不连续时 copy 会失败，退回重新编码保证一定能预览
            fix = [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{start:.2f}",
                "-t",
                f"{max(end - start, 0.4):.2f}",
                "-i",
                str(local),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                str(dest),
            ]
            out2 = subprocess.run(fix, capture_output=True, text=True, timeout=600)
            if out2.returncode != 0 or not dest.exists():
                raise HTTPException(status_code=500, detail=f"切片失败：{out2.stderr[-200:]}")
    playable = _playable_copy(dest, source_id, f"seg_{index}")
    # 必须给绝对路径：客户端拿去交给内嵌播放器，相对路径会按客户端进程的工作目录解析而找不到文件
    return {"path": str(playable.resolve()), "start": start, "dur": end - start}


@app.patch("/sources/{source_id}")
def patch_source(source_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    updated = _store.source_patch(source_id, fields)
    if not updated:
        raise HTTPException(status_code=404, detail="素材不存在")
    return updated


@app.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: str) -> None:
    src = _store.source_get(source_id)
    if not src:
        raise HTTPException(status_code=404, detail="素材不存在")
    if not _store.source_delete(source_id):
        raise HTTPException(status_code=404, detail="素材不存在")
    # 上传时复制进来的文件随素材一起清掉；外部路径只解除引用，不动用户的原文件
    local = media.resolve_local_path(str(src.get("path") or ""))
    if local is not None:
        try:
            if _uploads_dir().resolve() in local.resolve().parents:
                local.unlink(missing_ok=True)
        except OSError:
            pass


@app.get("/sources/{source_id}/segments")
def list_segments(source_id: str) -> List[Dict[str, Any]]:
    if not _store.source_get(source_id):
        raise HTTPException(status_code=404, detail="素材不存在")
    return _store.segments(source_id)


@app.put("/sources/{source_id}/segments")
def replace_segments(source_id: str, items: List[SegmentRequest]) -> List[Dict[str, Any]]:
    if not _store.source_get(source_id):
        raise HTTPException(status_code=404, detail="素材不存在")
    return _store.segments_replace(source_id, [i.dict() for i in items])


@app.put("/sources/{source_id}/segments/{idx}")
def upsert_segment(source_id: str, idx: int, item: SegmentRequest) -> Dict[str, Any]:
    if not _store.source_get(source_id):
        raise HTTPException(status_code=404, detail="素材不存在")
    return _store.segment_upsert(source_id, idx, item.dict())


@app.patch("/sources/{source_id}/segments/{idx}")
def patch_segment(source_id: str, idx: int, fields: Dict[str, Any]) -> Dict[str, Any]:
    updated = _store.segment_patch(source_id, idx, fields)
    if not updated:
        raise HTTPException(status_code=404, detail="分段不存在")
    return updated


@app.delete("/sources/{source_id}/segments/{idx}", status_code=204)
def delete_segment(source_id: str, idx: int) -> None:
    if not _store.segment_delete(source_id, idx):
        raise HTTPException(status_code=404, detail="分段不存在")


# ─────────────────────────── 作业 ───────────────────────────


@app.post("/jobs")
def create_job(req: JobRequest) -> Dict[str, Any]:
    reuse: Optional[Dict[str, Any]] = None
    src_type = req.source_type
    if req.source_id:
        # 复用模式：素材必须已经分析过，分段/描述/评分都以素材库为准
        src = _store.source_get(req.source_id)
        if not src:
            raise HTTPException(status_code=404, detail="素材不存在")
        analysis_dir = _analysis_dir_for(src, _cfg)
        if analysis_dir is None:
            raise HTTPException(
                status_code=400,
                detail=f"素材「{src.get('name')}」还没有分析结果，请先在素材详情执行「一键分析」",
            )
        seg_file = _read_json(analysis_dir / "segments.json") or {}
        total = len(seg_file.get("segments") or [])
        indexes = _resolve_segment_indexes(req.source_id, analysis_dir, req.segment_indexes)
        if not indexes:
            raise HTTPException(status_code=400, detail="没有选中任何分段，无法出片")
        reuse = {
            "source_path": str(src.get("path") or ""),
            "analysis_dir": str(analysis_dir),
            "analysis_run_id": analysis_dir.name,
            "indexes": indexes,
            "segments_total": total,
        }
        source = reuse["source_path"]
        src_type = str(src.get("type") or "local")
    else:
        source = (req.url or req.source or "").strip()
    if not source:
        raise HTTPException(status_code=400, detail="url 不能为空")
    if reuse is None and not _source_usable(source):
        raise HTTPException(
            status_code=400,
            detail=(
                f"素材地址不可用：{source}。请填写 http(s) 直链、存在的本地文件，"
                "或包含 VOB 分片的目录/通配符（如 data/ 或 data/*.VOB）"
            ),
        )
    ratio = _ratio_checked(req.ratio)
    job_id = new_run_id()
    source_type = src_type or (
        "url" if source.startswith(("http://", "https://"))
        else "dvd" if ".vob" in source.lower()
        else "local"
    )
    target_s = int(float(req.target_duration)) if req.target_duration else 0
    meta: Dict[str, Any] = {}
    if req.must_include:
        meta["必含"] = " / ".join(req.must_include)
    if req.template and req.template != "auto":
        meta["形式"] = TEMPLATE_LABELS.get(req.template, req.template)
    if req.segment_mode and req.segment_mode != "auto":
        meta["分段策略"] = SEGMENT_MODE_LABELS.get(req.segment_mode, req.segment_mode)
    if reuse:
        # 出片作业要写清「用哪个分析结果、用了多少段」，方便日志追溯
        meta["复用分析"] = reuse["analysis_run_id"]
        meta["选用分段"] = f"{len(reuse['indexes'])}/{reuse['segments_total']} 段"
    skip = ANALYSIS_STAGES if reuse else (EDIT_STAGES if req.no_edit else set())
    job = {
        "id": job_id,
        "source": source,
        "source_type": source_type,
        "instruction": req.instruction,
        "status": "queued",
        "target": f"{target_s}s · {ratio}" if target_s else f"默认 · {ratio}",
        "target_duration_s": target_s,
        "ratio": ratio,
        "created_at": now_label(),
        "end_to_end": None,
        "degradations": 0,
        "current_stage": 0,
        "no_edit": req.no_edit,
        "narration": req.narration,
        "meta": meta,
        "output": None,
        "timeline_total": 0,
        "descriptions": [],
        "timeline": [],
        "trace": [],
    }
    _store.job_upsert(job)
    _store.stages_replace(
        job_id,
        [
            {
                "stage_key": key,
                "status": "skip" if key in skip else "pend",
                "dur": None,
            }
            for key in STAGE_KEYS
        ],
    )
    with _lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "run_id": job_id,
            "progress": [],
            "stage_started": {},
            "running_stage": None,
            "error": None,
        }
    _prune_jobs()
    _executor.submit(_run_job, job_id, req, reuse)
    return {"job_id": job_id, "status": "queued"}


def _run_job(job_id: str, req: JobRequest, reuse: Optional[Dict[str, Any]] = None) -> None:
    cfg = load_config()  # 配置接口修改后的值在下一次作业生效

    def progress(stage: str, payload: Dict[str, Any]) -> None:
        key = NOTIFY_STAGE.get(stage)
        switched = False
        finished: Optional[tuple[str, float]] = None
        with _lock:
            mem = _jobs[job_id]
            if key and mem.get("running_stage") != key:
                # 换阶段：先把上一阶段的实测耗时落到库里，界面就不必等作业结束才显示
                prev = mem.get("running_stage")
                prev_start = (mem.get("stage_started") or {}).get(prev or "")
                if prev and prev_start:
                    finished = (prev, round(time.time() - prev_start, 2))
                mem["running_stage"] = key
                mem["stage_started"] = {key: time.time()}
                mem["progress"] = []
                switched = True
            mem["progress"].append({"stage": stage, "ts": round(time.time(), 3), **payload})
            if stage != "done":
                mem["status"] = "running"
        if finished:
            _store.stage_set(job_id, finished[0], "done", finished[1])
        if key and switched:
            _store.stages_advance(job_id, key)
            _store.job_patch(
                job_id, {"status": "running", "current_stage": STAGE_KEYS.index(key)}
            )

    try:
        if reuse:
            result = run_pipeline_from_analysis(
                source_path=reuse["source_path"],
                analysis_dir=Path(reuse["analysis_dir"]),
                cfg=cfg,
                instruction=req.instruction,
                target_s=req.target_duration,
                ratio=req.ratio,
                must_include=req.must_include,
                run_id=job_id,
                template=req.template,
                segment_indexes=reuse["indexes"],
                progress=progress,
            )
        else:
            result = run_pipeline(
                url=req.url or req.source or "",
                instruction=req.instruction,
                cfg=cfg,
                target_s=req.target_duration,
                ratio=req.ratio,
                must_include=req.must_include,
                run_id=job_id,
                do_edit=not req.no_edit,
                template=req.template,
                segment_mode=req.segment_mode,
                progress=progress,
            )
        skip = ANALYSIS_STAGES if reuse else (EDIT_STAGES if req.no_edit else set())
        _persist_success(job_id, result, cfg, skip, sync_source=reuse is None)
        with _lock:
            _jobs[job_id].update({"status": "success", "run_id": result["run_id"]})
    except Exception as exc:  # noqa: BLE001
        current = _store.job_get(job_id) or {}
        meta = dict(current.get("meta") or {})
        meta["错误"] = f"{type(exc).__name__}: {exc}"
        for stage in _store.stages(job_id):
            if stage["status"] == "run":
                _store.stage_set(job_id, stage["stage_key"], "fail", stage.get("dur"))
        _store.job_patch(job_id, {"status": "failed", "meta": meta})
        with _lock:
            _jobs[job_id].update({"status": "failed", "error": meta["错误"]})


def _analysis_dir_for(src: Dict[str, Any], cfg: Any) -> Optional[Path]:
    """定位素材的分析产物目录：优先用入库时记下的运行 ID，老数据按素材路径回扫。"""
    runs = Path(cfg.runs_dir)
    run_id = str(src.get("analysis_run_id") or "")
    if run_id:
        cand = runs / run_id
        if (cand / "segments.json").exists():
            return cand
    if not runs.exists():
        return None
    path = str(src.get("path") or "")
    best: Optional[tuple[float, Path]] = None
    for d in runs.iterdir():
        if not d.is_dir():
            continue
        seg = d / "segments.json"
        if not seg.exists():
            continue
        inp = _read_json(d / "input.json") or {}
        # 复用型运行的 segments.json 只是被选中的子集，不能反过来当初次分析
        if "reuse" in inp:
            continue
        if path and str(inp.get("url") or "") == path:
            manifest = _read_json(d / "manifest.json") or {}
            if manifest.get("status") == "failed":
                continue
            stamp = seg.stat().st_mtime
            if best is None or stamp > best[0]:
                best = (stamp, d)
    return best[1] if best else None


def _label_span(label: str) -> Optional[tuple[float, float]]:
    """解析 `00:36–01:12` 这类时间标签，返回（起点秒，终点秒）。"""
    parts = [p.strip() for p in label.split("–") if p.strip()]
    if len(parts) != 2:
        return None
    vals: List[float] = []
    for text in parts:
        bits = text.split(":")
        if len(bits) != 2:
            return None
        try:
            vals.append(float(bits[0]) * 60 + float(bits[1]))
        except ValueError:
            return None
    return (vals[0], vals[1]) if vals[1] > vals[0] else None


def _resolve_segment_indexes(
    source_id: str, analysis_dir: Path, wanted: Optional[List[int]]
) -> List[int]:
    """把界面选中的分段映射成 segments.json 的下标。

    素材详情里的人工合段 / 拆段会让库里 idx 与分析产物不再一一对应，
    所以优先按时间重叠映射，映射不到时才退回按 idx 直取。
    """
    payload = _read_json(analysis_dir / "segments.json") or {}
    segs = payload.get("segments") or []
    total = len(segs)
    if not total:
        return []
    if not wanted:
        return list(range(total))
    rows = {int(s["idx"]): s for s in _store.segments(source_id)}
    picked: set[int] = set()
    for raw in wanted:
        idx = int(raw)
        row = rows.get(idx) or {}
        span = _label_span(str(row.get("time") or ""))
        if not span:
            if 0 <= idx < total:
                picked.add(idx)
            continue
        a, b = span
        for i, seg in enumerate(segs):
            s0 = float(seg.get("start") or 0)
            s1 = float(seg.get("end") or 0)
            overlap = min(b, s1) - max(a, s0)
            if overlap > 0 and overlap >= 0.5 * max(s1 - s0, 0.1):
                picked.add(i)
    return sorted(picked)


def _persist_success(
    job_id: str,
    result: Dict[str, Any],
    cfg: Any,
    skip: set[str],
    sync_source: bool = True,
) -> None:
    run_dir = Path(result["run_dir"])
    latency = _read_json(run_dir / "latency.json") or {}
    descriptions = _client_descriptions(run_dir)
    timeline = _client_timeline(run_dir)
    trace = _client_trace(run_dir)
    stages = _stages_from_latency(latency, skip)
    total = round(sum(float(b.get("dur") or 0) for b in timeline), 3)
    current = _store.job_get(job_id) or {}
    meta = dict(current.get("meta") or {})
    meta.update(_client_meta(run_dir, latency, descriptions))
    _store.job_patch(
        job_id,
        {
            "status": "completed",
            "current_stage": len(STAGE_KEYS),
            "end_to_end": round(float(latency.get("wall_ms") or 0) / 1000, 2),
            "degradations": len(latency.get("degradations") or []),
            "meta": meta,
            "output": _output_info(run_dir, result, cfg, current.get("ratio") or "9:16"),
            "timeline_total": total,
            "descriptions": descriptions,
            "timeline": timeline,
            "trace": trace,
        },
    )
    _store.stages_replace(job_id, stages)
    _store.artifacts_replace(job_id, _client_artifacts(run_dir))
    # 出片作业复用素材已有分段，不能再拿本次的过滤结果反写素材库
    if sync_source:
        _sync_source_segments(job_id, run_dir)


def _clock(sec: float) -> str:
    total = int(round(sec))
    return f"{total // 60:02d}:{total % 60:02d}"


def _sync_source_segments(job_id: str, run_dir: Path) -> None:
    """把本次分段与描述回写到素材库，素材详情页即可查看、打分与纠正。

    素材级分段是同一份数据的唯一真源，作业只是触发分析，因此每次跑完都要覆盖。
    """
    job = _store.job_get(job_id) or {}
    source_path = str(job.get("source") or "")
    payload = _read_json(run_dir / "segments.json") or {}
    items = payload.get("segments") or []
    if not source_path or not items:
        return
    descs = {
        d.get("segment_id"): d for d in (_read_json(run_dir / "descriptions.json") or [])
    }
    source = _store.source_by_path(source_path) or _store.source_upsert(
        {
            "id": f"src_{uuid.uuid4().hex[:10]}",
            "name": Path(source_path.rstrip("/\\")).name or source_path,
            "path": source_path,
            "type": job.get("source_type") or "local",
            "status": "pending",
            "dur_label": "待探测",
            "res": "待探测",
            "fps": "—",
            "size_label": "—",
            "audio": "—",
            "lang": "—",
            "shots": 0,
            "segments_total": 0,
            "note": "自动分析中",
            "created_at": now_label(),
        }
    )
    # 人工打过的分要保留：按时间标签对齐，重跑分析不覆盖评分
    ratings = {
        s.get("time"): int(s.get("rating") or 0) for s in _store.segments(source["id"])
    }
    rows = []
    for i, seg in enumerate(items):
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or 0)
        label = f"{_clock(start)}–{_clock(end)}"
        desc = descs.get(seg.get("segment_id")) or {}
        keywords = [k for k in (desc.get("keywords") or []) if k]
        roles = desc.get("narrative_roles") or []
        rows.append(
            {
                "idx": i,
                "time": label,
                "dur": round(max(end - start, 0.0), 1),
                "title": "·".join(keywords[:2]) or (" / ".join(roles[:1]) or "片段"),
                "summary": desc.get("summary") or str(seg.get("text") or "")[:60],
                "coverage": float(desc.get("coverage") or 0),
                "roles": roles,
                "signals": {},
                "rating": ratings.get(label, 0),
            }
        )
    _store.segments_replace(source["id"], rows)
    probe = _read_json(run_dir / "probe.json") or {}
    shots = _read_json(run_dir / "shots.json") or {}
    duration = float(probe.get("duration") or 0)
    _store.source_patch(
        source["id"],
        {
            "status": "parsed",
            "duration_s": duration,
            "dur_label": _time_label(duration) if duration else "—",
            "res": f"{probe.get('width')}×{probe.get('height')}" if probe.get("width") else "—",
            "fps": probe.get("fps") or "—",
            "shots": int(shots.get("cut_count") or 0),
            "segments_total": len(rows),
            "avg_seg": round(duration / len(rows), 1) if rows and duration else None,
            "note": f"已分析：{payload.get('mode') or 'speech'} 分段 {len(rows)} 段",
            # 记下这次分析产物所在的运行目录，出片时直接复用，不再重跑前 7 个阶段
            "analysis_run_id": run_dir.name,
        },
    )


def _stages_from_latency(latency: Dict[str, Any], skip: set[str]) -> List[Dict[str, Any]]:
    per_stage = {
        item.get("stage"): float(item.get("total_ms") or 0) / 1000
        for item in latency.get("stages") or []
    }
    stages = []
    for key in STAGE_KEYS:
        dur = round(sum(per_stage.get(name, 0.0) for name in LATENCY_GROUPS.get(key, [key])), 2)
        if key in skip:
            stages.append({"stage_key": key, "status": "skip", "dur": None})
        else:
            stages.append({"stage_key": key, "status": "done", "dur": dur or None})
    return stages


def _client_meta(run_dir: Path, latency: Dict[str, Any], descriptions: List[Dict[str, Any]]) -> Dict[str, str]:
    metrics = latency.get("metrics") or {}
    llm = latency.get("llm") or {}
    probe = _read_json(run_dir / "probe.json") or {}
    asr = _read_json(run_dir / "asr.json") or {}
    meta: Dict[str, str] = {}
    if descriptions:
        cov = sum(float(d.get("coverage") or 0) for d in descriptions) / len(descriptions)
        meta["覆盖率"] = f"{cov:.2f}"
    if metrics.get("segments") is not None:
        meta["分段"] = str(metrics["segments"])
    if metrics.get("visual_units") is not None:
        meta["镜头单元"] = str(metrics["visual_units"])
    if metrics.get("visual_ocr_frames"):
        meta["OCR 帧"] = str(metrics["visual_ocr_frames"])
    words = sum(len(b.get("words") or []) for b in asr.get("blocks") or [])
    if words:
        meta["词数"] = str(words)
    if asr.get("blocks") is not None:
        meta["句块"] = str(len(asr["blocks"]))
    if llm.get("calls") is not None:
        meta["LLM 调用"] = str(llm["calls"])
    if llm.get("tokens_per_s") is not None:
        meta["吞吐"] = f'{llm["tokens_per_s"]} tok/s'
    duration = float(probe.get("duration") or 0)
    asr_s = next(
        (float(s.get("total_ms") or 0) / 1000 for s in latency.get("stages") or []
         if s.get("stage") == "asr"),
        0.0,
    )
    if duration and asr_s:
        meta["RTF"] = f"{asr_s / duration:.3f}"
    return meta


def _output_info(
    run_dir: Path, result: Dict[str, Any], cfg: Any, ratio: str = "9:16"
) -> Optional[Dict[str, str]]:
    path = run_dir / "output.mp4"
    if not path.exists():
        return None
    duration = float(result.get("actual_duration") or 0)
    size_mb = path.stat().st_size / (1024 * 1024)
    # 成片分辨率随画幅旋转，配置里存的是竖屏基准，横屏要交换宽高
    width, height = cfg.render.width, cfg.render.height
    if ratio == "16:9" and width < height:
        width, height = height, width
    elif ratio == "9:16" and width > height:
        width, height = height, width
    return {
        "duration": _time_label(duration) if duration else "—",
        "res": f"{width}×{height}",
        "size": f"{size_mb:.0f}MB",
        "lufs": f"{cfg.render.loudness_lufs:.1f}",
    }


def _client_artifacts(run_dir: Path) -> List[Dict[str, Any]]:
    order = list(ARTIFACT_DESC.keys())
    return [
        {"name": name, "desc": ARTIFACT_DESC[name], "is_output": name == "output.mp4"}
        for name in order
        if (run_dir / name).exists()
    ]


def _client_descriptions(run_dir: Path) -> List[Dict[str, Any]]:
    raw = _read_json(run_dir / "descriptions.json")
    if not isinstance(raw, list):
        return []
    seg_file = _read_json(run_dir / "segments.json") or {}
    seg_map = {s.get("segment_id"): s for s in seg_file.get("segments") or []}
    out = []
    for i, item in enumerate(raw):
        seg = seg_map.get(item.get("segment_id")) or {}
        start, end = float(seg.get("start") or 0), float(seg.get("end") or 0)
        out.append(
            {
                "idx": i,
                "time": f"{_time_label(start)}–{_time_label(end)}" if seg else "",
                "summary": item.get("summary") or "",
                "coverage": round(float(item.get("coverage") or 0), 3),
                "roles": (item.get("narrative_roles") or [])[:2],
            }
        )
    return out


def _client_timeline(run_dir: Path) -> List[Dict[str, Any]]:
    data = _read_json(run_dir / "timeline.json") or {}
    items = [i for i in data.get("timeline") or [] if isinstance(i, dict)]
    tones = ["accent", "info", "warn", "success"]
    blocks, cursor = [], 0.0
    for i, item in enumerate(items):
        dur = float(
            item.get("duration")
            or (float(item.get("src_out") or 0) - float(item.get("src_in") or 0))
            or 0
        )
        blocks.append(
            {
                "label": item.get("beat_id") or item.get("segment_id") or f"段 {i + 1}",
                "start": round(cursor, 2),
                "dur": round(dur, 2),
                "tone": tones[i % len(tones)],
            }
        )
        cursor += dur
    return blocks


def _client_trace(run_dir: Path) -> List[Dict[str, Any]]:
    spans = read_trace(run_dir)
    if not spans:
        return []
    by_id = {s.get("span_id"): s for s in spans}
    depth_cache: Dict[str, int] = {}

    def depth(span: Dict[str, Any]) -> int:
        sid = span.get("span_id")
        if sid in depth_cache:
            return depth_cache[sid]
        parent = by_id.get(span.get("parent_span_id"))
        value = 0 if parent is None else depth(parent) + 1
        depth_cache[sid] = value
        return value

    out = []
    for span in spans:
        if span.get("stage") == "log" or span.get("duration_ms") is None:
            continue
        out.append(
            {
                "name": span.get("name") or span.get("stage"),
                "dur": round(float(span["duration_ms"]) / 1000, 3),
                "budget": round(float(span["budget_ms"]) / 1000, 3)
                if span.get("budget_ms") else None,
                "over": bool(span.get("over_budget")),
                "depth": depth(span),
            }
        )
    return out[:200]


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@app.get("/jobs")
def list_jobs(
    status: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> List[Dict[str, Any]]:
    jobs = _store.jobs(status, q, limit, offset)
    for job in jobs:
        job["stages"] = _store.stages(job["id"])
        job["artifacts"] = _store.artifacts(job["id"])
        job.pop("descriptions", None)
        job.pop("timeline", None)
        job.pop("trace", None)
    return jobs


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    return _require_job(job_id)


@app.patch("/jobs/{job_id}")
def patch_job(job_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    job = _store.job_get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job 不存在")
    new_status = fields.get("status")
    if new_status and new_status != job["status"]:
        if job["status"] in {"completed", "failed"}:
            raise HTTPException(status_code=409, detail="作业已结束，不可回退状态")
        if new_status not in {"queued", "running", "completed", "failed"}:
            raise HTTPException(status_code=400, detail="status 取值非法")
    _store.job_patch(job_id, fields)
    return _require_job(job_id)


@app.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str) -> None:
    if not _store.job_delete(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")


@app.get("/jobs/{job_id}/stages")
def list_stages(job_id: str) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    return _store.stages(job_id)


@app.put("/jobs/{job_id}/stages")
def replace_stages(job_id: str, items: List[StageRequest]) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    for item in items:
        if item.stage_key not in STAGE_META:
            raise HTTPException(status_code=422, detail=f"未知阶段 {item.stage_key}")
    return _store.stages_replace(job_id, [i.dict() for i in items])


@app.patch("/jobs/{job_id}/stages/{stage_key}")
def patch_stage(job_id: str, stage_key: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    if stage_key not in STAGE_META:
        raise HTTPException(status_code=422, detail=f"未知阶段 {stage_key}")
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    _store.stage_set(job_id, stage_key, fields.get("status", "pend"), fields.get("dur"))
    return next(s for s in _store.stages(job_id) if s["stage_key"] == stage_key)


@app.get("/jobs/{job_id}/artifacts")
def list_artifacts(job_id: str) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    return _store.artifacts(job_id)


@app.post("/jobs/{job_id}/artifacts", status_code=201)
def upsert_artifact(job_id: str, item: ArtifactRequest) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    return _store.artifact_upsert(job_id, item.dict())


@app.get("/jobs/{job_id}/descriptions")
def get_descriptions(job_id: str) -> List[Dict[str, Any]]:
    return _require_job(job_id)["descriptions"]


@app.put("/jobs/{job_id}/descriptions")
def put_descriptions(job_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    _store.job_patch(job_id, {"descriptions": items})
    return items


@app.get("/jobs/{job_id}/timeline")
def get_timeline(job_id: str) -> List[Dict[str, Any]]:
    return _require_job(job_id)["timeline"]


@app.put("/jobs/{job_id}/timeline")
def put_timeline(job_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not _store.job_get(job_id):
        raise HTTPException(status_code=404, detail="job 不存在")
    total = round(sum(float(i.get("dur") or 0) for i in items), 3)
    _store.job_patch(job_id, {"timeline": items, "timeline_total": total})
    return items


@app.get("/jobs/{job_id}/trace")
def get_trace(job_id: str) -> List[Dict[str, Any]]:
    """优先返回 trace.jsonl 原始 span；CLI 产生的历史作业回退到库内精简 trace。"""
    spans = read_trace(Path(_cfg.runs_dir) / job_id)
    if spans:
        return spans
    job = _store.job_get(job_id)
    if job and job.get("trace"):
        return job["trace"]
    raise HTTPException(status_code=404, detail="trace 不存在")


@app.get("/jobs/{job_id}/output")
def get_output(job_id: str):
    path = Path(_cfg.runs_dir) / job_id / "output.mp4"
    if not path.exists():
        raise HTTPException(status_code=404, detail="成片不存在")
    return FileResponse(path, media_type="video/mp4", filename=f"{job_id}.mp4")


@app.post("/jobs/{job_id}/repair")
def repair_job(job_id: str, req: RepairRequest) -> Dict[str, Any]:
    job = _require_job(job_id)
    run_dir = Path(_cfg.runs_dir) / job_id
    seg_file = _read_json(run_dir / "segments.json")
    desc_file = _read_json(run_dir / "descriptions.json")
    segments = (seg_file or {}).get("segments") or []
    if not segments or not isinstance(desc_file, list):
        raise HTTPException(status_code=404, detail="缺少 segments.json / descriptions.json")
    cfg = load_config()
    tracer = Tracer(f"{job_id}_repair_{uuid.uuid4().hex[:6]}", run_dir / "repair")
    llm = LLMClient(cfg.llm, tracer)
    updated, stats = understand.repair_descriptions(
        segments, desc_file, cfg, llm, tracer, req.threshold
    )
    # 覆盖前留一份备份，供人工对比/回滚
    try:
        (run_dir / "descriptions.before_repair.json").write_text(
            json.dumps(desc_file, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    (run_dir / "descriptions.json").write_text(
        json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rows = _client_descriptions(run_dir)
    if req.indices is not None:
        keep = set(req.indices)
        merged = [r for r in job["descriptions"] if r.get("idx") not in keep]
        merged += [r for r in rows if r.get("idx") in keep]
        rows = sorted(merged, key=lambda r: r.get("idx", 0))
    _store.job_patch(job_id, {"descriptions": rows})
    return {
        "fixed": int(stats.get("llm_fixed", 0)) + int(stats.get("rule_fixed", 0)),
        "remaining": int(stats.get("unfixed", 0)),
        "descriptions": rows,
    }


# ─────────────────────────── 配置 ───────────────────────────


def _config_out(row: Dict[str, Any]) -> Dict[str, Any]:
    env_name = ENV_MAP.get(row["key"])
    effective = os.environ.get(env_name) if env_name else None
    return {**row, "effective_value": effective or row.get("value")}


@app.get("/config")
def list_config(group: Optional[str] = None, prefix: Optional[str] = None) -> List[Dict[str, Any]]:
    return [_config_out(r) for r in _store.config(group, prefix)]


@app.get("/config/{key}")
def get_config(key: str) -> Dict[str, Any]:
    row = _store.config_get(key)
    if not row:
        raise HTTPException(status_code=404, detail="配置项不存在")
    return _config_out(row)


@app.patch("/config/{key}")
def patch_config(key: str, body: ConfigPatch) -> Dict[str, Any]:
    row = _store.config_get(key)
    if not row:
        raise HTTPException(status_code=404, detail="配置项不存在")
    value = body.value
    if row.get("type") == "bool" and value.lower() not in {"true", "false"}:
        raise HTTPException(status_code=400, detail="bool 类型仅接受 true / false")
    env_name = ENV_MAP.get(key)
    if env_name:
        os.environ[env_name] = value  # 下一次 load_config 生效
    _store.config_patch(key, value)
    return _config_out(_store.config_get(key) or row)


@app.post("/config/reload")
def reload_config() -> List[Dict[str, Any]]:
    _store.seed_defaults()
    return [_config_out(r) for r in _store.config()]


# ─────────────────────────── 性能统计 ───────────────────────────


@app.get("/stats")
def stats(last: int = 50, unit: str = "ms", shape: str = "raw"):
    data = aggregate_stats(_cfg.runs_dir, last)
    if shape != "client":
        return data
    rows = []
    for stage, item in data.get("stages", {}).items():
        div = 1000.0 if unit == "s" else 1.0
        rows.append(
            {
                "stage": stage,
                "label": STAGE_LABELS.get(stage, stage),
                "p50": round(item["p50_ms"] / div, 3),
                "p95": round(item["p95_ms"] / div, 3),
                "max": round(item["max_ms"] / div, 3),
            }
        )
    rows.sort(key=lambda r: r["p95"], reverse=True)
    return rows


# ─────────────────────────── 键值设置 ───────────────────────────


@app.get("/settings")
def list_settings() -> Dict[str, str]:
    return _store.settings()


@app.get("/settings/{key}")
def get_setting(key: str) -> Dict[str, str]:
    value = _store.setting_get(key)
    if value is None:
        raise HTTPException(status_code=404, detail="设置项不存在")
    return {"key": key, "value": value}


@app.put("/settings/{key}")
def put_setting(key: str, body: SettingValue) -> Dict[str, str]:
    _store.setting_put(key, body.value)
    return {"key": key, "value": body.value}


@app.delete("/settings/{key}", status_code=204)
def delete_setting(key: str) -> None:
    if not _store.setting_delete(key):
        raise HTTPException(status_code=404, detail="设置项不存在")
