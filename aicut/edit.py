"""叙事主线 → 片段召回 → 时间轴，含硬校验、修复与兜底。"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .config import Config
from .llm import LLMClient, LLMUnavailable
from .render import TRANSITION_FRAMES as _TRANSITION_FRAMES
from .tracing import Tracer
from .understand import TextIndex

OUTLINE_SYSTEM = """你是短视频叙事编排导演。把用户剪辑意图和素材目录翻译成一条 3~5 拍的叙事主线。

# 规则
1. 第一拍必须是 hook，时长不超过 3 秒。
2. 每拍只承担一个叙事功能，拍与拍之间用 carry_out / carry_in 显式承接。
3. 时长预算之和落在目标时长 ±10% 内，单拍不短于 1.5 秒。
4. 只描述这一拍需要什么，不要指定任何片段 id。
5. recall_query 必须使用素材里可能出现的具体表述，禁止抽象词；再给一条 fallback_query。
6. 每拍的 recall_query 必须互不相同，要分别指向素材的不同部分，禁止所有拍抄同一句。
7. narrative_arc 必须非空，用一句话说清整条主线的起承转合。
8. 用户明确要求出现的内容必须落到某一拍且 required=true。
9. 素材撑不起某拍时把该拍 status 设为 gap，不要编造。
只输出 JSON。"""

OUTLINE_USER = """## 用户剪辑指令
{instruction}

## 成片约束
目标时长 {target}s｜画幅 {ratio}｜必须出现 {must}｜禁止 {forbidden}

## 素材目录（段级）
格式：segment_id | 时长s | 叙事角色 | 摘要 | 关键词 | 独立性 | 结尾
{catalog}

## 输出结构
{{"narrative_arc":"","beats":[{{"beat_id":"hook","beat_name":"","narrative_function":"","duration_budget":[2,3],"content_requirement":"","recall_query":"","fallback_query":"","hard_filter":{{"min_duration":1.5,"max_duration":12,"min_emotion":0.0}},"carry_in":"","carry_out":"","transition_out":"cut","required":true,"status":"ok"}}]}}"""

TIMELINE_SYSTEM = """你是短视频剪辑执行导演。根据叙事主线和每拍候选片段块，输出可直接渲染的时间轴。

# 铁律
1. 只用候选清单中真实存在的 block_id，禁止虚构。
2. src_in / src_out 必须取自该 block 的「可剪」点，必须保持整句完整，禁止切在句子中间或词中间。
3. 同一 block 不得重复使用；同一条素材连续占用不得超过 6 秒。
4. 每拍至少 1 块；确无合适块时该拍标 gap 并写入 gap_notes，不得用不相关块凑时长。
5. 总时长落在目标时长 ±10% 内；宁可少用一块，也不牺牲相关性。
6. 上一拍 carry_out 抛出的信息必须被下一拍接住，接不住则标 partial 并写明断点。
7. 转场按关系选：同段同话题 cut(0帧)；同主题不同场景 match_cut(3~6帧)；话题跳转 dissolve(8~12帧)；章节或结尾 fade(12~20帧)。
8. 优先保留含关键信息与情绪落点的整句。
只输出 JSON。"""

TIMELINE_USER = """## 叙事主线
{outline}

## 成片约束
目标时长 {target}s（±10%）｜画幅 {ratio}｜必须出现 {must}｜禁止 {forbidden}

## 候选块清单
格式：block_id | 来源段 | 区间 | 时长 | 原文关键句 | 角色 | 情绪分 | 可剪点 | 独立
{candidates}

