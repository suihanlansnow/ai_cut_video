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
class VisionConfig:
    """无音轨素材的纯画面分段与分析。

    分段与切点只依赖「镜头切点 + 缩略帧统计 + OCR 文字」，离线可解释；
    可选接入本地视觉大模型（qwen2.5vl）为分段补充画面事实，但只作候选事实：
    时间戳由系统按抽帧时间注入，事实需与本段 OCR/画面统计互证才计入覆盖率。
    """

    # 视觉分段约束：画面信息密度高于口播，段长比语音分支短得多
    min_segment_s: float = field(default_factory=lambda: _env_float("VIS_MIN", 3.0))
    max_segment_s: float = field(default_factory=lambda: _env_float("VIS_MAX", 15.0))
    min_units: int = field(default_factory=lambda: _env_int("VIS_MIN_UNITS", 2))
    # 单个镜头超过该秒数会被均分成多个虚拟单元，避免长镜头无法切分；
    # 需小于 max_segment_s 的一半，否则两个单元就超长，DP 会退化成逐单元切分
    max_unit_s: float = field(default_factory=lambda: _env_float("VIS_MAX_UNIT", 5.0))
    lam_dispersion: float = field(default_factory=lambda: _env_float("VIS_LAMBDA", 0.55))
    force_boundary_score: float = field(default_factory=lambda: _env_float("VIS_FORCE", 0.82))
    # 边界打分权重（和为 1，不需要基础偏移：无语音时边界完全由画面差异决定）
    w_cut: float = 0.30
    w_vsim: float = 0.28
    w_ocr: float = 0.12
    w_color: float = 0.12
    w_motion: float = 0.10
    w_stability: float = 0.08
    # 采样密度：2fps / 160px 足以判断画面变化，同时把内存压在几十 MB
    sample_fps: float = field(default_factory=lambda: _env_float("VIS_SAMPLE_FPS", 2.0))
    sample_width: int = field(default_factory=lambda: _env_int("VIS_SAMPLE_WIDTH", 160))
    # 抽帧与原图宽度：OCR 需要较高分辨率，960 宽在清晰度与耗时之间较平衡
    frame_width: int = field(default_factory=lambda: _env_int("VIS_FRAME_WIDTH", 960))
    ocr_enabled: bool = field(default_factory=lambda: _env_bool("VIS_OCR", True))
    # OCR 单元上限：超过上限的单元只保留统计信息，防止长片把 CPU 占满
    ocr_max_units: int = field(default_factory=lambda: _env_int("VIS_OCR_MAX_UNITS", 120))
    ocr_min_conf: float = field(default_factory=lambda: _env_float("VIS_OCR_CONF", 0.6))
    # 视觉大模型：单帧调用（拼图会明显掉 OCR 且易触发重复输出），时间戳由系统注入
    vlm_enabled: bool = field(default_factory=lambda: _env_bool("VIS_VLM", True))
    vlm_model: str = field(default_factory=lambda: _env_str("VIS_VLM_MODEL", "qwen2.5vl:3b"))
    # 每段最多抽几帧送给模型，1 帧约 3.5s（RTX 3070 实测），2 帧足够判断画面在做什么
    vlm_frames: int = field(default_factory=lambda: _env_int("VIS_VLM_FRAMES", 2))
    # 512 会被 3B 模型的重复输出撑爆，700 留有收尾余量；repeat_penalty 抑制「席/人文」式死循环
    vlm_num_predict: int = field(default_factory=lambda: _env_int("VIS_VLM_PREDICT", 700))
    vlm_repeat_penalty: float = field(default_factory=lambda: _env_float("VIS_VLM_RP", 1.15))
    # 逐帧调用很贵，超出上限的段直接用规则描述兜底，避免长片把预算耗在画面上
    vlm_max_segments: int = field(default_factory=lambda: _env_int("VIS_VLM_MAX_SEGMENTS", 40))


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
    vision_s: float = field(default_factory=lambda: _env_float("BUDGET_VISION", 600))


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
    vision: VisionConfig = field(default_factory=VisionConfig)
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
