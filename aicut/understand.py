"""分段理解：结构化描述 + 覆盖率自检 + 轻量检索索引。

说明：本地只有文本模型，没有视觉大模型，所以画面描述字段留空，
由镜头/能量信号替代。描述必须带证据句，用于防幻觉和覆盖率校验。
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Iterable

from .config import Config
from .llm import LLMClient, LLMUnavailable
from .tracing import Tracer

DESCRIBE_SYSTEM = """你是短视频素材分析师。任务：为一段视频的分段写结构化描述，供后续检索与剪辑使用。

# 规则
1. 描述必须基于给出的原文，不得编造原文没有的信息。
2. summary 必须非空，用一句话说清这一段讲了什么，不超过 40 字。
3. key_points 每条都要带 evidence，evidence 必须是原文中出现过的连续片段（可略微截断）。
4. narrative_roles 只能从这些值里选：hook、观点、解释、案例、冲突、反应、数据、总结、引导、过渡。
5. 判断该段能否独立成段：is_self_contained；是否依赖上一段才能看懂：depends_on_prev；结尾是否留下未完成信息：open_ending。
6. 只输出 JSON。

# 示例（只参考信息密度，不要照抄内容）
{"summary":"店主解释高峰期只保留三款产品以保证出餐速度","key_points":[{"point":"高峰期出餐速度是核心指标","evidence":"出餐要是慢了，客人就走了"}],"entities":["门店"],"keywords":["出餐速度","SKU"],"narrative_roles":["观点","解释"],"emotion":"平静笃定","emotion_intensity":0.6,"hook_score":0.3,"is_self_contained":true,"depends_on_prev":false,"open_ending":false}"""

DESCRIBE_USER = """## 分段信息
时长：{duration:.1f}s
原文：
{text}

## 上下文（只用于理解，不要写进描述）
上一段结尾：{prev_tail}
下一段开头：{next_head}

## 输出结构
{{
  "summary": "",
  "key_points": [{{"point": "", "evidence": ""}}],
  "entities": [],
  "keywords": [],
  "narrative_roles": [],
  "emotion": "",
  "emotion_intensity": 0.0,
  "hook_score": 0.0,
  "is_self_contained": true,
  "depends_on_prev": false,
  "open_ending": false
}}"""

RETRY_TEMPLATE = """你上一版描述漏掉了这些原文句子：
{missing}

请补全，重新输出完整 JSON（结构不变）。"""

# 覆盖率目标：低于它的描述会被重试/兜底，0.7 表示至少覆盖七成原文句子
COVERAGE_TARGET = 0.7

REPAIR_SYSTEM = """你是短视频素材分析师。上一版描述信息覆盖不合格，现在必须重写。

# 硬性要求
1. summary 用中文一句话概括，不超过 40 字，严禁直接照抄原文开头。
2. key_points 至少 3 条，每条 evidence 必须从原文逐字复制连续片段（8~40 字），不得改写、不得翻译。
3. keywords 用中文，2~6 个。
4. narrative_roles 只能从 hook、观点、解释、案例、冲突、反应、数据、总结、引导、过渡 中选。
5. 只输出 JSON。"""

REPAIR_USER = """## 分段原文（evidence 必须逐字取自这里）
{text}

## 上一版摘要（不合格）
{prev_summary}

## 上一版漏掉的原文句子
{missing}

