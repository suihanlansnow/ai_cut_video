"""语义分段：边界打分 + 约束 DP + 完整性修复。

设计要点：
1. 词级时间戳先聚成整句块，段只能由完整句块组成，天然不会切碎一句话；
2. 边界分数融合停顿、句法、话题漂移、镜头、能量、话语标记六个信号；
3. 用带长度约束的动态规划求全局最优切分，避免单阈值把流程切碎；
4. 切完做三元完整性校验：首句指代、尾句未完、流程步骤链。
"""

from __future__ import annotations

import bisect
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .config import SegmentConfig, VisionConfig

DISCOURSE_START = (
    "所以", "但是", "但", "然后", "因为", "而且", "另外", "还有", "不过", "其实",
    "因此", "于是", "接下来", "那么", "同时", "这样", "这种", "这个", "这些", "它",
    "他们", "她们", "上面", "前面", "刚才",
)
INCOMPLETE_END = (
    "因为", "所以", "但是", "然后", "比如", "例如", "首先", "其次", "第一", "第二",
    "第三", "最后", "而且", "不过", "如果", "虽然", "也就是", "：", "，", "、",
)
STEP_MARKERS = ("第一步", "第二步", "第三步", "第四步", "首先", "其次", "再次", "接着", "最后", "第一", "第二", "第三")
# 步骤链的边界：最多延续 6 步，单步不超过 25s（列表项通常很短，长段说明已经离开列表）
_STEP_GROUP_MAX = 6
_STEP_SEG_MAX_S = 25.0
_STEP_START_MARKERS = {"第一步", "首先", "第一"}


@dataclass
class Segment:
    segment_id: str
    start: float
    end: float
    block_ids: list[str]
    text: str
    boundary_confidence: float
    integrity_flags: list[str] = field(default_factory=list)
    group_id: str | None = None
    step_index: int | None = None

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration": self.duration,
            "block_ids": self.block_ids,
            "text": self.text,
            "boundary_confidence": round(self.boundary_confidence, 3),
            "integrity_flags": self.integrity_flags,
            "group_id": self.group_id,
            "step_index": self.step_index,
        }


# ---------------------------------------------------------------- 文本相似度
def _bigrams(text: str) -> Counter:
    text = "".join(ch for ch in text if ch.strip())
    return Counter(text[i : i + 2] for i in range(max(len(text) - 1, 0)))


