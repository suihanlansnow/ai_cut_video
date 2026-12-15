"""语音识别与句块构造：词级时间戳 → 整句块（成片最小切分单位）。"""

from __future__ import annotations

import gc
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .config import Config
from .tracing import Tracer

STRONG_END = set("。！？!?；;…")
SOFT_END = set("，,、：:")


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0


@dataclass
class Block:
    block_id: str
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    cut_points: list[float] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return round(max(self.end - self.start, 0.0), 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": self.duration,
            "text": self.text,
            "words": [{"start": round(w.start, 3), "end": round(w.end, 3), "text": w.text} for w in self.words],
            "cut_points": [round(x, 3) for x in self.cut_points],
        }


class ASREngine:
    """faster-whisper 封装，首次加载单独计时，避免污染业务环节延时。"""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._model = None

    def load(self, tracer: Tracer) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        device = self.cfg.asr.device
        compute = self.cfg.asr.compute_type
        with tracer.span(
            "asr_load", f"whisper_{self.cfg.asr.model_size}", budget_s=300,
            model=self.cfg.asr.model_size, requested_device=device,
        ) as sp:
            attempts: list[tuple[str, str]] = []
            if device == "auto":
                attempts = [("cuda", "int8_float16"), ("cpu", "int8")]
            else:
                attempts = [(device, "int8" if compute == "auto" else compute)]
            last_err: Exception | None = None
            for dev, ct in attempts:
                try:
                    self._model = WhisperModel(
                        self.cfg.asr.model_size,
                        device=dev,
                        compute_type=ct,
                        download_root=self.cfg.asr.download_root,
                    )
                    sp.attrs["device"] = dev
                    sp.attrs["compute_type"] = ct
                    return
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    tracer.log("asr 设备回退", device=dev, error=str(exc)[:200])
            raise RuntimeError(f"whisper 模型加载失败：{last_err}")

    def unload(self) -> None:
        """释放显存，避免 ASR 与后续大模型在 8GB 显卡上互相挤占。"""
        self._model = None
        gc.collect()
        try:
            import ctypes

            ctypes.CDLL("nvcuda.dll").cuCtxSynchronize()
        except Exception:  # noqa: BLE001
            pass

    def _guess_language(self, audio: np.ndarray, sample_rate: int, tracer: Tracer) -> str:
        """多窗口投票判语种：片头多是音乐掌声，单窗口容易误判成小语种并触发大量温度回退。"""
        duration = audio.size / sample_rate
        if duration < 90:
            return ""
        votes: dict[str, float] = {}
        for ratio in (0.25, 0.5, 0.75):
            start = int(max(0.0, min(duration * ratio - 45, duration - 90)) * sample_rate)
            clip = audio[start : start + 90 * sample_rate]
            try:
                _, _, probs = self._model.detect_language(
                    audio=clip, vad_filter=True, language_detection_segments=2
                )
            except Exception as exc:  # noqa: BLE001 - 判语种失败就交回 whisper 自动判定
                tracer.log("asr_lang_guess_failed", error=str(exc)[:160])
                continue
            for lang, prob in probs:
                votes[lang] = votes.get(lang, 0.0) + float(prob)
        if not votes:
            return ""
        ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)
        language, score = ranked[0]
        tracer.log(
            "asr_lang_guess",
            language=language,
            score=round(score, 3),
            top=[(lang, round(prob, 3)) for lang, prob in ranked[:3]],
        )
        return language if score >= 1.0 else ""

    def transcribe(
        self,
        samples: np.ndarray,
        sample_rate: int,
        tracer: Tracer,
        on_progress: Callable[[float, float], None] | None = None,
    ) -> dict[str, Any]:
        """词级转写 + 句块聚合。

        `on_progress(已处理秒, 总秒)` 每解出一段就回报一次，供界面显示识别进度。
        """
        if samples.size == 0:
            return {"language": self.cfg.asr.language, "text": "", "blocks": [], "pause_count": 0}
        self.load(tracer)
        audio = samples.astype(np.float32) / 32768.0
        language: str | None = self.cfg.asr.language
        if language in ("", "auto"):
            language = self._guess_language(audio, sample_rate, tracer) or None
            if language is None:
                tracer.degrade("asr", "中段语种判定置信度不足，交回 whisper 自动判定")
        started = time.perf_counter()
        with tracer.span(
            "asr", "transcribe", budget_s=self.cfg.budget.asr_s,
            model=self.cfg.asr.model_size, audio_s=round(samples.size / sample_rate, 2),
            language=language or "auto",
        ) as sp:
            segments, info = self._model.transcribe(
                audio,
                language=language,
                beam_size=self.cfg.asr.beam_size,
                word_timestamps=True,
                vad_filter=self.cfg.asr.vad_filter,
                condition_on_previous_text=False,
            )
            words: list[Word] = []
            total_s = max(samples.size / sample_rate, 1e-6)
            for seg in segments:
                for w in seg.words or []:
                    text = (w.word or "").strip()
                    if not text:
                        continue
                    words.append(
                        Word(start=float(w.start), end=float(w.end), text=text, prob=float(getattr(w, "probability", 1.0)))
                    )
                if on_progress is not None:
                    on_progress(min(float(seg.end), total_s), total_s)
            sp.attrs.update(
                {
                    "words": len(words),
                    "language": getattr(info, "language", None),
                    "language_prob": round(float(getattr(info, "language_probability", 0.0)), 3),
                    "audio_s": round(samples.size / sample_rate, 2),
                    "rtf": round((time.perf_counter() - started) / max(samples.size / sample_rate, 1e-6), 4),
                }
            )

        blocks = build_blocks(words)
        with tracer.span("asr_post", "build_blocks", budget_s=30, words=len(words)) as sp:
            sp.attrs["blocks"] = len(blocks)
        return {
            "language": getattr(info, "language", self.cfg.asr.language),
            "text": "".join(w.text for w in words),
            "blocks": [b.to_dict() for b in blocks],
            "pause_count": 0,
        }


