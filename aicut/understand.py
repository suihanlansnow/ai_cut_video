"""分段理解：结构化描述 + 覆盖率自检 + 轻量检索索引。

说明：本地只有文本模型，没有视觉大模型，所以画面描述字段留空，
由镜头/能量信号替代。描述必须带证据句，用于防幻觉和覆盖率校验。
"""

from __future__ import annotations

import base64
import math
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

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

VISUAL_DESCRIBE_SYSTEM = """你是短视频素材分析师。这段素材没有音轨，你只能依据「画面文字（OCR）」和「画面统计」做描述。

# 硬性规则
1. 只能使用给出的画面文字与统计事实，不得编造人物身份、地点、品牌、剧情或台词。
2. summary 用中文一句话说明这段画面是什么，不超过 40 字；优先概括画面文字的主题。
3. key_points 给 2~4 条（至少 2 条）。每条 evidence 必须严格以「mm:ss.s」时间戳开头，时间取自给出的时间范围或抽帧时间点，格式如："00:12.4 画面文字：团队讨论白板记录"；时间戳后必须跟具体画面事实，不能只有一个时间。
4. 不得输出「未提及」「无法判断」「没有信息」这类空话，没有依据就不写这一条。
5. keywords 用中文，2~6 个，优先取画面文字里的关键词。
6. narrative_roles 只能从 hook、观点、解释、案例、冲突、反应、数据、总结、引导、过渡 中选，至少给 1 个。
7. 只输出 JSON。"""

VISUAL_RETRY_HINT = """【格式修正要求】下面这段是给分析师的格式要求，不是画面内容，严禁把它写进 summary、point 或 evidence。
请重写：至少 2 条 key_points，每条 evidence 形如 "00:12.4 画面文字：…" 或 "00:12.4 抽帧统计：…"，时间必须落在上面给出的时间范围内，时间戳后要有具体画面事实。只输出 JSON。"""


VISUAL_DESCRIBE_USER = """## 分段信息
时间范围：{start_ts} - {end_ts}（{duration:.1f}s，{units} 个镜头）
画面文字（OCR，按镜头顺序）：
{ocr_text}

## 画面统计
平均亮度 {brightness:.3f}；运动量 {motion:.3f}；细节强度 {detail:.3f}
抽帧时间点：{frames}

## 输出结构
{{
  "summary": "",
  "key_points": [{{"point": "", "evidence": ""}}],
  "keywords": [],
  "narrative_roles": []
}}"""

# 视觉大模型：一帧一次调用，模型只描述看到的东西，时间戳一律由系统注入
VISUAL_VLM_SYSTEM = """你是短视频画面分析员。用户会给你同一段无音轨视频里的一帧画面，请只描述这一帧上真实可见的内容。

# 硬性规则
1. 只写画面里确实看得见的东西，不得推测人物身份、姓名、机构、品牌、剧情或台词；看不清就留空。
2. 不要输出任何时间戳、时间段或“第几帧”，时间由系统标注。
3. summary 用中文一句话说明这一帧在拍什么，不超过 30 字，不要照抄画面文字。
4. actions 写画面中正在发生的动作，objects 写画面里的主要物体与场景元素，各 0~4 条，每条 4~20 字。
5. visible_text 逐字抄写画面中清晰可读的文字，不要翻译、不要润色、不要编造；没有就给空数组。
6. confidence 用 0~1 表示你对这一帧描述的把握。
7. 只输出 JSON，不要解释。"""

VISUAL_VLM_USER = """这一帧的时间点是 {ts}，属于分段 {start_ts}-{end_ts}（同段共抽 {others} 帧）。

## 输出结构
{{
  "summary": "",
  "actions": [],
  "objects": [],
  "visible_text": [],
  "confidence": 0.0
}}"""

# 视觉描述的证据条数基准：2 条即可判定覆盖完整（短镜头凑不出 3 条真实事实）
VISUAL_EVIDENCE_TARGET = 2
_TS_RE = re.compile(r"(\d{1,2}):(\d{2}(?:\.\d+)?)")
# 重写提示可能被小模型当画面内容复述，落库前统一清洗
_INSTRUCTION_LEAK = ("【格式修正要求】", "格式修正要求", "不是画面内容")