def _cos(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    common = set(a) & set(b)
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _window_text(blocks: list[dict[str, Any]], i: int, span: int = 3) -> str:
    lo = max(0, i - span + 1)
    return "".join(blocks[k]["text"] for k in range(lo, i + 1))


# ---------------------------------------------------------------- 边界打分
def boundary_scores(
    blocks: list[dict[str, Any]],
    shots: list[float],
    pauses: list[tuple[float, float, float]],
    db_mean: Callable[[float, float], float | None] | None,
    cfg: SegmentConfig,
) -> list[float]:
    """返回长度 n-1 的边界分，scores[k] 表示 block k 与 k+1 之间。"""
    n = len(blocks)
    if n < 2:
        return []
    pause_centers = [(s + e) / 2 for s, e, _ in pauses]
    scores: list[float] = []
    for i in range(n - 1):
        cur, nxt = blocks[i], blocks[i + 1]
        gap = max(nxt["start"] - cur["end"], 0.0)

        # 1) 停顿
        pause_sig = min(gap / 1.0, 1.0)
        if pause_centers:
            nearest = min(abs(nxt["start"] - p) for p in pause_centers)
            if nearest < 0.25:
                pause_sig = max(pause_sig, 0.75)

        # 2) 句法收口
        tail = cur["text"][-1:] if cur["text"] else ""
        if tail in "。！？!?；;…":
            punct_sig = 1.0
        elif tail in "，,、：:":
            punct_sig = 0.5
        else:
            punct_sig = 0.15

        # 3) 话题漂移
        left = _bigrams(_window_text(blocks, i, 3))
        right = _bigrams(nxt["text"] + (blocks[i + 2]["text"] if i + 2 < n else ""))
        topic_sig = max(0.0, min(1.0, 1.0 - _cos(left, right)))

        # 4) 镜头切换（切点已排序，二分定位区间，避免逐点扫描）
        shot_sig = 0.0
        if shots:
            pos = bisect.bisect_left(shots, cur["end"] - 0.4)
            if pos < len(shots) and shots[pos] <= nxt["start"] + 0.4:
                shot_sig = 1.0

        # 5) 能量突变（停顿后重新起势）
        energy_sig = 0.0
        if db_mean is not None:
            e_cur = db_mean(max(cur["end"] - 3.0, 0.0), cur["end"])
            e_nxt = db_mean(nxt["start"], nxt["start"] + 3.0)
            if e_cur is not None and e_nxt is not None and abs(e_nxt - e_cur) > 6.0:
                energy_sig = min(abs(e_nxt - e_cur) / 20.0, 1.0)

        # 6) 话语标记：出现承接词应抑制切分
        head = nxt["text"][:4]
        discourse_penalty = 0.0
        if any(head.startswith(m) for m in DISCOURSE_START):
            discourse_penalty = 1.0
        if any(cur["text"].endswith(m) for m in INCOMPLETE_END):
            discourse_penalty = max(discourse_penalty, 0.8)

        score = (
            cfg.w_pause * pause_sig
            + cfg.w_punct * punct_sig
            + cfg.w_topic * topic_sig
            + cfg.w_shot * shot_sig
            + cfg.w_energy * energy_sig
            - cfg.w_discourse * discourse_penalty
        )
        score = max(0.0, min(1.0, score + 0.18))
        # 强边界：明显停顿 + 句号 + 镜头切换
        if pause_sig > 0.8 and punct_sig == 1.0 and shot_sig > 0:
            score = max(score, cfg.force_boundary_score)
        scores.append(round(float(score), 4))
    return scores


def _build_db_mean(
    times: Any, db: Any
) -> Callable[[float, float], float | None] | None:
    """用前缀和把区间能量均值降到 O(1)，长视频下避免逐点扫描。"""
    arr = np.asarray(db, dtype=np.float32)
    t = np.asarray(times, dtype=np.float32)
    if arr.size < 2 or t.size != arr.size:
        return None
    step = float(t[1] - t[0])
    t0 = float(t[0])
    if step <= 0:
        return None
    prefix = np.concatenate(([0.0], np.cumsum(arr, dtype=np.float64)))

    def mean(lo: float, hi: float) -> float | None:
        if hi <= lo:
            return None
        i = max(int((lo - t0) / step), 0)
        j = min(int((hi - t0) / step) + 1, arr.size)
        if j <= i:
            return None
        return float((prefix[j] - prefix[i]) / (j - i))

    return mean


# ---------------------------------------------------------------- 约束 DP
def dp_segment(
    blocks: list[dict[str, Any]],
    scores: list[float],
    cfg: SegmentConfig,
) -> list[tuple[int, int]]:
    """返回 [(start_idx, end_idx)]，闭区间；最大化边界分 - 段内发散惩罚。"""
    return _dp_spans(
        blocks,
        scores,
        min_units=cfg.min_sentences,
        min_s=cfg.min_segment_s,
        max_s=cfg.max_segment_s,
        lam=cfg.lam_dispersion,
    )


def _dp_spans(
    blocks: list[dict[str, Any]],
    scores: list[float],
    min_units: int,
    min_s: float,
    max_s: float,
    lam: float,
) -> list[tuple[int, int]]:
    """通用约束 DP：语音分支与视觉分支只在参数上不同。"""
    n = len(blocks)
    if n == 0:
        return []
    if n < min_units or blocks[-1]["end"] - blocks[0]["start"] <= min_s:
        return [(0, n - 1)]

    adj = scores  # 长度 n-1
    prefix = [0.0]
    for s in adj:
        prefix.append(prefix[-1] + (1.0 - s))  # 用 1-s 表示相邻差异

    def dispersion(j: int, i: int) -> float:
        if i <= j:
            return 0.0
        return (prefix[i] - prefix[j]) / (i - j)

    NEG = -1e9
    best = [NEG] * n
    prev = [-1] * n
    for i in range(n):
        for j in range(0, i - min_units + 2):
            dur = blocks[i]["end"] - blocks[j]["start"]
            if dur > max_s and j < i:
                continue
            # 首段可以很早开始；非首段必须够长（末段允许短一些）
            if j > 0 and dur < min_s and i != n - 1:
                continue
            boundary = 1.0 if i == n - 1 else adj[i]
            gain = boundary - lam * dispersion(j, i)
            base = best[j - 1] if j > 0 else 0.0
            if base <= NEG / 2:
                continue
            if base + gain > best[i]:
                best[i] = base + gain
                prev[i] = j
    if best[n - 1] <= NEG / 2:
        # 约束过严时退化为等长切分，保证一定有输出
        return _fallback_split(blocks, min_s, min_units)

    spans: list[tuple[int, int]] = []
    i = n - 1
    while i >= 0:
        j = prev[i]
        if j < 0:
            j = 0
        spans.append((j, i))
        i = j - 1
    return list(reversed(spans))


def _fallback_split(blocks: list[dict[str, Any]], min_s: float, min_units: int = 1) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for i in range(len(blocks)):
        if blocks[i]["end"] - blocks[start]["start"] >= min_s:
            spans.append((start, i))
            start = i + 1
    if start < len(blocks):
        spans.append((start, len(blocks) - 1))
    # 兜底也要守住最少单元数：不足的尾巴并回前一段，避免出现单镜头碎片段
    if min_units > 1 and len(spans) > 1:
        merged: list[tuple[int, int]] = [spans[0]]
        for sp in spans[1:]:
            if sp[1] - sp[0] + 1 < min_units:
                merged[-1] = (merged[-1][0], sp[1])
            else:
                merged.append(sp)
        spans = merged
    return spans or [(0, len(blocks) - 1)]



# ---------------------------------------------------------------- 完整性修复
def _is_incomplete_tail(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and stripped.endswith(INCOMPLETE_END)


def _is_dependent_head(text: str) -> bool:
    head = text.strip()[:4]
    return bool(head) and any(head.startswith(m) for m in DISCOURSE_START)


def segment_blocks(
    blocks: list[dict[str, Any]],
    shots: list[float],
    pauses: list[tuple[float, float, float]],
    energy_times: Any,
    energy_db: Any,
    cfg: SegmentConfig,
) -> tuple[list[Segment], list[float]]:
    db_mean = _build_db_mean(energy_times, energy_db)
    scores = boundary_scores(blocks, shots, pauses, db_mean, cfg)
    spans = dp_segment(blocks, scores, cfg)

    n = len(blocks)
    flags_by_idx: dict[int, list[str]] = {}

    # 首句依赖前文 → 向前并段
    for k in range(1, len(spans)):
        j, i = spans[k]
        if _is_dependent_head(blocks[j]["text"]):
            pj, pi = spans[k - 1]
            merged_dur = blocks[i]["end"] - blocks[pj]["start"]
            if merged_dur <= cfg.max_segment_s:
                spans[k - 1] = (pj, i)
                spans[k] = (-1, -1)
                flags_by_idx.setdefault(k - 1, []).append("extended_backward_for_anaphora")

    # 尾句未完结 → 向后并段
    for k in range(len(spans) - 1):
        j, i = spans[k]
        if j < 0:
            continue
        if _is_incomplete_tail(blocks[i]["text"]):
            nj, ni = spans[k + 1]
            if nj >= 0 and blocks[ni]["end"] - blocks[j]["start"] <= cfg.max_segment_s:
                spans[k] = (j, ni)
                spans[k + 1] = (-1, -1)
                flags_by_idx.setdefault(k, []).append("extended_forward_for_incomplete_tail")

    spans = [s for s in spans if s[0] >= 0]

    # 步骤链识别：把「第一步/第二步…」绑定成组，合成时必须整组使用
    groups = _detect_step_groups(blocks, spans)

    segments: list[Segment] = []
    for idx, (j, i) in enumerate(spans):
        seg_blocks = blocks[j : i + 1]
        text = "".join(b["text"] for b in seg_blocks)
        boundary = 1.0 if i == n - 1 else scores[i] if i < len(scores) else 0.5
        gid, step = groups.get(idx, (None, None))
        flags = flags_by_idx.get(idx, [])
        if blocks[i]["end"] - blocks[j]["start"] > cfg.max_segment_s:
            # 单个超长块无法再切，显式标记供下游感知
            flags.append("oversized_single_block")
        seg = Segment(
            segment_id=f"seg{idx:04d}",
            start=float(seg_blocks[0]["start"]),
            end=float(seg_blocks[-1]["end"]),
            block_ids=[b["block_id"] for b in seg_blocks],
            text=text,
            boundary_confidence=float(boundary),
            integrity_flags=flags,
            group_id=gid,
            step_index=step,
        )
        segments.append(seg)
    return segments, scores


def _detect_step_groups(
    blocks: list[dict[str, Any]], spans: list[tuple[int, int]]
) -> dict[int, tuple[str | None, int | None]]:
    """识别步骤链所在段，返回 {段序号: (group_id, step_index)}。"""
    result: dict[int, tuple[str | None, int | None]] = {}
    group_counter = 0
    for k, (j, i) in enumerate(spans):
        if j < 0:
            continue
        hit = None
        for bidx in range(j, i + 1):
            text = blocks[bidx]["text"]
            for m in STEP_MARKERS:
                if text.startswith(m):
                    hit = m
                    break
            if hit:
                break
        if hit:
            prev = result.get(k - 1) if k > 0 else None
            dur = blocks[i]["end"] - blocks[j]["start"]
            # 「其次/再次/最后」紧跟在上一步之后时归入同一组；「首先/第一步」永远开新组
            can_continue = (
                prev is not None
                and hit not in _STEP_START_MARKERS
                and (prev[1] or 0) < _STEP_GROUP_MAX
                and dur <= _STEP_SEG_MAX_S
            )
            if can_continue:
                result[k] = (prev[0], (prev[1] or 1) + 1)
            elif hit in _STEP_START_MARKERS:
                group_counter += 1
                result[k] = (f"grp{group_counter:02d}", 1)
            # 列表中途达到上限：直接结束该组，不再新开
        elif k > 0 and (k - 1) in result:
            gid, step = result[k - 1]
            # 有界延续：超过步数上限或遇到长段就结束，避免把列表之后的正文全吞进同一组
            dur = blocks[i]["end"] - blocks[j]["start"]
            if (step or 0) < _STEP_GROUP_MAX and dur <= _STEP_SEG_MAX_S:
                result[k] = (gid, (step or 1) + 1)
    return result


# ---------------------------------------------------------------- 视觉分段
def build_visual_units(
    shots: list[float],
    duration: float,
    max_unit_s: float = 8.0,
    min_shot_s: float = 0.6,
) -> list[dict[str, Any]]:
    """把镜头切点变成视觉单元：短镜头合并，超长镜头均分成虚拟单元。

    视觉分支没有句子块可用，镜头就是最小单位。单个长镜头（固定机位、录屏）
    不切分会导致整段无法被 DP 拆开，因此按 max_unit_s 均分，并把这类边界
    的 cut_strength 压到 0.15，让打分知道它不是真实镜头切换。
    """
    if duration <= 0:
        return []
    cuts = sorted({round(float(x), 3) for x in shots if 0.2 < float(x) < duration - 0.2})
    bounds = [0.0] + cuts + [float(duration)]
    raw: list[tuple[float, float, float]] = []
    for a, b in zip(bounds, bounds[1:]):
        if b - a < min_shot_s and raw:
            # 闪光帧/转场碎片并进前一个镜头，避免制造大量几帧的单元
            raw[-1] = (raw[-1][0], b, 1.0)
            continue
        raw.append((a, b, 1.0))

    units: list[dict[str, Any]] = []
    for a, b, cut in raw:
        span = b - a
        parts = max(1, int(math.ceil(span / max_unit_s - 1e-6)))
        step = span / parts
        for k in range(parts):
            u_start = round(a + k * step, 3)
            u_end = round(b if k == parts - 1 else a + (k + 1) * step, 3)
            units.append(
                {
                    "block_id": "",  # 统一编号
                    "start": u_start,
                    "end": u_end,
                    "duration": round(u_end - u_start, 3),
                    # 真实切点 1.0；长镜头均分出来的虚拟边界只有 0.15
                    "cut_strength": 1.0 if (cut == 1.0 and k == 0) else 0.15,
                    "text": "",
                    "cut_points": [u_start, round((u_start + u_end) / 2, 3), u_end],
                }
            )
    for idx, u in enumerate(units):
        u["block_id"] = f"v{idx:04d}"
    return units


def _cos_hist(a: Any, b: Any) -> float:
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 0 or nb <= 0:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def visual_boundary_scores(units: list[dict[str, Any]], cfg: VisionConfig) -> list[float]:
    """视觉边界打分：镜头切换强度 + 画面相似度 + 文字变化 + 亮度/运动突变。"""
    n = len(units)
    if n < 2:
        return []
    scores: list[float] = []
    for i in range(n - 1):
        cur, nxt = units[i], units[i + 1]
        cut_sig = float(nxt.get("cut_strength", 1.0))
        vsim_sig = max(0.0, min(1.0, 1.0 - _cos_hist(cur.get("hist"), nxt.get("hist"))))
        ta, tb = cur.get("tokens") or set(), nxt.get("tokens") or set()
        union = ta | tb
        ocr_sig = 0.0 if not union else 1.0 - len(ta & tb) / len(union)
        color_sig = min(abs(float(nxt.get("brightness", 0.0)) - float(cur.get("brightness", 0.0))) / 0.25, 1.0)
        motion_sig = min(abs(float(nxt.get("motion", 0.0)) - float(cur.get("motion", 0.0))) / 0.08, 1.0)
        rest = max(float(cur.get("motion", 0.0)), float(nxt.get("motion", 0.0)))
        stability_sig = max(0.0, min(1.0, 1.0 - rest / 0.06))

        score = (
            cfg.w_cut * cut_sig
            + cfg.w_vsim * vsim_sig
            + cfg.w_ocr * ocr_sig
            + cfg.w_color * color_sig
            + cfg.w_motion * motion_sig
            + cfg.w_stability * stability_sig
        )
        score = max(0.0, min(1.0, score))
        # 硬切 + 画面差异大 + 文字变化明显，三证齐全时视为不可跨越的段落边界
        if cut_sig >= 1.0 and vsim_sig >= 0.55 and ocr_sig >= 0.6:
            score = max(score, cfg.force_boundary_score)
        scores.append(round(float(score), 4))
    return scores


def segment_visual(
    units: list[dict[str, Any]],
    scores: list[float],
    cfg: VisionConfig,
) -> tuple[list[Segment], list[float]]:
    """视觉分支的全局分段：复用同一套约束 DP，只换单位与信号。"""
    if not units:
        return [], []
    spans = _dp_spans(
        units,
        scores,
        min_units=max(cfg.min_units, 1),
        min_s=cfg.min_segment_s,
        max_s=cfg.max_segment_s,
        lam=cfg.lam_dispersion,
    )
    n = len(units)
    segments: list[Segment] = []
    for idx, (j, i) in enumerate(spans):
        seg_units = units[max(j, 0) : i + 1]
        if not seg_units:
            continue
        text = " ".join(
            dict.fromkeys(u["text"].strip() for u in seg_units if u.get("text", "").strip())
        )
        boundary = 1.0 if i == n - 1 else scores[i] if i < len(scores) else 0.5
        flags = ["visual_only"]
        if i < n - 1 and units[i + 1].get("cut_strength", 1.0) < 1.0:
            flags.append("virtual_boundary")
        if seg_units[-1]["end"] - seg_units[0]["start"] > cfg.max_segment_s:
            flags.append("oversized_single_block")
        segments.append(
            Segment(
                segment_id=f"seg{idx:04d}",
                start=float(seg_units[0]["start"]),
                end=float(seg_units[-1]["end"]),
                block_ids=[u["block_id"] for u in seg_units],
                text=text,
                boundary_confidence=float(boundary),
                integrity_flags=flags,
            )
        )
    return segments, scores

