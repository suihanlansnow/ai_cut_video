"""全局配置：所有可调参数集中在此，支持环境变量覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_str(name: str, default: str) -> str:
    return os.environ.get(f"AICUT_{name}", default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(f"AICUT_{name}", default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(f"AICUT_{name}", default))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(f"AICUT_{name}")
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class LLMConfig:
    """本地大模型服务（默认 Ollama OpenAI 兼容接口）。"""

    enabled: bool = field(default_factory=lambda: _env_bool("LLM_ENABLED", True))
    host: str = field(default_factory=lambda: _env_str("LLM_HOST", "http://127.0.0.1:11434"))
    model: str = field(default_factory=lambda: _env_str("LLM_MODEL", "qwen2.5:3b"))
    # 主线环节用更强的模型，描述环节仍用快模型；8GB 显存下两者不共存（MAX_LOADED_MODELS=1）
    model_outline: str = field(default_factory=lambda: _env_str("LLM_MODEL_OUTLINE", "qwen2.5:7b"))
    # 本机 RTX 3070 8GB：OLLAMA_NUM_PARALLEL=2 时 7B 才能整块上显存，
    # 并发数超过服务器槽位只会在队列里排队，故默认与槽位对齐
    describe_workers: int = field(default_factory=lambda: _env_int("LLM_DESCRIBE_WORKERS", 2))
    timeout_s: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT", 180.0))
    temperature: float = field(default_factory=lambda: _env_float("LLM_TEMPERATURE", 0.2))
    # 显存预算：num_ctx × OLLAMA_NUM_PARALLEL 超过约 8k 时 7B 会有一层落到 CPU，吞吐掉到 1/7
    num_ctx: int = field(default_factory=lambda: _env_int("LLM_NUM_CTX", 4096))
    num_predict: int = field(default_factory=lambda: _env_int("LLM_NUM_PREDICT", 1200))
    keep_alive: str = field(default_factory=lambda: _env_str("LLM_KEEP_ALIVE", "30m"))
    # 本机存在系统代理，访问 127.0.0.1 必须绕过，否则会返回 502
    trust_env_proxy: bool = field(default_factory=lambda: _env_bool("LLM_TRUST_ENV_PROXY", False))
    max_retries: int = field(default_factory=lambda: _env_int("LLM_MAX_RETRIES", 1))


@dataclass
class ASRConfig:
    model_size: str = field(default_factory=lambda: _env_str("ASR_MODEL", "small"))
    device: str = field(default_factory=lambda: _env_str("ASR_DEVICE", "auto"))
    compute_type: str = field(default_factory=lambda: _env_str("ASR_COMPUTE", "auto"))
    # auto 让 whisper 自行判定语种；强行指定错误语种会触发温度回退，又慢又乱
    language: str = field(default_factory=lambda: _env_str("ASR_LANG", "auto"))
    beam_size: int = field(default_factory=lambda: _env_int("ASR_BEAM", 5))
    vad_filter: bool = field(default_factory=lambda: _env_bool("ASR_VAD", True))
    download_root: str = field(default_factory=lambda: _env_str("ASR_ROOT", str(PROJECT_ROOT / "models")))


@dataclass
class SegmentConfig:
    """语义分段参数。"""

    min_segment_s: float = field(default_factory=lambda: _env_float("SEG_MIN", 8.0))
    max_segment_s: float = field(default_factory=lambda: _env_float("SEG_MAX", 90.0))
    min_sentences: int = field(default_factory=lambda: _env_int("SEG_MIN_SENTENCES", 3))
    # 边界打分权重
    w_pause: float = 0.26
    w_punct: float = 0.14
    w_topic: float = 0.24
    w_shot: float = 0.14
    w_energy: float = 0.10
    w_discourse: float = 0.12
    # 段内聚合度惩罚系数，越大越倾向切细
    lam_dispersion: float = 0.55
    # 强切点阈值（超过则认为该处必须成为段边界）
    force_boundary_score: float = 0.82


@dataclass
class EditConfig:
    target_duration_s: float = field(default_factory=lambda: _env_float("EDIT_TARGET", 45.0))
    hook_max_s: float = 3.0
    candidates_per_beat: int = field(default_factory=lambda: _env_int("EDIT_TOPK", 8))
    max_blocks_total: int = field(default_factory=lambda: _env_int("EDIT_MAX_BLOCKS", 40))
    same_source_streak_s: float = field(default_factory=lambda: _env_float("EDIT_STREAK", 12.0))
    duration_tolerance: float = 0.10


@dataclass
class RenderConfig:
    fps: int = field(default_factory=lambda: _env_int("RENDER_FPS", 30))
    crf: int = field(default_factory=lambda: _env_int("RENDER_CRF", 20))
    preset: str = field(default_factory=lambda: _env_str("RENDER_PRESET", "veryfast"))
    # auto：有 NVENC 就用硬件编码，否则退回 libx264；也可强制指定
    encoder: str = field(default_factory=lambda: _env_str("RENDER_ENCODER", "auto"))
    nvenc_preset: str = field(default_factory=lambda: _env_str("RENDER_NVENC_PRESET", "p4"))
    nvenc_cq: int = field(default_factory=lambda: _env_int("RENDER_NVENC_CQ", 20))
    # 切片并行度：各片段相互独立，并行可显著缩短裁切阶段；1 表示串行
    clip_workers: int = field(default_factory=lambda: _env_int("RENDER_CLIP_WORKERS", 4))
    # 强制全部硬切并直接 concat 拷贝：拼接最快，但会丢失转场与逐段淡入淡出
    fast_cuts: bool = field(default_factory=lambda: _env_bool("RENDER_FAST_CUTS", False))
    # 视频与音频分两条 ffmpeg 并行处理，再无损封装；关闭则退回单进程拼接
    parallel_av: bool = field(default_factory=lambda: _env_bool("RENDER_PARALLEL_AV", True))
    # pad：等比缩放后补黑边；fill：等比放大后裁剪铺满（会切掉部分画面）
    scale_mode: str = field(default_factory=lambda: _env_str("RENDER_SCALE_MODE", "pad"))
    loudness_lufs: float = field(default_factory=lambda: _env_float("RENDER_LUFS", -14.0))
    handle_ms: int = field(default_factory=lambda: _env_int("RENDER_HANDLE_MS", 150))
    audio_rate: int = 48000
    audio_crossfade_ms: int = 40
    width: int = 1080
    height: int = 1920


@dataclass
class BudgetConfig:
    """每个环节的耗时预算（秒）。超预算会标记 over_budget 并触发降级。"""

    download_s: float = field(default_factory=lambda: _env_float("BUDGET_DOWNLOAD", 900))
    probe_s: float = field(default_factory=lambda: _env_float("BUDGET_PROBE", 60))
    audio_s: float = field(default_factory=lambda: _env_float("BUDGET_AUDIO", 300))
    asr_s: float = field(default_factory=lambda: _env_float("BUDGET_ASR", 2400))
    scene_s: float = field(default_factory=lambda: _env_float("BUDGET_SCENE", 300))
    segment_s: float = field(default_factory=lambda: _env_float("BUDGET_SEGMENT", 120))
    describe_s: float = field(default_factory=lambda: _env_float("BUDGET_DESCRIBE", 1800))
    outline_s: float = field(default_factory=lambda: _env_float("BUDGET_OUTLINE", 240))
    recall_s: float = field(default_factory=lambda: _env_float("BUDGET_RECALL", 120))
    timeline_s: float = field(default_factory=lambda: _env_float("BUDGET_TIMELINE", 300))
    render_s: float = field(default_factory=lambda: _env_float("BUDGET_RENDER", 2400))


@dataclass
class Config:
    runs_dir: Path = field(default_factory=lambda: Path(_env_str("RUNS_DIR", str(PROJECT_ROOT / "runs"))))
    work_dir: Path = field(default_factory=lambda: Path(_env_str("WORK_DIR", str(PROJECT_ROOT / "work"))))
    max_download_mb: int = field(default_factory=lambda: _env_int("MAX_DOWNLOAD_MB", 4096))
    ffmpeg: str = field(default_factory=lambda: _env_str("FFMPEG", "ffmpeg"))
    ffprobe: str = field(default_factory=lambda: _env_str("FFPROBE", "ffprobe"))
    async_asr: bool = True
    llm: LLMConfig = field(default_factory=LLMConfig)
    asr: ASRConfig = field(default_factory=ASRConfig)
    segment: SegmentConfig = field(default_factory=SegmentConfig)
    edit: EditConfig = field(default_factory=EditConfig)
    render: RenderConfig = field(default_factory=RenderConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)

    def ensure_dirs(self) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)

    def snapshot(self) -> dict[str, Any]:
        data = asdict(self)
        data["runs_dir"] = str(self.runs_dir)
        data["work_dir"] = str(self.work_dir)
        return data


def load_config() -> Config:
    cfg = Config()
    if not cfg.llm.model_outline:
        cfg.llm.model_outline = cfg.llm.model
    cfg.ensure_dirs()
    return cfg