def _clean_model_text(text: str) -> str:
    for marker in _INSTRUCTION_LEAK:
        text = text.replace(marker, "")
    return text.strip(" 　:：,，")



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
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """并发逐段生成描述；超出预算或失败的段走规则兜底，保证任务可完成。

    `on_progress(已完成段数, 总段数)` 每完成一段回报一次，供界面显示理解进度。
    """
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
            done = 0
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    tracer.degrade("describe", f"seg[{idx}] 异常走兜底：{exc}")
                    results[idx] = _fallback_description(segments[idx]).to_dict()
                done += 1
                if on_progress is not None:
                    on_progress(done, total)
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


# ---------------------------------------------------------------- 视觉分支描述
_ROLE_SET = {"hook", "观点", "解释", "案例", "冲突", "反应", "数据", "总结", "引导", "过渡"}
_VISUAL_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}")


def _ts(seconds: float) -> str:
    s = max(0.0, float(seconds))
    m = int(s // 60)
    return f"{m:02d}:{s - m * 60:04.1f}"


def _dedupe_text(text: str) -> str:
    """同一张幻灯片被多个镜头重复识别时，去掉重复片段，避免摘要出现复读。"""
    parts = [p for p in re.split(r"\s+", (text or "").strip()) if p]
    if len(parts) <= 1:
        return (text or "").strip()
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return " ".join(out)


def _visual_context(seg: dict[str, Any]) -> dict[str, Any]:
    v = seg.get("visual") or {}
    return {
        "units": int(v.get("units") or len(seg.get("block_ids") or []) or 1),
        "brightness": float(v.get("brightness") or 0.0),
        "motion": float(v.get("motion") or 0.0),
        "detail": float(v.get("detail") or 0.0),
        "frames": [float(x) for x in (v.get("frames") or [])],
        "frame_files": [str(x) for x in (v.get("frame_files") or [])],
        "start": float(seg.get("start") or 0.0),
        "end": float(seg.get("end") or 0.0),
    }


def _visual_keywords(text: str, limit: int = 6) -> list[str]:
    """从画面文字里抽关键词：短词优先，长句块拆成二元字组。"""
    words: list[str] = []
    for w in _VISUAL_WORD_RE.findall(text):
        # 整句没有检索价值，交给二元字组；短词保留原样
        if len(w) > 6 or w in words:
            continue
        words.append(w)
        if len(words) >= limit:
            return words[:limit]
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        for i in range(len(run) - 1):
            gram = run[i : i + 2]
            if gram not in words:
                words.append(gram)
            if len(words) >= limit:
                return words[:limit]
    return words[:limit]


_STATS_WORDS = ("亮度", "运动", "细节", "镜头", "抽帧", "统计", "分段", "时间")
_EVIDENCE_PREFIXES = ("画面文字：", "画面文字:", "抽帧统计：", "抽帧统计:", "画面：", "画面:")


def _evidence_body(tail: str) -> str:
    """去掉「画面：」「画面文字：」这类来源前缀，只留事实本体。"""
    body = tail
    for prefix in _EVIDENCE_PREFIXES:
        if prefix in body:
            body = body.split(prefix, 1)[1]
            break
    return body


def _evidence_grounded(tail: str, ocr_norm: str) -> bool:
    """没有视觉大模型时，画面事实只能靠 OCR 原文或统计量背书。

    证据里出现的名词性短语只要有一个能在本段 OCR 文本里找到，就认为有据可依；
    纯统计描述（亮度/运动/镜头数等）直接放行；其余视为模型编造。
    """
    body = _evidence_body(tail)
    runs = re.findall(r"[\u4e00-\u9fff]{2,}", body)
    if not runs:
        return True
    if any(run in ocr_norm for run in runs):
        return True
    return any(w in body for w in _STATS_WORDS)


# 视觉大模型的事实只作候选：要么能在本段 OCR 里找到，要么和画面统计量对得上
_VLM_ATTR_WORDS = (
    "背景", "底色", "整体", "画面", "字体", "文字", "文本", "字幕", "标题",
    "标识", "标志", "标牌", "光线", "亮度", "色调", "幕布", "屏幕", "墙面", "地面",
)
_VLM_STAT_HINTS = (
    (("运动", "移动", "走动", "行走", "跑", "跳", "挥手", "抬手", "转身", "动作"), "motion_high"),
    (("静止", "站着", "站立", "不动", "停留", "定格", "坐着"), "motion_low"),
    (("黑", "暗", "夜间", "低光", "阴影"), "dark"),
    (("亮", "白", "明亮", "高光", "曝光"), "bright"),
    (("文字", "字幕", "标题", "大字", "标识", "标志", "logo", "水印"), "text"),
)


def _vlm_grounded(tail: str, ocr_norm: str, ctx: dict[str, Any]) -> bool:
    """视觉大模型事实的互证：OCR 命中，或与亮度/运动等统计量自洽。

    亮度/颜色只能给「属性类」事实背书（背景、字体、标题等），
    否则「白色的云朵」这种凭空物件也会被白色背景的统计量洗成有据。
    """
    body = _evidence_body(tail)
    runs = re.findall(r"[\u4e00-\u9fffA-Za-z]{2,}", body)
    if ocr_norm and any(run in ocr_norm for run in runs):
        return True
    if not runs:
        return False
    attr = any(w in body for w in _VLM_ATTR_WORDS)
    for words, kind in _VLM_STAT_HINTS:
        if not any(w in body for w in words):
            continue
        if kind == "motion_high":
            return ctx["motion"] >= 0.05
        if kind == "motion_low":
            return ctx["motion"] < 0.05
        if not attr:
            continue
        if kind == "dark" and ctx["brightness"] <= 0.35:
            return True
        if kind == "bright" and ctx["brightness"] >= 0.55:
            return True
        if kind == "text" and ocr_norm:
            return True
    return False


def _visual_coverage(
    ctx: dict[str, Any],
    points: list[dict[str, str]],
    ocr: str = "",
    vlm: bool = False,
    confirmed: set[str] | None = None,
) -> tuple[float, int]:
    """视觉口径的覆盖率：证据要带合法时间戳、落在段内，且事实有据可依。

    无原文可比对，所以不能沿用“原文句子覆盖”的口径；这里把证据条数与
    可核验性（时间戳落在段内 + 事实能被 OCR/统计/多帧一致背书）作为判据。
    """
    if not points:
        return 0.0, 0
    start, end = ctx["start"], ctx["end"]
    ocr_norm = _norm(ocr)
    ok_points = confirmed or set()
    verified = 0
    for p in points:
        evidence = str(p.get("evidence") or "")
        m = _TS_RE.search(evidence)
        if not m:
            continue
        sec = int(m.group(1)) * 60 + float(m.group(2))
        # 时间戳之后必须还有实际事实，只有 "00:26.2" 或 "00:24.2 - 00:32.0" 不算可核验证据
        tail = _TS_RE.sub("", evidence[m.end() :])
        if len(re.findall(r"[\u4e00-\u9fffA-Za-z]", tail)) < 4:
            continue
        if vlm:
            # 大模型事实：OCR/统计/多帧互证三者有一即可，否则仍算未核验
            if not (_vlm_grounded(tail, ocr_norm, ctx) or p.get("point") in ok_points):
                continue
        elif ocr_norm and not _evidence_grounded(tail, ocr_norm):
            continue
        if start - 0.6 <= sec <= end + 0.6:
            verified += 1
    return round(min(1.0, verified / VISUAL_EVIDENCE_TARGET), 3), verified


def _visual_rule_description(
    seg: dict[str, Any], idx: int, total: int, ctx: dict[str, Any]
) -> SegmentDescription:
    """纯画面规则描述：只用镜头数、时间、亮度/运动与 OCR 文字，不猜测语义。"""
    ocr = _dedupe_text(seg.get("text") or "")
    dur = max(ctx["end"] - ctx["start"], 0.0)
    mid = (ctx["start"] + ctx["end"]) / 2
    frame_t = ctx["frames"][0] if ctx["frames"] else mid
    points = [
        {
            "point": f"{dur:.1f}s 内共 {ctx['units']} 个镜头",
            "evidence": f"{_ts(ctx['start'])} 段落起始镜头",
        },
        {
            "point": f"平均亮度 {ctx['brightness']:.2f}，运动量 {ctx['motion']:.2f}",
            "evidence": f"{_ts(mid)} 抽帧统计",
        },
    ]
    if ocr:
        points.append(
            {
                "point": f"画面文字：{ocr[:36]}",
                "evidence": f"{_ts(frame_t)} 画面文字：{ocr[:30]}",
            }
        )
    if ocr:
        summary = f"{ocr[:24]}（{ctx['units']} 个镜头 / {dur:.1f}s）"
    else:
        summary = f"{_ts(ctx['start'])} 起 {ctx['units']} 个镜头 / {dur:.1f}s，亮度 {ctx['brightness']:.2f}"
    roles = _visual_roles(ocr, ctx, idx, total)
    coverage, verified = _visual_coverage(ctx, points, ocr)
    return SegmentDescription(
        segment_id=seg["segment_id"],
        summary=summary[:40],
        key_points=points,
        entities=[],
        keywords=_visual_keywords(ocr),
        narrative_roles=roles[:4],
        emotion="",
        emotion_intensity=0.0,
        hook_score=0.0,
        is_self_contained=True,
        depends_on_prev=False,
        open_ending=False,
        coverage=coverage,
        verified_points=verified,
        degraded=True,
    )


def _visual_roles(ocr: str, ctx: dict[str, Any], idx: int, total: int) -> list[str]:
    """模型没给角色时的规则兜底：按有无文字、是否首尾段、画面动静推断。"""
    roles: list[str] = []
    if ocr:
        roles.append("解释")
    if idx == 0:
        roles.append("hook")
    if ctx["motion"] < 0.02 and not ocr:
        roles.append("过渡")
    if idx == total - 1:
        roles.append("总结")
    if not roles:
        roles.append("反应")
    return roles[:4]


_VLM_JUNK_RE = re.compile(
    r"^(无|没有|未识别|无法判断|看不清|空|静态画面|静止画面|动作|物体|场景|画面|文字|文本)$"
)
_VLM_JUNK_WORDS = ("没有其他", "无其他", "未识别", "无法判断", "看不清", "静态画面", "静止画面")


def _vlm_fact_text(text: str) -> str:
    """清洗单条事实：去掉字段名前缀（"文本：xxx"/"颜色: xxx"）、数组残留与引号。"""
    body = _clean_model_text(str(text))
    # 模型偶尔把数组塞进一个字符串："深色背景，白色文字”，“红色图标”]"
    if '","' in body or "”，“" in body:
        body = re.split(r'","|”，“', body, maxsplit=1)[0]
    body = body.strip("[]\"“”[] ")
    if "：" in body or ":" in body:
        head, _, tail = re.split(r"([：:])", body, maxsplit=1)
        if len(head) <= 4 and tail.strip():
            body = tail
    return body.strip("「」'\"‘’“” ").rstrip("。；，").strip()


def _vlm_fact_ok(text: str) -> bool:
    """过滤掉「无动作」「文字」这类占位事实，它们会把覆盖率刷成假高。"""
    body = text.strip()
    if len(body) < 3 or _VLM_JUNK_RE.match(body):
        return False
    if re.match(r"^(无|没有|未|不)", body) and len(body) <= 5:
        return False
    return not any(w in body for w in _VLM_JUNK_WORDS)


def _vlm_keyword(text: str) -> str:
    """关键词只保留本体，去掉长句与标点噪声。"""
    body = _vlm_fact_text(text)
    if len(body) > 12 or any(c in body for c in "，。；、？！"):
        return ""
    return body[:16]


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1) if text[i : i + 2].strip()}


