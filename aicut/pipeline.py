"""端到端流水线编排：一个远程链接进，一条成片和一份完整延时报告出。"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from . import edit, media, render, segment, speech, understand
from .config import Config
from .llm import LLMClient
from .tracing import Tracer, new_run_id


def _json_default(obj: Any) -> Any:
    """把 numpy 标量/数组转成可序列化类型，避免埋点数据写盘失败。"""
    import numpy as np

    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"不可序列化类型：{type(obj)}")


def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _manifest_artifacts(run_dir: Path) -> list[dict[str, Any]]:
    return sorted(
        [
            {
                "name": p.name,
                "path": str(p),
                "bytes": p.stat().st_size,
                "sha256": _sha256(p) if p.suffix in {".mp4", ".json"} else None,
            }
            for p in run_dir.iterdir()
            if p.is_file()
        ],
        key=lambda x: x["name"],
    )


# 成片模板：固定几种常见形态，选定后即给出默认剪辑方向，用户不必再写自由描述
TEMPLATES: dict[str, tuple[str, str]] = {
    "talk": ("口播讲解", "按讲解逻辑梳理观点，保留论据与结论，段落衔接自然"),
    "review": ("产品测评", "先给结论再给证据，每个卖点配一个对应画面，避免空镜堆叠"),
    "vlog": ("Vlog 纪实", "按时间顺序串联事件，保留现场氛围与人物反应，允许自然瑕疵"),
    "music": ("音乐卡点", "跟随音乐节拍切换，优先动作与情绪高点，不要解说"),
    "wedding": ("婚礼纪事", "按流程推进（备婚 / 迎亲 / 仪式 / 喜宴），保留仪式关键镜头"),
    "highlight": ("纯剪高光", "只保留信息密度最高或情绪最强的片段，去掉铺垫与重复"),
}
TEMPLATE_LABELS = {k: v[0] for k, v in TEMPLATES.items()}
SEGMENT_MODE_LABELS = {"auto": "自动", "speech": "语音", "visual": "画面"}

# 语音密度下限：低于阈值时素材相当于无音频（音乐、掌声为主的录像），改走视觉分支
SPEECH_MIN_RATIO = 0.01
SPEECH_MIN_CPM = 3.0


def _attach_visual_context(segments: list[dict[str, Any]], units: list[dict[str, Any]]) -> None:
    """把镜头单元的统计信息挂到分段上，供视觉描述使用。"""
    by_id = {u["block_id"]: u for u in units}
    for seg in segments:
        picked = [by_id[b] for b in seg.get("block_ids", []) if b in by_id]
        if not picked:
            continue
        n = len(picked)
        frames = [
            (float(u["frame_t"]), str(u["frame"]))
            for u in picked
            if u.get("frame_t") is not None and u.get("frame")
        ]
        seg["visual"] = {
            "units": n,
            "brightness": round(sum(float(u.get("brightness", 0.0)) for u in picked) / n, 4),
            "motion": round(sum(float(u.get("motion", 0.0)) for u in picked) / n, 4),
            "detail": round(sum(float(u.get("detail", 0.0)) for u in picked) / n, 4),
            "frames": [t for t, _ in frames],
            # 视觉大模型按帧调用，需要带上落盘路径，时间戳与路径一一对应
            "frame_files": [p for _, p in frames],
        }



def _speech_density(asr: dict[str, Any], duration: float) -> tuple[float, float, bool]:
    """返回（有效语音占比、每分钟字数、是否有词级时间）。

    音乐、掌声为主的素材也会被 ASR 吐出零星句子，单看「有没有词」不足以判断，
    要按语音实际占比决定是否值得走语音分段。
    """
    if duration <= 0:
        return 0.0, 0.0, False
    blocks = asr.get("blocks") or []
    voiced = sum(
        max(float(w.get("end", 0)) - float(w.get("start", 0)), 0.0)
        for b in blocks
        for w in b.get("words") or []
    )
    chars = sum(len(str(b.get("text", ""))) for b in blocks)
    has_words = any(b.get("words") for b in blocks)
    return voiced / duration, chars / (duration / 60.0), has_words


def _versions() -> dict[str, Any]:
    v: dict[str, Any] = {"python": sys.version.split()[0], "platform": platform.platform()}
    for name in ("faster_whisper", "ctranslate2", "numpy", "httpx"):
        try:
            mod = __import__(name)
            v[name] = getattr(mod, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            v[name] = None
    return v


def _edit_stages(
    *,
    instruction: str,
    target_s: float,
    ratio: str,
    must_include: list[str],
    seg_dicts: list[dict[str, Any]],
    descriptions: list[dict[str, Any]],
    blocks: list[dict[str, Any]],
    cfg: Config,
    llm: LLMClient,
    tracer: Tracer,
    source_path: Path,
    run_dir: Path,
    work_dir: Path,
    has_audio: bool,
    notify: Callable[[str, dict[str, Any] | None], None],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """出片四阶段：主线 → 召回 → 时间轴 → 合成。

    整片流程与「复用已分析素材」流程都从这里走，保证两条入口的剪辑逻辑一致。
    """
    # 7. 主线
    notify("outline")
    outline = edit.build_outline(
        instruction, target_s, ratio, must_include, seg_dicts, descriptions, cfg, llm, tracer
    )
    _write_json(run_dir / "outline.json", outline)

    # 8. 召回
    notify("recall")
    catalog = edit.build_block_catalog(seg_dicts, blocks, descriptions)
    _write_json(run_dir / "blocks.json", catalog)
    candidates = edit.recall_candidates(outline, catalog, cfg, tracer)
    _write_json(
        run_dir / "candidates.json",
        {k: [c["block_id"] for c in v] for k, v in candidates.items()},
    )

    # 9. 时间轴
    notify("timeline")
    timeline = edit.build_timeline(
        outline, candidates, target_s, ratio, must_include, cfg, llm, tracer, catalog
    )
    _write_json(run_dir / "timeline.json", timeline)
    tracer.metric("timeline_items", len(timeline.get("timeline", [])))

    # 10. 合成
    notify("render")
    render_meta = render.render(source_path, timeline, cfg, tracer, work_dir, has_audio)
    output = Path(render_meta["output_path"])
    final_path = run_dir / "output.mp4"
    shutil.copy2(output, final_path)
    render_meta["output_path"] = str(final_path)
    render_meta["output_sha256"] = _sha256(final_path)
    render_meta["actual_duration"] = render.probe_duration(final_path, cfg)
    _write_json(run_dir / "render.json", render_meta)
    tracer.artifact("output_video", final_path, bytes=render_meta["size"])
    tracer.metric("output_duration", render_meta["actual_duration"])
    return timeline, render_meta



def run_pipeline(
    url: str,
    instruction: str,
    cfg: Config,
    target_s: float | None = None,
    ratio: str = "9:16",
    must_include: list[str] | None = None,
    run_id: str | None = None,
    do_edit: bool = True,
    template: str = "auto",
    segment_mode: str = "auto",
    progress: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    cfg.ensure_dirs()
    run_id = run_id or new_run_id()
    run_dir = cfg.runs_dir / run_id
    work_dir = run_dir / "media"
    run_dir.mkdir(parents=True, exist_ok=True)
    target_s = float(target_s or cfg.edit.target_duration_s)
    must_include = must_include or []
    # 模板给出默认剪辑方向，用户补充说明接在后面；两者都为空时保持原样
    hint = TEMPLATES.get(template, ("", ""))[1]
    if hint:
        instruction = f"{hint}。{instruction}".strip("。 ") if instruction.strip() else hint
    # 输出画幅跟随请求比例，避免横屏素材被强塞进竖屏画布
    ratio_sizes = {
        "9:16": (1080, 1920),
        "16:9": (1920, 1080),
        "1:1": (1080, 1080),
        "4:5": (1080, 1350),
        "4:3": (1440, 1080),
        "3:4": (1080, 1440),
    }
    if ratio in ratio_sizes:
        cfg = replace(cfg, render=replace(cfg.render, width=ratio_sizes[ratio][0], height=ratio_sizes[ratio][1]))

    tracer = Tracer(run_id, run_dir)
    llm = LLMClient(cfg.llm, tracer)
    tracer.metric("target_duration_s", target_s)
    _write_json(
        run_dir / "input.json",
        {
            "run_id": run_id,
            "url": url,
            "instruction": instruction,
            "template": template,
            "segment_mode": segment_mode,
            "target_duration_s": target_s,
            "ratio": ratio,
            "must_include": must_include,
            "config": cfg.snapshot(),
        },
    )

    def notify(stage: str, payload: dict[str, Any] | None = None) -> None:
        if progress:
            progress(stage, payload or {})

    status = "failed"
    error: str | None = None
    timeline: dict[str, Any] = {}
    render_meta: dict[str, Any] = {}
    descriptions: list[dict[str, Any]] = []
    try:
        # 0. 大模型探活（不加载权重，并把上一次任务残留的模型显存释放掉，避免和 ASR 抢卡）
        llm.available()
        # 视觉模型也要清：上次跑视觉分支时它会常驻 2.8GB，会和 ASR 抢卡
        llm.unload(extra=[cfg.vision.vlm_model])
        notify("llm_ready", {"available": llm.available()})

        # 1. 下载
        notify("download")
        source_path = work_dir / "source.mp4"
        download_meta = media.download_video(url, source_path, cfg, tracer)
        # DVD 分片会被拼成 .ts，实际路径以返回值为准
        source_path = Path(download_meta.get("path") or source_path)
        tracer.metric("source_bytes", download_meta["bytes"])
        tracer.metric("source_sha256", download_meta["sha256"])
        notify("downloaded", {"bytes": download_meta["bytes"]})

        # 2. 探测
        notify("probe")
        info = media.probe(source_path, cfg, tracer)
        _write_json(run_dir / "probe.json", info)
        if info["duration"] <= 0:
            raise ValueError("视频时长为 0，无法处理")
        has_audio = bool(info["has_audio"])
        if not has_audio:
            tracer.log("visual_branch", note="素材无音轨，切换到纯画面分段")

        # 3. 音频与镜头解析（无音轨时只保留镜头信号）
        pauses: list[tuple[float, float, float]] = []
        times: Any = None
        db: Any = None
        bpm = 0.0
        if has_audio:
            notify("audio")
            samples = media.extract_pcm(source_path, cfg, tracer)
            times, db = media.frame_energy(samples, 16000)
            pauses = media.detect_pauses(times, db)
            bpm = media.estimate_bpm(samples, 16000)
            _write_json(
                run_dir / "audio.json",
                {
                    "pauses": len(pauses),
                    "pause_total_s": round(sum(p[2] for p in pauses), 2),
                    "bpm": bpm,
                    "energy_frames": int(len(times)),
                },
            )
            tracer.metric("pause_count", len(pauses))
            tracer.metric("bpm", bpm)
        else:
            _write_json(run_dir / "audio.json", {"pauses": 0, "bpm": 0.0, "note": "无音轨，走视觉分支"})

        notify("scene")
        shots = media.detect_scenes(source_path, cfg, tracer)
        _write_json(run_dir / "shots.json", {"cut_count": len(shots), "cuts": shots})

        # 4. ASR（仅音轨素材；有音轨但没识别到词时降级到视觉分支）
        asr: dict[str, Any] = {"language": None, "blocks": []}
        if has_audio:
            notify("asr")
            asr_engine = speech.ASREngine(cfg)
            # 识别进度按 2% / 1.5s 节流上报，避免逐句刷屏
            last = {"pct": -1.0, "at": 0.0}

            def _asr_progress(done_s: float, total_s: float) -> None:
                pct = done_s / total_s if total_s > 0 else 0.0
                now = time.perf_counter()
                if pct - last["pct"] < 0.02 and now - last["at"] < 1.5:
                    return
                last["pct"], last["at"] = pct, now
                notify(
                    "asr",
                    {
                        "progress": round(pct, 3),
                        "done_s": round(done_s, 1),
                        "total_s": round(total_s, 1),
                    },
                )

            try:
                asr = asr_engine.transcribe(samples, 16000, tracer, on_progress=_asr_progress)
            finally:
                # 无论成功、无语音还是抛错，都把 ASR 显存还给 GPU，避免残留权重拖慢或 OOM 后续任务
                asr_engine.unload()
                tracer.log("asr_unloaded", note="释放显存给大模型")
            if not asr.get("blocks"):
                tracer.log("asr_empty", note="有音轨但未识别到语音，降级为视觉分支")
                has_audio = False
            else:
                speech_ratio, chars_per_min, has_words = _speech_density(asr, info["duration"])
                tracer.metric("speech_ratio", round(speech_ratio, 4))
                tracer.metric("speech_chars_per_min", round(chars_per_min, 2))
                # 语音占比过低说明素材以音乐/环境声为主，按画面内容分段更可靠
                sparse = (
                    speech_ratio < SPEECH_MIN_RATIO if has_words else chars_per_min < SPEECH_MIN_CPM
                )
                if sparse:
                    tracer.log(
                        "asr_sparse",
                        note=(
                            f"有效语音占比 {speech_ratio:.2%}、{chars_per_min:.1f} 字/分钟，"
                            "素材以音乐/环境声为主，降级为视觉分支"
                        ),
                    )
                    has_audio = False
        _write_json(run_dir / "asr.json", asr)

        # 5. 分段：语音分支用句子块，视觉分支用镜头单元
        segment_branch = "speech" if has_audio else "visual"
        if segment_mode == "visual" and segment_branch != "visual":
            tracer.log("segment_mode_forced", note="按请求强制使用画面分段")
            segment_branch = "visual"
        elif segment_mode == "speech" and segment_branch != "speech":
            if asr.get("blocks"):
                tracer.log("segment_mode_forced", note="按请求强制使用语音分段")
                segment_branch = "speech"
            else:
                tracer.log("segment_mode_fallback", note="请求语音分段但无可用句块，仍走画面分段")
        mode = segment_branch
        notify("segment", {"mode": mode})
        visual_meta: dict[str, Any] = {}
        if segment_branch == "speech":
            tracer.metric("blocks", len(asr["blocks"]))
            segs, scores = segment.segment_blocks(
                asr["blocks"], shots, pauses, times, db, cfg.segment
            )
            blocks = asr["blocks"]
        else:
            notify("visual", {"phase": "segment"})
            sample_t, frames = media.sample_frames(source_path, cfg, tracer, info)
            stats = media.frame_stats(sample_t, frames)
            # ffmpeg 的 scene 打分在纯色卡片/录屏上几乎为 0，用采样帧的颜色跳变补检切点
            extra_cuts = media.visual_cuts(sample_t, stats) if sample_t.size else []
            if extra_cuts:
                shots = sorted(set(shots) | set(extra_cuts))
                _write_json(
                    run_dir / "shots.json",
                    {
                        "cut_count": len(shots),
                        "ffmpeg_cuts": len(shots) - len(extra_cuts),
                        "visual_cuts": len(extra_cuts),
                        "cuts": shots,
                    },
                )
                tracer.metric("visual_cuts_extra", len(extra_cuts))
            units = segment.build_visual_units(shots, info["duration"], cfg.vision.max_unit_s)
            media.attach_unit_stats(units, sample_t, stats)
            ocr_stats = media.ocr_units(source_path, units, cfg, tracer, run_dir / "frames")
            scores = segment.visual_boundary_scores(units, cfg.vision)
            segs, scores = segment.segment_visual(units, scores, cfg.vision)
            blocks = units
            visual_meta = {
                "units": len(units),
                "sampled_frames": int(sample_t.size),
                "shot_count": len(shots),
                "extra_cuts": len(extra_cuts),
                "ocr": ocr_stats,
            }
            _write_json(run_dir / "visual.json", visual_meta)
            tracer.metric("visual_units", len(units))
            tracer.metric("visual_ocr_frames", ocr_stats.get("frames", 0))
        _write_json(
            run_dir / "segments.json",
            {
                "mode": mode,
                "count": len(segs),
                "boundary_scores": scores,
                "segments": [s.to_dict() for s in segs],
            },
        )
        tracer.metric("segments", len(segs))
        if not segs:
            raise ValueError("分段结果为空")

        # 6. 分段描述（此时 whisper 已释放显存，再把小模型加载进来）
        notify("describe", {"segments": len(segs), "mode": mode})
        llm.warmup()
        seg_dicts = [s.to_dict() for s in segs]

        def _describe_progress(done: int, total: int) -> None:
            # 理解阶段按段回报，界面显示 x/y 与百分比
            notify(
                "describe",
                {
                    "progress": round(done / total, 3) if total else 1.0,
                    "done": done,
                    "total": total,
                },
            )

        if has_audio:
            descriptions = understand.describe_segments(
                seg_dicts, cfg, llm, tracer, on_progress=_describe_progress
            )
            # 覆盖率不达标的段做一次定向修复：避免「摘要是模型自己编的」却带着 degraded=False 进入下游
            low = [
                d
                for d in descriptions
                if d["coverage"] < understand.COVERAGE_TARGET or not d.get("key_points")
            ]
            if low:
                notify("describe_repair", {"targets": len(low)})
                descriptions, repair_stats = understand.repair_descriptions(
                    seg_dicts, descriptions, cfg, llm, tracer
                )
                tracer.metric(
                    "description_repaired", repair_stats["llm_fixed"] + repair_stats["rule_fixed"]
                )
                if repair_stats["unfixed"]:
                    tracer.degrade("describe", f"{repair_stats['unfixed']} 段描述修复未达标")
        else:
            _attach_visual_context(seg_dicts, blocks)
            descriptions = understand.describe_visual_segments(
                seg_dicts, cfg, llm, tracer, on_progress=_describe_progress
            )
        _write_json(run_dir / "descriptions.json", descriptions)
        covered = sum(1 for d in descriptions if d["coverage"] >= 0.5 and not d["degraded"])
        tracer.metric("description_covered", covered)

        if do_edit:
            timeline, render_meta = _edit_stages(
                instruction=instruction,
                target_s=target_s,
                ratio=ratio,
                must_include=must_include,
                seg_dicts=seg_dicts,
                descriptions=descriptions,
                blocks=blocks,
                cfg=cfg,
                llm=llm,
                tracer=tracer,
                source_path=source_path,
                run_dir=run_dir,
                work_dir=work_dir,
                has_audio=has_audio,
                notify=notify,
            )
        else:
            # 只做「拉取 + 分段 + 理解」，跳过主线/召回/时间轴/合成
            tracer.log("edit_skipped", note="仅分析模式")

        status = "success"

    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        tracer.log("pipeline_failed", error=error, trace=traceback.format_exc()[-1500:])
        raise
    finally:
        latency = tracer.finish()
        _write_json(
            run_dir / "manifest.json",
            {
                "run_id": run_id,
                "status": status,
                "error": error,
                "url": url,
                "instruction": instruction,
                "target_duration_s": target_s,
                "versions": _versions(),
                "config": cfg.snapshot(),
                "artifacts": _manifest_artifacts(run_dir),
                "latency": latency,
            },
        )
        notify("done", {"status": status, "error": error})

    return {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "output_video": str(run_dir / "output.mp4") if do_edit else None,
        "segments_path": str(run_dir / "segments.json"),
        "descriptions_path": str(run_dir / "descriptions.json"),
        "segments": len(descriptions),
        "latency": latency,
        "degraded": latency["degradations"],
        "timeline_items": len(timeline.get("timeline", [])),
        "actual_duration": render_meta.get("actual_duration"),
    }


def _synth_blocks(
    seg_dicts: list[dict[str, Any]], shots: list[float]
) -> list[dict[str, Any]]:
    """复用分析结果时按分段合成可召回块。

    整片流程里的块是 ASR 句块（1~3s）或视觉单元，复用流程没有这些原始块，
    直接拿整段当块会超出主线给的时长过滤区间导致召回为空，所以按 6s 上限均分，
    音画起止点仍严格落在段内，并同步改写 seg.block_ids 维持段-块对应关系。
    """
    blocks: list[dict[str, Any]] = []
    for i, seg in enumerate(seg_dicts):
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") or 0)
        dur = max(end - start, 0.0)
        text = str(seg.get("text") or "")
        parts = max(1, int(round(dur / 6.0))) if dur > 6.0 else 1
        step = dur / parts
        ids: list[str] = []
        for k in range(parts):
            b0 = round(start + step * k, 3)
            b1 = round(end if k == parts - 1 else start + step * (k + 1), 3)
            block_id = f"segblk{i:04d}_{k:02d}"
            ids.append(block_id)
            blocks.append(
                {
                    "block_id": block_id,
                    "start": b0,
                    "end": b1,
                    "duration": round(max(b1 - b0, 0.0), 3),
                    "text": text,
                    # 段首尾本身就是安全切点；_snap_cut_points 要求切点非空
                    "cut_points": sorted([b0, b1, *[c for c in shots if b0 < c < b1]]),
                }
            )
        seg["block_ids"] = ids
    return blocks


def run_pipeline_from_analysis(
    source_path: str,
    analysis_dir: Path,
    cfg: Config,
    instruction: str,
    target_s: float | None = None,
    ratio: str = "9:16",
    must_include: list[str] | None = None,
    run_id: str | None = None,
    template: str = "auto",
    segment_indexes: list[int] | None = None,
    progress: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """复用素材已有的分析产物出片：跳过接入/探测/ASR/分段/理解，直接主线→合成。

    只把用户选中的分段（segment_indexes 指向 segments.json 的下标）交给主线，
    这样成片的提示词完全来自「已分析并可能被人工纠正过的分段描述」。
    """
    cfg.ensure_dirs()
    run_id = run_id or new_run_id()
    run_dir = cfg.runs_dir / run_id
    work_dir = run_dir / "media"
    run_dir.mkdir(parents=True, exist_ok=True)
    target_s = float(target_s or cfg.edit.target_duration_s)
    must_include = must_include or []
    hint = TEMPLATES.get(template, ("", ""))[1]
    if hint:
        instruction = f"{hint}。{instruction}".strip("。 ") if instruction.strip() else hint
    ratio_sizes = {
        "9:16": (1080, 1920),
        "16:9": (1920, 1080),
        "1:1": (1080, 1080),
        "4:5": (1080, 1350),
        "4:3": (1440, 1080),
        "3:4": (1080, 1440),
    }
    if ratio in ratio_sizes:
        cfg = replace(
            cfg,
            render=replace(
                cfg.render, width=ratio_sizes[ratio][0], height=ratio_sizes[ratio][1]
            ),
        )

    probe = _read_json(analysis_dir / "probe.json") or {}
    shots_payload = _read_json(analysis_dir / "shots.json") or {}
    shots = [float(c) for c in shots_payload.get("cuts") or []]
    seg_payload = _read_json(analysis_dir / "segments.json") or {}
    all_segs = seg_payload.get("segments") or []
    all_descs = _read_json(analysis_dir / "descriptions.json") or []
    if not all_segs:
        raise ValueError("复用的分析运行缺少 segments.json，请先重新分析该素材")

    order = (
        list(range(len(all_segs)))
        if not segment_indexes
        else [i for i in segment_indexes if 0 <= i < len(all_segs)]
    )
    if not order:
        raise ValueError("没有选中的分段，无法出片")
    seg_dicts = [dict(all_segs[i]) for i in order]
    wanted_ids = {s["segment_id"] for s in seg_dicts}
    descriptions = [d for d in all_descs if d.get("segment_id") in wanted_ids]

    # 复用分析保留的源文件：优先用分析运行里的 media/source.mp4，其次回落到素材原路径
    media_src = analysis_dir / "media" / "source.mp4"
    if not media_src.exists():
        local = media.resolve_local_path(source_path)
        if local is None:
            raise ValueError(f"找不到可用的源视频：{source_path}")
        media_src = Path(local)

    # 视觉分支出片时源视频仍带音轨，但分段/描述来自画面，按无音轨合成更稳
    has_audio = bool(probe.get("has_audio")) and seg_payload.get("mode") != "visual"

    tracer = Tracer(run_id, run_dir)
    llm = LLMClient(cfg.llm, tracer)
    tracer.metric("target_duration_s", target_s)
    tracer.metric("segments", len(seg_dicts))
    _write_json(
        run_dir / "input.json",
        {
            "run_id": run_id,
            "url": source_path,
            "instruction": instruction,
            "template": template,
            "segment_mode": seg_payload.get("mode") or "auto",
            "target_duration_s": target_s,
            "ratio": ratio,
            "must_include": must_include,
            "reuse": {
                "analysis_run_id": analysis_dir.name,
                "segments_total": len(all_segs),
                "segments_used": len(seg_dicts),
                "segment_indexes": order,
            },
            "config": cfg.snapshot(),
        },
    )
    _write_json(run_dir / "probe.json", probe)
    _write_json(run_dir / "shots.json", shots_payload)
    _write_json(
        run_dir / "segments.json",
        {
            "mode": seg_payload.get("mode"),
            "count": len(seg_dicts),
            "boundary_scores": [],
            "segments": seg_dicts,
        },
    )
    _write_json(run_dir / "descriptions.json", descriptions)

    def notify(stage: str, payload: dict[str, Any] | None = None) -> None:
        if progress:
            progress(stage, payload or {})

    status = "failed"
    error: str | None = None
    timeline: dict[str, Any] = {}
    render_meta: dict[str, Any] = {}
    try:
        llm.available()
        llm.unload(extra=[cfg.vision.vlm_model])
        notify("llm_ready", {"available": llm.available(), "reuse": analysis_dir.name})
        llm.warmup()

        blocks = _synth_blocks(seg_dicts, shots)
        timeline, render_meta = _edit_stages(
            instruction=instruction,
            target_s=target_s,
            ratio=ratio,
            must_include=must_include,
            seg_dicts=seg_dicts,
            descriptions=descriptions,
            blocks=blocks,
            cfg=cfg,
            llm=llm,
            tracer=tracer,
            source_path=media_src,
            run_dir=run_dir,
            work_dir=work_dir,
            has_audio=has_audio,
            notify=notify,
        )
        status = "success"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        tracer.log("pipeline_failed", error=error, trace=traceback.format_exc()[-1500:])
        raise
    finally:
        latency = tracer.finish()
        _write_json(
            run_dir / "manifest.json",
            {
                "run_id": run_id,
                "status": status,
                "error": error,
                "url": source_path,
                "instruction": instruction,
                "target_duration_s": target_s,
                "reused_analysis": analysis_dir.name,
                "versions": _versions(),
                "config": cfg.snapshot(),
                "artifacts": _manifest_artifacts(run_dir),
                "latency": latency,
            },
        )
        notify("done", {"status": status, "error": error})

    return {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "output_video": str(run_dir / "output.mp4"),
        "segments_path": str(run_dir / "segments.json"),
        "descriptions_path": str(run_dir / "descriptions.json"),
        "segments": len(descriptions),
        "latency": latency,
        "degraded": latency["degradations"],
        "timeline_items": len(timeline.get("timeline", [])),
        "actual_duration": render_meta.get("actual_duration"),
    }