def _concat_words(parts: list[str]) -> str:
    """中文直接拼接，英文单词之间补空格，避免出现整段无空格的英文。"""
    out = ""
    for p in parts:
        if not p:
            continue
        if not out:
            out = p
            continue
        a, b = out[-1], p[0]
        if a.isascii() and a.isalnum() and b.isascii() and b.isalnum():
            out += " " + p
        else:
            out += p
    return out.strip()


def build_blocks(
    words: list[Word],
    hard_pause: float = 0.55,
    soft_pause: float = 0.28,
    max_chars: int = 70,
    min_chars: int = 4,
) -> list[Block]:
    """把词序列聚合成整句块。句块是成片允许落刀的最小单位。"""
    blocks: list[Block] = []
    current: list[Word] = []

    def flush() -> None:
        if not current:
            return
        text = _concat_words([w.text for w in current])
        if not text:
            current.clear()
            return
        start = current[0].start
        end = current[-1].end
        cut_points = [round(start, 3)]
        for prev, nxt in zip(current, current[1:]):
            if nxt.start - prev.end >= 0.12:
                cut_points.append(round((prev.end + nxt.start) / 2, 3))
        cut_points.append(round(end, 3))
        blocks.append(
            Block(
                block_id="",  # 后面统一赋值
                start=start,
                end=end,
                text=text,
                words=list(current),
                cut_points=sorted(set(cut_points)),
            )
        )
        current.clear()

    for i, w in enumerate(words):
        current.append(w)
        text_len = sum(len(x.text) for x in current)
        tail = w.text[-1] if w.text else ""
        next_gap = words[i + 1].start - w.end if i + 1 < len(words) else 999.0
        if tail in STRONG_END and text_len >= min_chars:
            flush()
        elif tail in SOFT_END and next_gap >= hard_pause and text_len >= min_chars:
            flush()
        elif next_gap >= hard_pause and text_len >= min_chars * 2:
            flush()
        elif text_len >= max_chars:
            # 软上限：优先在最近的词间停顿处断开，宁可轻微超长，也不切在分句中间
            cut_idx = -1
            for k in range(len(current) - 2, 0, -1):
                if current[k + 1].start - current[k].end >= soft_pause:
                    cut_idx = k
                    break
            if cut_idx > 0:
                keep = current[cut_idx + 1 :]
                del current[cut_idx + 1 :]
                flush()
                current.extend(keep)
            elif text_len >= int(max_chars * 1.5):
                # 极端情况（整段没有任何停顿）才硬切
                flush()
    flush()

    for idx, b in enumerate(blocks):
        b.block_id = f"b{idx:04d}"
    return blocks


def split_text_for_llm(blocks: list[dict[str, Any]], max_chars: int = 1200) -> list[str]:
    """把句块按字符数打包，避免单次请求过长。"""
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    for b in blocks:
        line = f"[{b['block_id']}] {b['text']}"
        if size + len(line) > max_chars and buf:
            chunks.append("\n".join(buf))
            buf, size = [], 0
        buf.append(line)
        size += len(line)
    if buf:
        chunks.append("\n".join(buf))
    return chunks