def _vlm_frame_picks(ctx: dict[str, Any], limit: int) -> list[int]:
    """在段内抽帧里等距挑几帧；每帧单独一次调用，不做拼图。"""
    n = min(len(ctx["frames"]), len(ctx["frame_files"]), max(int(limit), 1))
    if n <= 0:
        return []
    if len(ctx["frames"]) == 1 or n == 1:
        return [0]
    step = (len(ctx["frames"]) - 1) / (n - 1)
    return sorted({int(round(i * step)) for i in range(n)})


def _vlm_confirmed(facts: list[tuple[str, str]]) -> set[str]:
    """不同时间点的抽帧给出相近事实时，视为多帧互证（无声素材最可靠的自证方式）。"""
    grams = [_bigrams(text) for _, text in facts]
    out: set[str] = set()
    for i, (stamp_i, text_i) in enumerate(facts):
        for j, (stamp_j, text_j) in enumerate(facts):
            if i == j or stamp_i == stamp_j:
                continue
            a, b = grams[i], grams[j]
            if not a or not b:
                continue
            inter = len(a & b)
            if inter >= 3 and inter / min(len(a), len(b)) >= 0.4:
                out.add(text_i)
                break
    return out


def _describe_visual_vlm(
    seg: dict[str, Any],
    idx: int,
    total: int,
    ctx: dict[str, Any],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
    ocr: str,
) -> SegmentDescription | None:
    """视觉大模型描述：模型只说画面事实，时间戳与互证全部由系统完成。

    返回 None 表示没有可用帧或模型没给出事实，调用方继续走规则描述。
    """
    picks = _vlm_frame_picks(ctx, cfg.vision.vlm_frames)
    if not picks:
        return None
    per_frame: list[tuple[float, dict[str, Any]]] = []
    for i in picks:
        try:
            raw = Path(ctx["frame_files"][i]).read_bytes()
        except OSError:
            continue
        data = llm.chat_json(
            VISUAL_VLM_SYSTEM,
            VISUAL_VLM_USER.format(
                ts=_ts(ctx["frames"][i]),
                start_ts=_ts(ctx["start"]),
                end_ts=_ts(ctx["end"]),
                others=max(len(picks) - 1, 0),
            ),
            stage="describe_visual_vlm",
            name=f"segment_{seg['segment_id']}_f{i}",
            temperature=0.1,
            num_predict=cfg.vision.vlm_num_predict,
            attempts=1,
            model=cfg.vision.vlm_model,
            images=[base64.b64encode(raw).decode()],
            repeat_penalty=cfg.vision.vlm_repeat_penalty,
        )
        per_frame.append((float(ctx["frames"][i]), data))
    if not per_frame:
        return None

    facts: list[tuple[str, str]] = []
    summaries: list[str] = []
    objects: list[str] = []
    keywords: list[str] = []
    for ts_s, data in per_frame:
        stamp = _ts(ts_s)
        summary = _clean_model_text(str(data.get("summary") or ""))
        if summary and summary not in summaries:
            summaries.append(summary)
        for key in ("actions", "objects"):
            for item in data.get(key) or []:
                fact = _vlm_fact_text(item)[:40]
                if not _vlm_fact_ok(fact):
                    continue
                facts.append((stamp, f"画面：{fact}"))
                if key == "objects":
                    objects.append(fact[:20])
        for item in data.get("visible_text") or []:
            text = _vlm_fact_text(item)[:40]
            if len(text) < 2 or not _vlm_fact_ok(text):
                continue
            facts.append((stamp, f"画面文字：{text}"))
            keywords.append(text[:20])

    if not facts:
        return None
    # 同一事实只留最早出现的一条，避免多帧重复刷屏
    seen: set[str] = set()
    points: list[dict[str, str]] = []
    kept: list[tuple[str, str]] = []
    for stamp, body in facts:
        if body in seen:
            continue
        seen.add(body)
        kept.append((stamp, body))
        points.append({"point": body.split("：", 1)[-1][:60], "evidence": f"{stamp} {body}"})
    points = points[:4]
    kept = kept[:4]

    # 多帧互证按「点文本」记账，和 coverage 里的判据保持同一口径
    confirmed = {body.split("：", 1)[-1][:60] for body in _vlm_confirmed(kept)}
    image_facts = [body for _, body in kept if body.startswith("画面：")]
    summary = (summaries[0] if summaries else "") or (
        image_facts[0].split("：", 1)[-1] if image_facts else ""
    )
    # 摘要和事实毫无重叠说明模型在泛泛而谈，宁可退回画面文字
    point_grams: set[str] = set()
    for p in points:
        point_grams |= _bigrams(p["point"])
    if summary and point_grams and not (point_grams & _bigrams(summary)):
        summary = ""
    if not summary:
        summary = _dedupe_text(ocr)[:24] or (
            image_facts[0].split("：", 1)[-1] if image_facts else ""
        )
    keywords = [k for k in dict.fromkeys(keywords + objects)][:8] or _visual_keywords(ocr)
    cleaned_kw: list[str] = []
    for raw in keywords:
        kw = _vlm_keyword(raw)
        if kw and kw not in cleaned_kw:
            cleaned_kw.append(kw)
    keywords = cleaned_kw[:8] or _visual_keywords(ocr)

    desc = SegmentDescription(
        segment_id=seg["segment_id"],
        summary=summary[:60],
        key_points=points,
        entities=[x for x in dict.fromkeys(objects)][:10],
        keywords=keywords,
        narrative_roles=_visual_roles(ocr, ctx, idx, total),
        emotion="",
        emotion_intensity=0.0,
        hook_score=0.0,
        is_self_contained=True,
        depends_on_prev=False,
        open_ending=False,
    )
    desc.coverage, desc.verified_points = _visual_coverage(
        ctx, points, ocr, vlm=True, confirmed=confirmed
    )
    desc.degraded = desc.coverage < COVERAGE_TARGET
    return desc