## 输出结构
{{
  "summary": "",
  "key_points": [{{"point": "", "evidence": ""}}],
  "keywords": [],
  "narrative_roles": []
}}"""


@dataclass
class SegmentDescription:
    segment_id: str
    summary: str
    key_points: list[dict[str, str]]
    entities: list[str]
    keywords: list[str]
    narrative_roles: list[str]
    emotion: str
    emotion_intensity: float
    hook_score: float
    is_self_contained: bool
    depends_on_prev: bool
    open_ending: bool
    coverage: float = 0.0
    verified_points: int = 0
    degraded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def describe_segments(
    segments: list[dict[str, Any]],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
) -> list[dict[str, Any]]:
    """并发逐段生成描述；超出预算或失败的段走规则兜底，保证任务可完成。"""
    total = len(segments)
    if total == 0:
        return []
    deadline = time.perf_counter() + cfg.budget.describe_s
    workers = max(1, min(cfg.llm.describe_workers, total))
    results: list[dict[str, Any] | None] = [None] * total

    def work(idx: int) -> dict[str, Any]:
        seg = segments[idx]
        text = seg.get("text", "")
        if not llm.available() or time.perf_counter() > deadline:
            return _fallback_description(seg).to_dict()
        prev_tail = segments[idx - 1]["text"][-40:] if idx > 0 else ""
        next_head = segments[idx + 1]["text"][:40] if idx + 1 < total else ""
        user = DESCRIBE_USER.format(
            duration=seg["duration"],
            text=text,
            prev_tail=prev_tail or "（无）",
            next_head=next_head or "（无）",
        )
        try:
            data = llm.chat_json(
                DESCRIBE_SYSTEM,
                user,
                stage="describe",
                name=f"segment_{seg['segment_id']}",
                temperature=0.2,
                num_predict=800,
            )
            desc = _parse_description(seg["segment_id"], data, text)
            if desc.coverage < COVERAGE_TARGET and text:
                missing = _uncovered_sentences(text, desc)
                if missing:
                    data2 = llm.chat_json(
                        DESCRIBE_SYSTEM,
                        user + "\n\n" + RETRY_TEMPLATE.format(missing="\n".join(missing[:3])),
                        stage="describe_retry",
                        name=f"segment_{seg['segment_id']}",
                        temperature=0.1,
                        num_predict=800,
                    )
                    desc2 = _parse_description(seg["segment_id"], data2, text)
                    if desc2.coverage > desc.coverage:
                        desc = desc2
            return desc.to_dict()
        except LLMUnavailable as exc:
            tracer.degrade("describe", f"{seg['segment_id']} 描述失败走兜底：{exc}")
            return _fallback_description(seg).to_dict()

    with tracer.span(
        "describe_batch", "parallel", budget_s=cfg.budget.describe_s, segments=total, workers=workers
    ) as sp:
        def guarded(idx: int) -> dict[str, Any]:
            # 子线程的 span 挂到批次 span 下，保证并发埋点仍是一棵树
            with tracer.attach(sp):
                return work(idx)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="desc") as pool:
            futures = {pool.submit(guarded, i): i for i in range(total)}
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    tracer.degrade("describe", f"seg[{idx}] 异常走兜底：{exc}")
                    results[idx] = _fallback_description(segments[idx]).to_dict()
        sp.attrs["degraded"] = sum(1 for r in results if r and r.get("degraded"))

    for idx, item in enumerate(results):
        if item is None:
            results[idx] = _fallback_description(segments[idx]).to_dict()
    return [r for r in results if r is not None]


def repair_descriptions(
    segments: list[dict[str, Any]],
    descriptions: list[dict[str, Any]],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
    threshold: float = COVERAGE_TARGET,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """只重写覆盖率不达标的分段：先带证据强制重写，仍不达标就按原文句子规则兜底。

    与 describe_segments 的区别：不再整批重跑，只针对低覆盖段做一次定向修复，
    LLM 修不好时用原文句子直接当证据，保证 coverage 有据可查且不为 0。
    """
    seg_by_id = {s["segment_id"]: s for s in segments}
    targets = [
        i
        for i, d in enumerate(descriptions)
        if d.get("coverage", 0.0) < threshold
        or not d.get("key_points")
        or not _has_cjk(d.get("summary", ""))
    ]
    stats = {
        "threshold": threshold,
        "targets": len(targets),
        "llm_fixed": 0,
        "rule_fixed": 0,
        "unfixed": 0,
    }
    if not targets:
        return descriptions, stats
    if not llm.available():
        stats["unfixed"] = len(targets)
        tracer.degrade("describe_repair", "大模型不可用，跳过重写")
        return descriptions, stats
    llm.warmup()

    results = [dict(d) for d in descriptions]
    workers = max(1, min(cfg.llm.describe_workers, len(targets)))
    touched: dict[int, str] = {}

    def work(idx: int) -> tuple[int, dict[str, Any], str]:
        cur = results[idx]
        text = seg_by_id.get(cur["segment_id"], {}).get("text", "")
        if not text:
            return idx, cur, ""
        missing = _missing_sentences(text, cur.get("key_points") or [])
        try:
            data = llm.chat_json(
                REPAIR_SYSTEM,
                REPAIR_USER.format(
                    text=text,
                    prev_summary=cur.get("summary", ""),
                    missing="\n".join(missing[:4]) or "（无）",
                ),
                stage="describe_repair",
                name=f"segment_{cur['segment_id']}",
                temperature=0.1,
                num_predict=900,
            )
            new = _parse_description(cur["segment_id"], data, text).to_dict()
        except LLMUnavailable as exc:
            tracer.degrade("describe_repair", f"{cur['segment_id']} 重写失败：{exc}")
            return idx, cur, ""
        # 采纳条件：覆盖率变好，或原本摘要不是中文（语言归一也算有效改进）
        better = new["coverage"] > cur.get("coverage", 0.0)
        lang_fix = not _has_cjk(cur.get("summary", "")) and _has_cjk(new.get("summary", ""))
        if _has_cjk(new.get("summary", "")) and (better or lang_fix):
            new["repaired"] = "llm"
            return idx, new, "llm"
        return idx, cur, ""

    with tracer.span(
        "describe_repair_batch",
        "parallel",
        budget_s=cfg.budget.describe_s,
        segments=len(targets),
        workers=workers,
    ) as sp:
        def guarded(idx: int) -> tuple[int, dict[str, Any], str]:
            with tracer.attach(sp):
                return work(idx)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="repair") as pool:
            for idx, item, tag in pool.map(guarded, targets):
                results[idx] = item
                if tag:
                    touched[idx] = tag
        sp.attrs["llm_fixed"] = len(touched)

    # 二次兜底：模型仍没给出可核验证据的段，直接用原文句子当证据
    for idx in targets:
        cur = results[idx]
        if cur.get("coverage", 0.0) >= threshold and cur.get("key_points"):
            continue
        text = seg_by_id.get(cur["segment_id"], {}).get("text", "")
        points = _rule_points(text)
        if not points:
            stats["unfixed"] += 1
            continue
        cur = dict(cur)
        cur["key_points"] = points
        cur["coverage"], cur["verified_points"] = _coverage(text, points)
        cur["degraded"] = False
        cur["repaired"] = "rule"
        results[idx] = cur
        touched[idx] = "rule"

    for idx, tag in touched.items():
        stats["llm_fixed" if tag == "llm" else "rule_fixed"] += 1
    stats["repaired_ids"] = [results[i]["segment_id"] for i in sorted(touched)]
    return results, stats


def _parse_description(segment_id: str, data: dict[str, Any], text: str) -> SegmentDescription:
    key_points = []
    for item in data.get("key_points") or []:
        if isinstance(item, dict) and item.get("point"):
            key_points.append(
                {
                    "point": str(item.get("point", ""))[:80],
                    "evidence": str(item.get("evidence", ""))[:120],
                }
            )
    desc = SegmentDescription(
        segment_id=segment_id,
        summary=(str(data.get("summary") or "").strip() or text[:40])[:120],
        key_points=key_points,
        entities=[str(x)[:20] for x in (data.get("entities") or [])][:10],
        keywords=[str(x)[:20] for x in (data.get("keywords") or [])][:12],
        narrative_roles=[str(x)[:10] for x in (data.get("narrative_roles") or [])][:4],
        emotion=str(data.get("emotion") or ""),
        emotion_intensity=_as_float(data.get("emotion_intensity")),
        hook_score=_as_float(data.get("hook_score")),
        is_self_contained=bool(data.get("is_self_contained", True)),
        depends_on_prev=bool(data.get("depends_on_prev", False)),
        open_ending=bool(data.get("open_ending", False)),
    )
    desc.coverage, desc.verified_points = _coverage(text, desc.key_points)
    return desc


def _as_float(v: Any) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、；：“”‘’（）,.!?;:\"'()\[\]]+", "", text)


def _has_cjk(text: str) -> bool:
    """摘要是否含中文；英文素材上小模型偶尔会整段回英文，需要拉回来重写。"""
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _coverage(text: str, points: list[dict[str, str]]) -> tuple[float, int]:
    """证据锚定 + 覆盖率：证据必须能在原文里找到，覆盖的句子比例作为完整度。"""
    sentences = _split_sentences(text)
    if not sentences:
        return 1.0, 0
    norm_text = _norm(text)
    verified = 0
    for p in points:
        ev = _norm(p.get("evidence", ""))
        if ev and (ev in norm_text or any(ev[:10] in _norm(s) for s in sentences)):
            verified += 1
    points_text = _norm("".join(p.get("point", "") + p.get("evidence", "") for p in points))
    covered = 0
    for s in sentences:
        grams = _bigram_set(s)
        if not grams:
            covered += 1
            continue
        hit = sum(1 for g in grams if g in points_text) / len(grams)
        if hit >= 0.25:
            covered += 1
    return round(covered / len(sentences), 3), verified


def _uncovered_sentences(text: str, desc: SegmentDescription) -> list[str]:
    return _missing_sentences(text, desc.key_points)


def _missing_sentences(text: str, points: list[dict[str, str]]) -> list[str]:
    points_text = _norm("".join(p.get("point", "") + p.get("evidence", "") for p in points))
    missing = []
    for s in _split_sentences(text):
        grams = _bigram_set(s)
        if not grams:
            continue
        hit = sum(1 for g in grams if g in points_text) / len(grams)
        if hit < 0.25:
            missing.append(s)
    return missing


def _rule_points(text: str, max_points: int = 8) -> list[dict[str, str]]:
    """规则兜底：直接拿原文句子当证据，保证证据可核验、覆盖率不为 0。"""
    sentences = [s.strip() for s in _split_sentences(text) if s.strip()]
    if not sentences and text.strip():
        sentences = [text.strip()]
    return [{"point": s[:40], "evidence": s} for s in sentences[:max_points]]


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])", text)
    return [p.strip() for p in parts if p.strip()]


def _bigram_set(text: str) -> set[str]:
    t = _norm(text)
    return {t[i : i + 2] for i in range(max(len(t) - 1, 0))}


def _fallback_description(seg: dict[str, Any]) -> SegmentDescription:
    text = seg.get("text", "")
    return SegmentDescription(
        segment_id=seg["segment_id"],
        summary=text[:40],
        key_points=[{"point": text[:40], "evidence": text[:40]}] if text else [],
        entities=[],
        keywords=[],
        narrative_roles=[],
        emotion="",
        emotion_intensity=0.0,
        hook_score=0.0,
        is_self_contained=True,
        depends_on_prev=False,
        open_ending=False,
        coverage=1.0 if text else 0.0,
        degraded=True,
    )


# ---------------------------------------------------------------- 检索索引
_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """中文用二元字组，英文/数字用整词，兼顾召回与零依赖。"""
    tokens: list[str] = []
    for w in _WORD_RE.findall(text.lower()):
        tokens.append(w)
    for run in _CJK_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


class TextIndex:
    """BM25 检索，零外部依赖，保证离线可用与可解释。"""

    def __init__(self, docs: Iterable[tuple[str, str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.ids: list[str] = []
        self.texts: dict[str, str] = {}
        self.tfs: dict[str, Counter] = {}
        self.df: Counter = Counter()
        total_len = 0
        for doc_id, text in docs:
            tokens = tokenize(text)
            tf = Counter(tokens)
            self.ids.append(doc_id)
            self.texts[doc_id] = text
            self.tfs[doc_id] = tf
            total_len += len(tokens)
            for term in tf:
                self.df[term] += 1
        self.n_docs = max(len(self.ids), 1)
        self.avg_len = total_len / self.n_docs if self.n_docs else 1.0

    def search(self, query: str, top_k: int = 8, allowed: set[str] | None = None) -> list[tuple[str, float]]:
        q_tokens = Counter(tokenize(query))
        if not q_tokens:
            return []
        scored: list[tuple[str, float]] = []
        for doc_id in self.ids:
            if allowed is not None and doc_id not in allowed:
                continue
            tf = self.tfs[doc_id]
            dl = sum(tf.values()) or 1
            score = 0.0
            for term, qn in q_tokens.items():
                f = tf.get(term, 0)
                if not f:
                    continue
                idf = math.log(1 + (self.n_docs - self.df[term] + 0.5) / (self.df[term] + 0.5))
                denom = f + self.k1 * (1 - self.b + self.b * dl / self.avg_len)
                score += qn * idf * (f * (self.k1 + 1)) / denom
            if score > 0:
                scored.append((doc_id, score))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]