## 输出结构
{{"timeline":[{{"beat_id":"","block_id":"","segment_id":"","src_in":0,"src_out":0,"duration":0,"trim_reason":"","transition_in":{{"type":"cut","frames":0}},"audio":{{"voice_gain_db":0,"amb_fade_ms":150,"bgm_align":"beat"}},"carry_check":""}}],"total_duration":0,"beat_status":{{}},"gap_notes":[],"self_check":""}}
{repair}"""

REPAIR_BLOCK = """
## 上一版存在的问题（只修正这些，其余保持不变）
{errors}
上一版输出：
{previous}
"""

# 交给 Ollama 的 JSON Schema：由语法约束保证字段结构，减少整段重试
OUTLINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "narrative_arc": {"type": "string"},
        "beats": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "beat_id": {"type": "string"},
                    "beat_name": {"type": "string"},
                    "narrative_function": {"type": "string"},
                    "duration_budget": {"type": "array", "items": {"type": "number"}},
                    "content_requirement": {"type": "string"},
                    "recall_query": {"type": "string"},
                    "fallback_query": {"type": "string"},
                    "hard_filter": {
                        "type": "object",
                        "properties": {
                            "min_duration": {"type": "number"},
                            "max_duration": {"type": "number"},
                            "min_emotion": {"type": "number"},
                        },
                    },
                    "carry_in": {"type": "string"},
                    "carry_out": {"type": "string"},
                    "transition_out": {"type": "string"},
                    "required": {"type": "boolean"},
                    "status": {"type": "string"},
                },
                "required": ["beat_id", "duration_budget", "recall_query", "content_requirement"],
            },
        },
    },
    "required": ["narrative_arc", "beats"],
}

TIMELINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "timeline": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "beat_id": {"type": "string"},
                    "block_id": {"type": "string"},
                    "segment_id": {"type": "string"},
                    "src_in": {"type": "number"},
                    "src_out": {"type": "number"},
                    "duration": {"type": "number"},
                    "trim_reason": {"type": "string"},
                    "transition_in": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string"},
                            "frames": {"type": "integer"},
                        },
                        "required": ["type"],
                    },
                    "audio": {
                        "type": "object",
                        "properties": {
                            "voice_gain_db": {"type": "number"},
                            "amb_fade_ms": {"type": "integer"},
                            "bgm_align": {"type": "string"},
                        },
                    },
                    "carry_check": {"type": "string"},
                },
                "required": ["beat_id", "block_id", "src_in", "src_out", "duration"],
            },
        },
        "total_duration": {"type": "number"},
        "gap_notes": {"type": "array", "items": {"type": "string"}},
        "self_check": {"type": "string"},
    },
    "required": ["timeline", "total_duration"],
}


# ---------------------------------------------------------------- 主线
def build_outline(
    instruction: str,
    target_s: float,
    ratio: str,
    must_include: list[str],
    segments: list[dict[str, Any]],
    descriptions: list[dict[str, Any]],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
) -> dict[str, Any]:
    desc_map = {d["segment_id"]: d for d in descriptions}
    lines = []
    for seg in segments[:120]:
        d = desc_map.get(seg["segment_id"], {})
        roles = ",".join(d.get("narrative_roles") or []) or "-"
        summary = (d.get("summary") or seg["text"][:40]).replace("\n", " ")
        keywords = ",".join(d.get("keywords") or [])[:40] or "-"
        independent = "独立" if d.get("is_self_contained", True) else "依赖"
        tail = "未完" if d.get("open_ending") else "完结"
        lines.append(
            f"{seg['segment_id']} | {seg['duration']:.1f}s | {roles} | {summary} | {keywords} | {independent} | {tail}"
        )
    catalog = "\n".join(lines)
    user = OUTLINE_USER.format(
        instruction=instruction or "（用户未指定，按素材主题自行策划）",
        target=int(target_s),
        ratio=ratio,
        must="、".join(must_include) or "无",
        forbidden="无",
        catalog=catalog,
    )

    outline: dict[str, Any] = {}
    last_error = ""
    if llm.available():
        # 大纲用 7b；先把 3b 从显存释放，8GB 卡上两者共存会把 7b 的一层挤到 CPU
        if llm.resolve_model(cfg.llm.model_outline) != cfg.llm.model:
            llm.release(cfg.llm.model)
        for attempt in range(2):
            try:
                data = llm.chat_json(
                    OUTLINE_SYSTEM,
                    user if attempt == 0 else user + f"\n\n上一版不合格：{last_error}\n请修正后重新输出。",
                    stage="outline",
                    name=f"beats_attempt{attempt + 1}",
                    temperature=0.2,
                    num_predict=1200,
                    model=cfg.llm.model_outline,
                    schema=OUTLINE_SCHEMA,
                )
                # 保留模型原始输出，便于追溯"模型给的主线"和"程序修过的主线"差在哪
                (tracer.run_dir / f"outline_attempt{attempt + 1}_raw.json").write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                data = sanitize_outline(data, target_s)
                (tracer.run_dir / f"outline_attempt{attempt + 1}_fixed.json").write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                hard = validate_outline(data, target_s)
                if hard:
                    last_error = "；".join(hard)
                    tracer.log("主线结构不合格", errors=hard)
                    continue
                soft = outline_soft_issues(data)
                if not soft:
                    outline = data
                    break
                # 结构可用、只是主线描述有瑕疵：交给程序化修正，不再整段重试浪费一次 7b 调用
                tracer.log("主线存在可修正瑕疵", issues=soft)
                outline = data
                break
            except LLMUnavailable as exc:
                tracer.degrade("outline", f"主线生成失败：{exc}")
                break
    if not outline:
        outline = fallback_outline(segments, target_s)
        tracer.degrade("outline", "使用规则兜底主线")

    _diversify_queries(outline, segments, descriptions)
    _ensure_arc(outline)
    with tracer.span("outline_validate", "check", budget_s=5, beats=len(outline.get("beats", []))) as sp:
        sp.attrs["errors"] = validate_outline(outline, target_s)
    return outline


def _ensure_arc(outline: dict[str, Any]) -> None:
    """小模型常把叙事主线留空，这里用拍名兜底，保证结构可读。"""
    if str(outline.get("narrative_arc") or "").strip():
        return
    names = [str(b.get("beat_name") or b.get("beat_id") or "") for b in outline.get("beats", [])]
    outline["narrative_arc"] = " → ".join(n for n in names if n)[:80]


def _diversify_queries(
    outline: dict[str, Any],
    segments: list[dict[str, Any]],
    descriptions: list[dict[str, Any]] | None = None,
) -> None:
    """模型给每拍抄同一个检索词时，按语义角色重新挑段并回填检索词与内容要求。"""
    beats = outline.get("beats", [])
    queries = {str(b.get("recall_query") or "").strip() for b in beats}
    if len(beats) < 2 or len(queries) >= 2 or not segments:
        return
    desc_map = {d["segment_id"]: d for d in (descriptions or [])}

    def roles_of(seg: dict[str, Any]) -> list[str]:
        return desc_map.get(seg["segment_id"], {}).get("narrative_roles") or []

    def score(beat_id: str, seg: dict[str, Any]) -> float:
        d = desc_map.get(seg["segment_id"], {})
        roles = roles_of(seg)
        if beat_id == "hook":
            return float(d.get("hook_score") or 0) * 2 + (0.8 if "冲突" in roles else 0) + (
                0.3 if "hook" in roles else 0
            )
        if beat_id == "proof":
            return seg["duration"] / 10 + (0.5 if ("案例" in roles or "解释" in roles) else 0)
        if beat_id == "payoff":
            return float(d.get("emotion_intensity") or 0) + (0.4 if "观点" in roles else 0)
        if beat_id == "cta":
            return (1.0 if "引导" in roles else 0) - seg["start"] / 10000
        if beat_id == "context":
            return -seg["start"] / 1000
        return seg["duration"] / 10

    used: set[str] = set()
    for beat in beats:
        beat_id = str(beat.get("beat_id") or "")
        pool = [s for s in segments if s["segment_id"] not in used] or segments
        seg = max(pool, key=lambda s: score(beat_id, s))
        used.add(seg["segment_id"])
        text = (seg.get("text") or "")[:18]
        beat["recall_query"] = text
        beat["fallback_query"] = (seg.get("text") or "")[:10]
        summary = desc_map.get(seg["segment_id"], {}).get("summary") or text
        req = str(beat.get("content_requirement") or "").strip()
        if not req or req in (f"{beat_id} 段落", beat_id):
            beat["content_requirement"] = summary[:40]
        name = str(beat.get("beat_name") or "").strip()
        if not name or name == beat_id:
            beat["beat_name"] = summary[:16]


def sanitize_outline(data: dict[str, Any], target_s: float) -> dict[str, Any]:
    """小模型常见偏差在这里做程序化修正，避免整条主线被判定失败。"""
    beats = data.get("beats")
    if not isinstance(beats, list):
        beats = []
    beats = [b for b in beats if isinstance(b, dict)]

    # 拍数不足时补齐，过多时保留首尾 + 预算最大的中间拍
    if len(beats) > 5:
        middle = beats[1:-1]
        middle.sort(key=lambda b: _budget_mid(b), reverse=True)
        keep = {id(b) for b in middle[:3]}
        beats = [beats[0]] + [b for b in beats[1:-1] if id(b) in keep] + [beats[-1]]
    for idx, beat in enumerate(beats):
        beat.setdefault("beat_id", "hook" if idx == 0 else f"beat{idx + 1}")
        beat.setdefault("narrative_function", beat.get("beat_id"))
        budget = beat.get("duration_budget")
        if not isinstance(budget, list) or len(budget) != 2:
            budget = [2.0, 4.0]
        try:
            lo, hi = float(budget[0]), float(budget[1])
        except (TypeError, ValueError):
            lo, hi = 2.0, 4.0
        if hi < lo:
            lo, hi = hi, lo
        beat["duration_budget"] = [max(lo, 1.0), max(hi, 1.5)]
        if not str(beat.get("recall_query") or "").strip():
            beat["recall_query"] = str(beat.get("content_requirement") or beat.get("beat_name") or "")[:30]
        beat.setdefault("fallback_query", beat["recall_query"])
        # 模型偶尔把 content_requirement 留空，用检索词兜底，避免时间轴失去内容约束
        if not str(beat.get("content_requirement") or "").strip():
            beat["content_requirement"] = str(beat["recall_query"])[:40]

    # 先把拍数补齐到 3，再锁定首拍为 hook，避免空主线时补齐出来的首拍不是 hook
    while len(beats) < 3:
        idx = len(beats)
        default_id = ["context", "proof", "payoff"][idx - 1] if idx >= 1 else "context"
        beats.append(
            _make_beat(
                "hook" if idx == 0 else default_id,
                target_s,
                beats[-1].get("recall_query", "") if beats else "",
            )
        )
    if beats:
        beats[0]["beat_id"] = "hook"
        beats[0]["narrative_function"] = "hook"
        beats[0]["duration_budget"] = [min(float(beats[0]["duration_budget"][0]), 2.0), 3.0]

    _normalize_beat_ids(beats)
    data["beats"] = beats

    # 预算归一化可能被 1.5 秒下限卡住，迭代到收敛或次数用尽
    for _ in range(3):
        mids = [_budget_mid(b) for b in beats]
        total = sum(mids) or 1.0
        if abs(total - target_s) <= target_s * 0.15:
            break
        scale = target_s / total
        for beat, mid in zip(beats, mids):
            new_mid = max(mid * scale, 1.5)
            half = max(new_mid * 0.15, 0.3)
            beat["duration_budget"] = [round(max(new_mid - half, 1.2), 1), round(new_mid + half, 1)]
        data["_budget_rescaled"] = True
    # 缩放后 hook 可能又超 3 秒，最后再夹一次
    if beats:
        beats[0]["duration_budget"] = [min(float(beats[0]["duration_budget"][0]), 2.0), 3.0]
    return data


def _normalize_beat_ids(beats: list[dict[str, Any]]) -> None:
    """模型把片段 id（seg0014/b0003）写进 beat_id 时按位置回填叙事角色 id。"""
    canonical = ["context", "proof", "payoff", "cta"]
    leaked = re.compile(r"^(seg|b|beat)\d+$", re.IGNORECASE)
    used = {"hook"}
    for idx, beat in enumerate(beats):
        if idx == 0:
            continue
        beat_id = str(beat.get("beat_id") or "")
        if not leaked.match(beat_id) and beat_id not in used:
            used.add(beat_id)
            continue
        function = str(beat.get("narrative_function") or "")
        pick = function if function in canonical and function not in used else ""
        if not pick:
            pick = next((c for c in canonical if c not in used), canonical[-1])
        used.add(pick)
        beat["beat_id"] = pick


def _budget_mid(beat: dict[str, Any]) -> float:
    budget = beat.get("duration_budget") or [2.0, 4.0]
    try:
        return (float(budget[0]) + float(budget[1])) / 2
    except (TypeError, ValueError, IndexError):
        return 3.0


def _make_beat(beat_id: str, target_s: float, query: str) -> dict[str, Any]:
    ratio = {"hook": 0.07, "context": 0.18, "proof": 0.45, "payoff": 0.20, "cta": 0.10}.get(beat_id, 0.2)
    mid = max(target_s * ratio, 1.5)
    budget = [1.5, 3.0] if beat_id == "hook" else [round(mid * 0.85, 1), round(mid * 1.15, 1)]
    return {
        "beat_id": beat_id,
        "beat_name": beat_id,
        "narrative_function": beat_id,
        "duration_budget": budget,
        "content_requirement": f"{beat_id} 段落",
        "recall_query": query or "内容",
        "fallback_query": query or "内容",
        "hard_filter": {"min_duration": 1.5, "max_duration": 12},
        "carry_in": "",
        "carry_out": "",
        "transition_out": "cut",
        "required": beat_id != "cta",
        "status": "ok",
    }


def outline_soft_issues(data: dict[str, Any]) -> list[str]:
    """主线里可被程序修正的瑕疵：空主线描述、各拍检索词重复。"""
    issues: list[str] = []
    if not str(data.get("narrative_arc") or "").strip():
        issues.append("narrative_arc 为空")
    queries = [str(b.get("recall_query") or "").strip() for b in data.get("beats", [])]
    if len(queries) >= 2 and len(set(queries)) < len(queries):
        issues.append("各拍 recall_query 重复")
    return issues


def validate_outline(data: dict[str, Any], target_s: float) -> list[str]:
    errors: list[str] = []
    beats = data.get("beats")
    if not isinstance(beats, list) or not (3 <= len(beats) <= 5):
        errors.append("beats 必须是 3~5 个")
        return errors
    if beats[0].get("narrative_function") != "hook" and beats[0].get("beat_id") != "hook":
        errors.append("第一拍必须是 hook")
    hook_budget = beats[0].get("duration_budget") or [0, 99]
    try:
        if float(hook_budget[1]) > 3.0:
            errors.append("hook 时长上限不能超过 3 秒")
    except (TypeError, ValueError, IndexError):
        errors.append("hook 的 duration_budget 格式错误")
    total = 0.0
    for b in beats:
        budget = b.get("duration_budget") or []
        if not isinstance(budget, list) or len(budget) != 2:
            errors.append(f"{b.get('beat_id')} 的 duration_budget 必须是 [min,max]")
            continue
        total += (float(budget[0]) + float(budget[1])) / 2
        if not str(b.get("recall_query") or "").strip():
            errors.append(f"{b.get('beat_id')} 缺少 recall_query")
    if abs(total - target_s) > target_s * 0.15:
        errors.append(f"时长预算合计 {total:.1f}s 与目标 {target_s}s 偏差过大")
    return errors


def fallback_outline(segments: list[dict[str, Any]], target_s: float) -> dict[str, Any]:
    texts = [s.get("text", "") for s in segments if s.get("text")]
    longest = max(segments, key=lambda s: s.get("duration", 0))["text"] if segments else ""
    queries = {
        "hook": texts[0] if texts else "",
        "context": texts[min(1, len(texts) - 1)] if texts else "",
        "proof": longest,
        "payoff": texts[-2] if len(texts) > 1 else longest,
        "cta": texts[-1] if texts else "",
    }
    beats = [_make_beat(beat_id, target_s, (q or "")[:16]) for beat_id, q in queries.items()]
    return {"narrative_arc": "规则兜底主线", "beats": beats}


# ---------------------------------------------------------------- 召回
def build_block_catalog(
    segments: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    descriptions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    seg_map = {s["segment_id"]: s for s in segments}
    desc_map = {d["segment_id"]: d for d in descriptions}
    catalog = []
    for b in blocks:
        seg_id = _segment_of_block(seg_map, b["block_id"], b["start"])
        seg = seg_map.get(seg_id, {})
        d = desc_map.get(seg_id, {})
        catalog.append(
            {
                "block_id": b["block_id"],
                "segment_id": seg_id,
                "start": b["start"],
                "end": b["end"],
                "duration": b["duration"],
                "text": b["text"],
                "cut_points": b["cut_points"],
                "roles": d.get("narrative_roles") or [],
                "summary": d.get("summary") or b["text"][:40],
                "keywords": d.get("keywords") or [],
                "emotion": d.get("emotion") or "",
                "emotion_intensity": float(d.get("emotion_intensity") or 0.0),
                "hook_score": float(d.get("hook_score") or 0.0),
                "self_contained": bool(d.get("is_self_contained", True)),
                "open_ending": bool(d.get("open_ending", False)),
                "group_id": seg.get("group_id"),
                "step_index": seg.get("step_index"),
            }
        )
    return catalog


def _segment_of_block(seg_map: dict[str, Any], block_id: str, start: float) -> str:
    for seg_id, seg in seg_map.items():
        if block_id in seg.get("block_ids", []):
            return seg_id
    for seg_id, seg in seg_map.items():
        if seg["start"] - 0.01 <= start <= seg["end"] + 0.01:
            return seg_id
    return ""


def recall_candidates(
    outline: dict[str, Any],
    catalog: list[dict[str, Any]],
    cfg: Config,
    tracer: Tracer,
) -> dict[str, list[dict[str, Any]]]:
    with tracer.span("recall", "build_index", budget_s=cfg.budget.recall_s, blocks=len(catalog)) as sp:
        index = TextIndex(
            (c["block_id"], f"{c['text']} {c['summary']} {' '.join(c['keywords'])} {' '.join(c['roles'])}")
            for c in catalog
        )
        sp.attrs["docs"] = len(catalog)
    by_id = {c["block_id"]: c for c in catalog}
    result: dict[str, list[dict[str, Any]]] = {}
    assigned: set[str] = set()
    with tracer.span("recall", "query_beats", budget_s=cfg.budget.recall_s, beats=len(outline.get("beats", []))) as sp:
        for beat in outline.get("beats", []):
            queries = [beat.get("recall_query") or "", beat.get("fallback_query") or ""]
            merged: dict[str, float] = {}
            for q in [q for q in queries if q.strip()]:
                for bid, score in index.search(q, top_k=cfg.edit.candidates_per_beat * 2):
                    merged[bid] = max(merged.get(bid, 0.0), score)
            filt = beat.get("hard_filter") or {}
            min_dur = float(filt.get("min_duration") or 1.0)
            max_dur = float(filt.get("max_duration") or 12.0)
            picked: list[dict[str, Any]] = []
            per_seg: dict[str, int] = {}
            # 混合排序：词法相关性 + 素材质量先验，避免检索无命中时池子为空
            max_lex = max(merged.values()) if merged else 0.0
            scored: list[tuple[str, float]] = []
            for c in catalog:
                lex = merged.get(c["block_id"], 0.0)
                quality = (
                    0.5 * c["hook_score"]
                    + 0.3 * c["emotion_intensity"]
                    + 0.2 * min(c["duration"] / 6.0, 1.0)
                )
                final = (0.7 * lex / max_lex + 0.3 * quality) if max_lex > 0 else 0.3 * quality
                scored.append((c["block_id"], final))
            scored.sort(key=lambda x: x[1], reverse=True)
            for bid, score in scored:
                c = by_id[bid]
                if not (min_dur <= c["duration"] <= max_dur):
                    continue
                # 已分配给前面拍的块只在池子太小时才复用，保证素材覆盖面
                if bid in assigned and len(picked) >= 2:
                    continue
                seg_id = c["segment_id"]
                if per_seg.get(seg_id, 0) >= 2:
                    continue
                per_seg[seg_id] = per_seg.get(seg_id, 0) + 1
                item = dict(c)
                item["recall_score"] = round(score, 4)
                picked.append(item)
                if len(picked) >= cfg.edit.candidates_per_beat:
                    break
            assigned.update(p["block_id"] for p in picked)
            if not picked:
                # 检索无命中时按情绪/钩子潜力兜底，保证每拍仍有可用素材
                backup = sorted(
                    (c for c in catalog if min_dur <= c["duration"] <= max_dur),
                    key=lambda c: (c["hook_score"], c["emotion_intensity"], c["duration"]),
                    reverse=True,
                )[:2]
                picked = [dict(c, recall_score=0.0) for c in backup]
            result[beat.get("beat_id", "beat")] = picked
            sp.attrs[f"{beat.get('beat_id')}_candidates"] = len(picked)
    return result


# ---------------------------------------------------------------- 时间轴
def build_timeline(
    outline: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
    target_s: float,
    ratio: str,
    must_include: list[str],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
    catalog: list[dict[str, Any]],
) -> dict[str, Any]:
    user = _timeline_user(outline, candidates, target_s, ratio, must_include)
    timeline: dict[str, Any] = {}
    deadline = time.perf_counter() + cfg.budget.timeline_s

    if llm.available():
        previous = ""
        errors: list[str] = []
        for attempt in range(2):
            try:
                repair = (
                    REPAIR_BLOCK.format(errors="\n".join(errors), previous=previous)
                    if attempt > 0 and errors
                    else ""
                )
                data = llm.chat_json(
                    TIMELINE_SYSTEM,
                    user + repair,
                    stage="timeline",
                    name=f"timeline_attempt{attempt + 1}",
                    temperature=0.1,
                    num_predict=1600,
                    schema=TIMELINE_SCHEMA,
                )
                data = _snap_cut_points(data, catalog)
                raw = json.dumps(data, ensure_ascii=False)
                data = autofix_timeline(data, catalog, candidates, outline, target_s, cfg)
                # 保存原始与修复后结果，便于追溯模型与规则的差异
                (tracer.run_dir / f"timeline_attempt{attempt + 1}_raw.json").write_text(raw, encoding="utf-8")
                (tracer.run_dir / f"timeline_attempt{attempt + 1}_fixed.json").write_text(
                    json.dumps(data, ensure_ascii=False), encoding="utf-8"
                )
                errors = validate_timeline(data, catalog, outline, target_s, cfg, must_include)
                if not errors:
                    timeline = data
                    break
                tracer.log("时间轴校验未通过", errors=errors[:6])
                previous = json.dumps(data, ensure_ascii=False)[:2500]
            except LLMUnavailable as exc:
                tracer.degrade("timeline", f"时间轴生成失败：{exc}")
                break
            if time.perf_counter() > deadline:
                tracer.degrade("timeline", "时间轴环节超出预算")
                break

    if not timeline:
        tracer.degrade("timeline", "使用贪心兜底时间轴")
        timeline = greedy_timeline(outline, candidates, target_s, cfg, catalog)
        by_id = {c["block_id"]: c for c in catalog}
        effective = float(timeline.get("total_duration") or 0) - _estimate_overlap(
            timeline.get("timeline") or [], by_id, cfg.render.fps
        )
        if effective < target_s * 0.9:
            tracer.degrade(
                "timeline", f"兜底成片 {effective:.1f}s 明显低于目标 {target_s:.0f}s（可用素材不足）"
            )

    with tracer.span("timeline_validate", "final_check", budget_s=5) as sp:
        sp.attrs["errors"] = validate_timeline(timeline, catalog, outline, target_s, cfg, must_include)
        sp.attrs["items"] = len(timeline.get("timeline", []))
    return timeline


def _timeline_user(
    outline: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
    target_s: float,
    ratio: str,
    must_include: list[str],
) -> str:
    parts: list[str] = []
    for beat in outline.get("beats", []):
        bid = beat.get("beat_id", "beat")
        budget = beat.get("duration_budget") or [1.5, 8]
        parts.append(f"\n### 拍 {bid}（预算 {budget[0]}~{budget[1]}s，功能 {beat.get('narrative_function', '')}）")
        items = candidates.get(bid, [])
        if not items:
            parts.append("（无候选，该拍标 gap）")
            continue
        for c in items:
            cut = ",".join(f"{x:.2f}" for x in c["cut_points"][:6])
            roles = ",".join(c["roles"]) or "-"
            parts.append(
                f"{c['block_id']} | {c['segment_id']} | {c['start']:.2f}-{c['end']:.2f} | {c['duration']:.1f}s | "
                f"{c['text'][:40]} | {roles} | {c['emotion_intensity']:.2f} | 可剪:{cut} | "
                f"{'独立' if c['self_contained'] else '依赖'}"
            )
    return TIMELINE_USER.format(
        outline=json.dumps(outline, ensure_ascii=False),
        target=int(target_s),
        ratio=ratio,
        must="、".join(must_include) or "无",
        forbidden="无",
        candidates="\n".join(parts),
        repair="",
    )


def _snap_cut_points(data: dict[str, Any], catalog: list[dict[str, Any]]) -> dict[str, Any]:
    """把模型给的切点吸附到最近的合法切点，避免切在词中间。"""
    by_id = {c["block_id"]: c for c in catalog}
    raw_items = data.get("timeline") or []
    if not isinstance(raw_items, list):
        raw_items = []
    data["timeline"] = [i for i in raw_items if isinstance(i, dict)]
    for item in data["timeline"]:
        c = by_id.get(item.get("block_id"))
        if not c:
            continue
        pts = c["cut_points"]
        item["src_in"] = min(pts, key=lambda x: abs(x - float(item.get("src_in", pts[0]))))
        item["src_out"] = min(pts, key=lambda x: abs(x - float(item.get("src_out", pts[-1]))))
        if item["src_out"] <= item["src_in"]:
            item["src_out"] = pts[-1]
        item["segment_id"] = item.get("segment_id") or c["segment_id"]
        item["duration"] = round(float(item["src_out"]) - float(item["src_in"]), 3)
    return data


def validate_timeline(
    data: dict[str, Any],
    catalog: list[dict[str, Any]],
    outline: dict[str, Any],
    target_s: float,
    cfg: Config,
    must_include: list[str],
) -> list[str]:
    errors: list[str] = []
    items = [i for i in (data.get("timeline") or []) if isinstance(i, dict)]
    if not items:
        return ["timeline 为空"]
    by_id = {c["block_id"]: c for c in catalog}
    seen: set[str] = set()
    total = 0.0
    hook_total = 0.0
    streak_seg = None
    streak_dur = 0.0
    for item in items:
        bid = item.get("block_id")
        c = by_id.get(bid)
        if not c:
            errors.append(f"block {bid} 不在候选清单中")
            continue
        if bid in seen:
            errors.append(f"block {bid} 重复使用")
        seen.add(bid)
        try:
            s_in = float(item.get("src_in"))
            s_out = float(item.get("src_out"))
        except (TypeError, ValueError):
            errors.append(f"{bid} 的 src_in/src_out 非法")
            continue
        if not _near_any(s_in, c["cut_points"]) or not _near_any(s_out, c["cut_points"]):
            errors.append(f"{bid} 的切点不在允许切点内")
        if s_out - s_in < 0.8:
            errors.append(f"{bid} 片段过短")
        dur = s_out - s_in
        total += dur
        if item.get("beat_id") == "hook":
            hook_total += dur
        seg = c["segment_id"]
        if seg == streak_seg:
            streak_dur += dur
            if streak_dur > cfg.edit.same_source_streak_s:
                errors.append(f"同素材 {seg} 连续占用 {streak_dur:.1f}s 超上限")
        else:
            streak_seg, streak_dur = seg, dur
    effective = total - _estimate_overlap(items, by_id, cfg.render.fps)
    if abs(effective - target_s) > target_s * (cfg.edit.duration_tolerance + 0.03):
        errors.append(f"成片总时长 {effective:.1f}s 偏离目标 {target_s}s 过多")
    if hook_total > cfg.edit.hook_max_s + 0.2:
        errors.append(f"hook 时长 {hook_total:.1f}s 超过 {cfg.edit.hook_max_s}s")
    text_all = "".join(by_id[i.get("block_id", "")]["text"] for i in items if i.get("block_id") in by_id)
    for kw in must_include:
        if kw and kw not in text_all:
            errors.append(f"缺少用户指定内容：{kw}")
    for idx, item in enumerate(items):
        ttype = (item.get("transition_in") or {}).get("type", "cut")
        c = by_id.get(item.get("block_id"))
        prev = by_id.get(items[idx - 1].get("block_id")) if idx > 0 else None
        if ttype == "dissolve" and c and prev and c["segment_id"] == prev["segment_id"]:
            errors.append(f"{item.get('block_id')} 与上一块同源却使用 dissolve")
    return errors


def _near_any(value: float, points: list[float], tol: float = 0.08) -> bool:
    return any(abs(value - p) <= tol for p in points)


def _estimate_overlap(
    items: list[dict[str, Any]], by_id: dict[str, dict[str, Any]], fps: int
) -> float:
    """估算 xfade 造成的时长损耗，用于校验与时长补偿。"""
    overlap = 0.0
    for idx in range(1, len(items)):
        item = items[idx]
        transition = item.get("transition_in") or {}
        ttype = transition.get("type", "cut")
        frames = int(transition.get("frames") or _TRANSITION_FRAMES.get(ttype, 1))
        dur = max(frames, 2) / max(fps, 1)
        overlap += min(dur, items[idx - 1]["duration"] * 0.4, item["duration"] * 0.4)
    return overlap


def _tail_segment_streak(
    items: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> tuple[str | None, float]:
    if not items:
        return None, 0.0
    seg = by_id[items[-1]["block_id"]]["segment_id"]
    total = 0.0
    for item in reversed(items):
        if by_id[item["block_id"]]["segment_id"] != seg:
            break
        total += item["duration"]
    return seg, total


def _fits_streak(
    items: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
    cand: dict[str, Any],
    limit: float,
) -> bool:
    seg, streak = _tail_segment_streak(items, by_id)
    return not (cand["segment_id"] == seg and streak + cand["duration"] > limit)


def autofix_timeline(
    data: dict[str, Any],
    catalog: list[dict[str, Any]],
    candidates: dict[str, list[dict[str, Any]]],
    outline: dict[str, Any],
    target_s: float,
    cfg: Config,
) -> dict[str, Any]:
    """对模型输出做确定性修复：去重、hook 限长、同源限长、按时长补块。"""
    by_id = {c["block_id"]: c for c in catalog}
    seg_blocks: dict[str, list[dict[str, Any]]] = {}
    for c in catalog:
        seg_blocks.setdefault(c["segment_id"], []).append(c)
    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for item in data.get("timeline") or []:
        bid = item.get("block_id")
        if bid not in by_id:
            # 小模型常写错 block_id 或只给 segment_id，这里按段落就近还原
            cands = seg_blocks.get(item.get("segment_id") or "")
            if not cands:
                continue
            want = float(item.get("duration") or 0)
            pick = min(cands, key=lambda x: abs(x["duration"] - want))
            item["block_id"] = pick["block_id"]
            item["src_in"] = pick["start"]
            item["src_out"] = pick["end"]
            bid = pick["block_id"]
        if bid in seen:
            continue
        try:
            src_in, src_out = float(item["src_in"]), float(item["src_out"])
        except (KeyError, TypeError, ValueError):
            continue
        item["src_in"], item["src_out"] = src_in, src_out
        item["duration"] = round(src_out - src_in, 3)
        if item["duration"] < 0.8:
            continue
        seen.add(bid)
        cleaned.append(item)

    hook_acc = 0.0
    trimmed: list[dict[str, Any]] = []
    canonical = [b.get("beat_id") for b in outline.get("beats", [])]
    targets = [_budget_mid(b) for b in outline.get("beats", [])] or [1.0]
    missing_flags = [item.get("beat_id") not in canonical for item in cleaned]
    # 模型漏写拍名时，按累计时长推进指针还原叙事顺序，避免全部堆到最后一拍
    ptr = 0
    acc = 0.0
    for idx, item in enumerate(cleaned):
        if ptr < len(targets) - 1 and acc >= targets[ptr]:
            ptr += 1
            acc = 0.0
        if missing_flags[idx]:
            item["beat_id"] = canonical[ptr] if canonical else ""
        acc += item["duration"]
    for item in cleaned:
        c = by_id[item["block_id"]]
        if item.get("beat_id") == "hook":
            allow = cfg.edit.hook_max_s - hook_acc
            if allow < 0.8:
                continue
            if item["duration"] > allow:
                pts = [p for p in c["cut_points"] if item["src_in"] + 0.01 < p <= item["src_in"] + allow + 0.08]
                if not pts:
                    continue
                item["src_out"] = max(pts)
                item["duration"] = round(item["src_out"] - item["src_in"], 3)
            hook_acc += item["duration"]
        trimmed.append(item)

    ordered: list[dict[str, Any]] = []
    streak_seg: str | None = None
    streak_dur = 0.0
    for item in trimmed:
        seg = by_id[item["block_id"]]["segment_id"]
        if seg == streak_seg and streak_dur + item["duration"] > cfg.edit.same_source_streak_s:
            continue
        if seg == streak_seg:
            streak_dur += item["duration"]
        else:
            streak_seg, streak_dur = seg, item["duration"]
        ordered.append(item)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in ordered:
        grouped.setdefault(item.get("beat_id", ""), []).append(item)
    used = {i["block_id"] for i in ordered}
    final: list[dict[str, Any]] = []
    total = 0.0
    limit_hi = target_s * (1 + cfg.edit.duration_tolerance)
    limit_lo = target_s * (1 - cfg.edit.duration_tolerance)
    for beat in outline.get("beats", []):
        bid = beat.get("beat_id")
        items = grouped.pop(bid, [])
        final.extend(items)
        total += sum(i["duration"] for i in items)
        beat_cap = max(float((beat.get("duration_budget") or [0, 6])[1]), 3.0)
        beat_total = sum(i["duration"] for i in items)
        while total < limit_lo and beat_total < beat_cap:
            cand = next(
                (
                    c
                    for c in candidates.get(bid, [])
                    if c["block_id"] not in used
                    and total + c["duration"] <= limit_hi
                    and beat_total + c["duration"] <= beat_cap
                    and _fits_streak(final, by_id, c, cfg.edit.same_source_streak_s)
                ),
                None,
            )
            if cand is None:
                break
            final.append(_greedy_item(bid, cand, "cut"))
            used.add(cand["block_id"])
            total += cand["duration"]
            beat_total += cand["duration"]

    if not final:
        return data
    # 按时长再做一次全局补齐，避免素材池偏窄导致成片过短
    if total < limit_lo:
        last_beat = outline.get("beats", [{}])[-1].get("beat_id", "proof") if outline.get("beats") else "proof"
        pool = _fill_pool(candidates, catalog)
        for cand in pool:
            if total >= target_s * 0.99:
                break
            if cand["block_id"] in used:
                continue
            if not _fits_streak(final, by_id, cand, cfg.edit.same_source_streak_s):
                continue
            item = _fill_item(last_beat, cand, target_s - total)
            if item is None or total + item["duration"] > limit_hi:
                continue
            final.append(item)
            used.add(cand["block_id"])
            total += item["duration"]
    # 按关系确定转场（不采用小模型照抄的默认值）：同源 cut，邻近不同段 match_cut，
    # 跨度大的段落 dissolve，收尾 fade
    for idx, item in enumerate(final):
        item.setdefault("audio", {"voice_gain_db": 0, "amb_fade_ms": 150, "bgm_align": "beat"})
        if idx == 0:
            item["transition_in"] = {"type": "cut", "frames": 0}
            continue
        cur = by_id[item["block_id"]]
        prev = by_id[final[idx - 1]["block_id"]]
        if idx == len(final) - 1:
            item["transition_in"] = {"type": "fade", "frames": 15}
        elif cur["segment_id"] == prev["segment_id"]:
            item["transition_in"] = {"type": "cut", "frames": 0}
        elif abs(cur["start"] - prev["end"]) <= 3.0:
            item["transition_in"] = {"type": "match_cut", "frames": 5}
        else:
            item["transition_in"] = {"type": "dissolve", "frames": 9}

    status: dict[str, str] = {}
    gaps: list[str] = []
    for beat in outline.get("beats", []):
        bid = beat.get("beat_id")
        status[bid] = "ok" if any(i.get("beat_id") == bid for i in final) else "gap"
        if status[bid] == "gap":
            gaps.append(f"{bid} 无可用候选")
    data["timeline"] = final
    data["total_duration"] = round(sum(i["duration"] for i in final), 2)
    overlap = _estimate_overlap(final, by_id, cfg.render.fps)
    effective = data["total_duration"] - overlap
    data["render_estimate"] = {
        "overlap_s": round(overlap, 2),
        "expected_duration": round(effective, 2),
    }
    if abs(effective - target_s) > target_s * cfg.edit.duration_tolerance:
        data["duration_note"] = (
            f"可用素材受限，成片约 {effective:.1f}s（目标 {target_s:.0f}s）"
        )
    data["beat_status"] = status
    data["gap_notes"] = gaps
    data["self_check"] = (data.get("self_check") or "") + "｜已执行确定性修复"
    return data


def _fill_pool(
    candidates: dict[str, list[dict[str, Any]]],
    catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """补时长候选池：先用各拍候选（按相关性），再用全量 catalog 兜底。"""
    pool: list[dict[str, Any]] = []
    seen: set[str] = set()
    for items in candidates.values():
        for c in sorted(items, key=lambda x: x.get("recall_score", 0.0), reverse=True):
            if c["block_id"] not in seen:
                seen.add(c["block_id"])
                pool.append(c)
    extra = [c for c in catalog if c["block_id"] not in seen]
    extra.sort(
        key=lambda c: (c.get("hook_score", 0.0), c.get("emotion_intensity", 0.0), c["duration"]),
        reverse=True,
    )
    pool.extend(extra)
    return pool


def _fill_item(
    beat_id: str,
    cand: dict[str, Any],
    need_s: float,
) -> dict[str, Any] | None:
    """整块放得下就用整块；否则按合法切点裁到接近剩余缺口。"""
    if need_s >= cand["duration"] - 0.05:
        return _greedy_item(beat_id, cand, "cut")
    points = [
        p
        for p in cand["cut_points"]
        if cand["start"] + 0.8 <= p <= cand["start"] + need_s + 0.08
    ]
    if not points:
        return None
    item = _greedy_item(beat_id, cand, "cut")
    item["src_out"] = max(points)
    item["duration"] = round(item["src_out"] - cand["start"], 3)
    item["trim_reason"] = "兜底裁剪"
    return item


def greedy_timeline(
    outline: dict[str, Any],
    candidates: dict[str, list[dict[str, Any]]],
    target_s: float,
    cfg: Config,
    catalog: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """规则兜底：按拍顺序取候选块，每拍填到时长预算上限，不足时用全量素材补到目标时长。"""
    used: set[str] = set()
    timeline: list[dict[str, Any]] = []
    gap_notes: list[str] = []
    status: dict[str, str] = {}
    total = 0.0
    tail_seg: str | None = None
    tail_dur = 0.0

    def _accept(seg: str, dur: float) -> bool:
        nonlocal tail_seg, tail_dur
        if seg == tail_seg and tail_dur + dur > cfg.edit.same_source_streak_s:
            return False
        if seg == tail_seg:
            tail_dur += dur
        else:
            tail_seg, tail_dur = seg, dur
        return True

    limit_hi = target_s * (1 + cfg.edit.duration_tolerance)
    last_beat = "proof"
    for beat in outline.get("beats", []):
        bid = beat.get("beat_id", "beat")
        last_beat = bid
        budget_hi = float((beat.get("duration_budget") or [1.5, 6])[1])
        cap = max(budget_hi, 3.0)
        acc = 0.0
        added = False
        pool = sorted(
            candidates.get(bid, []), key=lambda x: x.get("recall_score", 0.0), reverse=True
        )
        for cand in pool:
            if total >= limit_hi or acc >= cap:
                break
            if cand["block_id"] in used:
                continue
            item = _greedy_item(bid, cand, "cut")
            # hook 必须压到 3 秒内，且只能落在合法切点上
            if bid == "hook" and item["duration"] > cfg.edit.hook_max_s - acc:
                allowed = cfg.edit.hook_max_s - acc
                pts = [
                    p
                    for p in cand["cut_points"]
                    if cand["start"] + 0.01 < p <= cand["start"] + allowed + 0.05
                ]
                if not pts:
                    continue
                item["src_out"] = max(pts)
                item["duration"] = round(item["src_out"] - item["src_in"], 3)
            if not _accept(cand["segment_id"], item["duration"]):
                continue
            timeline.append(item)
            used.add(cand["block_id"])
            acc += item["duration"]
            total += item["duration"]
            added = True
        status[bid] = "ok" if added else "gap"
        if not added:
            gap_notes.append(f"{bid} 无可用候选")

    # 素材仍有剩余时补到目标时长附近，避免成片过短
    # 优先补给没素材的拍，再给最后一拍；候选不足时用全量 catalog 兜底
    if total < target_s * 0.98:
        gap_beats = [
            beat.get("beat_id", "beat")
            for beat in outline.get("beats", [])
            if status.get(beat.get("beat_id", "beat")) == "gap"
        ]
        pool = _fill_pool(candidates, catalog or [])
        for cand in pool:
            if total >= target_s * 0.99:
                break
            if cand["block_id"] in used:
                continue
            bid = gap_beats[0] if gap_beats else last_beat
            item = _fill_item(bid, cand, target_s - total)
            if item is None or total + item["duration"] > limit_hi:
                continue
            if bid == "hook" and item["duration"] > cfg.edit.hook_max_s:
                points = [
                    p
                    for p in cand["cut_points"]
                    if cand["start"] + 0.8 <= p <= cand["start"] + cfg.edit.hook_max_s + 0.05
                ]
                if not points:
                    continue
                item["src_out"] = max(points)
                item["duration"] = round(item["src_out"] - cand["start"], 3)
            if not _accept(cand["segment_id"], item["duration"]):
                continue
            timeline.append(item)
            used.add(cand["block_id"])
            total += item["duration"]
            if gap_beats:
                gap_beats.pop(0)
    # 依据最终时间轴重算拍状态，避免补块后仍标 gap
    for beat in outline.get("beats", []):
        bid = beat.get("beat_id", "beat")
        status[bid] = "ok" if any(i.get("beat_id") == bid for i in timeline) else "gap"
    gap_notes = [f"{bid} 无可用候选" for bid, st in status.items() if st == "gap"]
    return {
        "timeline": timeline,
        "total_duration": round(sum(i["duration"] for i in timeline), 2),
        "beat_status": status,
        "gap_notes": gap_notes,
        "self_check": "规则兜底生成",
    }


def _greedy_item(beat_id: str, c: dict[str, Any], transition: str) -> dict[str, Any]:
    return {
        "beat_id": beat_id,
        "block_id": c["block_id"],
        "segment_id": c["segment_id"],
        "src_in": c["start"],
        "src_out": c["end"],
        "duration": c["duration"],
        "trim_reason": "兜底整块使用",
        "transition_in": {"type": transition, "frames": 0},
        "audio": {"voice_gain_db": 0, "amb_fade_ms": 150, "bgm_align": "beat"},
        "carry_check": "规则兜底",
    }