def _parse_visual_description(
    segment_id: str,
    data: dict[str, Any],
    ctx: dict[str, Any],
    ocr: str,
    idx: int = 0,
    total: int = 1,
) -> SegmentDescription:
    points: list[dict[str, str]] = []
    for item in data.get("key_points") or []:
        if isinstance(item, dict) and item.get("point"):
            points.append(
                {
                    "point": _clean_model_text(str(item.get("point", "")))[:80],
                    "evidence": _clean_model_text(str(item.get("evidence", "")))[:120],
                }
            )
    summary = (_clean_model_text(str(data.get("summary") or "")) or ocr[:40])[:120]
    roles = [str(x)[:10] for x in (data.get("narrative_roles") or []) if str(x) in _ROLE_SET][:4]
    desc = SegmentDescription(
        segment_id=segment_id,
        summary=summary,
        key_points=points,
        entities=[str(x)[:20] for x in (data.get("entities") or [])][:10],
        keywords=[str(x)[:20] for x in (data.get("keywords") or [])][:12]
        or _visual_keywords(ocr),
        narrative_roles=roles or _visual_roles(ocr, ctx, idx, total),
        emotion=str(data.get("emotion") or ""),
        emotion_intensity=_as_float(data.get("emotion_intensity")),
        hook_score=_as_float(data.get("hook_score")),
        is_self_contained=bool(data.get("is_self_contained", True)),
        depends_on_prev=bool(data.get("depends_on_prev", False)),
        open_ending=bool(data.get("open_ending", False)),
    )
    desc.coverage, desc.verified_points = _visual_coverage(ctx, points, ocr)
    desc.degraded = desc.coverage < COVERAGE_TARGET
    return desc


def describe_visual_segments(
    segments: list[dict[str, Any]],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """无音轨素材的分段描述：有视觉大模型就走单帧描述，否则用画面文字/规则兜底。"""
    total = len(segments)
    if total == 0:
        return []
    deadline = time.perf_counter() + cfg.budget.describe_s
    workers = max(1, min(cfg.llm.describe_workers, total))
    results: list[dict[str, Any] | None] = [None] * total
    vlm_model = cfg.vision.vlm_model
    # 只有本地确实存在该视觉模型才启用，避免把图像错发给文本模型
    vlm_on = bool(cfg.vision.vlm_enabled and vlm_model) and llm.has_model(vlm_model)
    if vlm_on:
        # 8GB 卡上文本模型与视觉模型不能共存：先卸文本模型，否则会有一层落到 CPU，吞吐掉到 1/5
        for m in {cfg.llm.model, cfg.llm.model_outline}:
            if m and m != vlm_model:
                llm.release(m)
        llm.warmup(vlm_model)
        tracer.log("visual_vlm", model=vlm_model, frames=cfg.vision.vlm_frames)

    def work(idx: int) -> dict[str, Any]:
        seg = segments[idx]
        ctx = _visual_context(seg)
        ocr = (seg.get("text") or "").strip()
        # 首选视觉大模型：只描述画面，时间戳由系统按抽帧时间注入
        if vlm_on and idx < cfg.vision.vlm_max_segments and time.perf_counter() <= deadline:
            try:
                vlm_desc = _describe_visual_vlm(seg, idx, total, ctx, cfg, llm, tracer, ocr)
                if vlm_desc is not None and _has_cjk(vlm_desc.summary):
                    return vlm_desc.to_dict()
            except LLMUnavailable as exc:
                tracer.degrade("describe_visual_vlm", f"{seg['segment_id']} 视觉模型不可用：{exc}")
        # 没有画面文字时不让文本模型硬猜：规则描述比编造更可靠
        if not llm.available() or time.perf_counter() > deadline or len(ocr) < 4:
            return _visual_rule_description(seg, idx, total, ctx).to_dict()
        user = VISUAL_DESCRIBE_USER.format(
            start_ts=_ts(ctx["start"]),
            end_ts=_ts(ctx["end"]),
            duration=max(ctx["end"] - ctx["start"], 0.0),
            units=ctx["units"],
            ocr_text=ocr[:600],
            brightness=ctx["brightness"],
            motion=ctx["motion"],
            detail=ctx["detail"],
            frames="、".join(_ts(t) for t in ctx["frames"][:5]) or _ts((ctx["start"] + ctx["end"]) / 2),
        )
        try:
            data = llm.chat_json(
                VISUAL_DESCRIBE_SYSTEM,
                user,
                stage="describe_visual",
                name=f"segment_{seg['segment_id']}",
                temperature=0.2,
                num_predict=600,
            )
            desc = _parse_visual_description(seg["segment_id"], data, ctx, ocr, idx, total)
            # 证据条数不足时按格式要求重写一次：模型首轮常漏时间戳
            if desc.verified_points < 2 and len(ocr) >= 4:
                data2 = llm.chat_json(
                    VISUAL_DESCRIBE_SYSTEM,
                    user + "\n\n" + VISUAL_RETRY_HINT,
                    stage="describe_visual_retry",
                    name=f"segment_{seg['segment_id']}",
                    temperature=0.1,
                    num_predict=600,
                )
                desc2 = _parse_visual_description(seg["segment_id"], data2, ctx, ocr, idx, total)
                if desc2.verified_points > desc.verified_points:
                    desc = desc2
            if not _has_cjk(desc.summary):
                # 英文摘要回流时直接用规则描述，避免下游列表混语言
                return _visual_rule_description(seg, idx, total, ctx).to_dict()
            return desc.to_dict()
        except LLMUnavailable as exc:
            tracer.degrade("describe_visual", f"{seg['segment_id']} 视觉描述失败走规则：{exc}")
            return _visual_rule_description(seg, idx, total, ctx).to_dict()

    with tracer.span(
        "describe_visual_batch",
        "parallel",
        budget_s=cfg.budget.describe_s,
        segments=total,
        workers=workers,
    ) as sp:
        def guarded(idx: int) -> dict[str, Any]:
            with tracer.attach(sp):
                return work(idx)

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="vdesc") as pool:
            futures = {pool.submit(guarded, i): i for i in range(total)}
            done = 0
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except Exception as exc:  # noqa: BLE001
                    tracer.degrade("describe_visual", f"seg[{idx}] 异常走规则：{exc}")
                    results[idx] = _visual_rule_description(
                        segments[idx], idx, total, _visual_context(segments[idx])
                    ).to_dict()
                done += 1
                if on_progress is not None:
                    on_progress(done, total)
        sp.attrs["degraded"] = sum(1 for r in results if r and r.get("degraded"))
        sp.attrs["vlm"] = vlm_on

    # 视觉模型与文本模型在 8GB 卡上无法共存，描述结束立即释放，避免后续环节被挤到 CPU
    if vlm_on:
        llm.release(vlm_model)

    for idx, item in enumerate(results):
        if item is None:
            results[idx] = _visual_rule_description(
                segments[idx], idx, total, _visual_context(segments[idx])
            ).to_dict()
    # 相邻段摘要完全相同时补时间戳，避免下游列表出现连续重复卡片
    for idx in range(1, total):
        cur, prev = results[idx], results[idx - 1]
        if cur and prev and cur.get("summary") and cur["summary"] == prev.get("summary"):
            cur["summary"] = f"{cur['summary'][:32]}（{_ts(segments[idx]['start'])}）"[:120]
    return [r for r in results if r is not None]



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
