"""端到端流水线编排：一个远程链接进，一条成片和一份完整延时报告出。"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import sys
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


def _versions() -> dict[str, Any]:
    v: dict[str, Any] = {"python": sys.version.split()[0], "platform": platform.platform()}
    for name in ("faster_whisper", "ctranslate2", "numpy", "httpx"):
        try:
            mod = __import__(name)
            v[name] = getattr(mod, "__version__", "unknown")
        except Exception:  # noqa: BLE001
            v[name] = None
    return v


def run_pipeline(
    url: str,
    instruction: str,
    cfg: Config,
    target_s: float | None = None,
    ratio: str = "9:16",
    must_include: list[str] | None = None,
    run_id: str | None = None,
    do_edit: bool = True,
    progress: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    cfg.ensure_dirs()
    run_id = run_id or new_run_id()
    run_dir = cfg.runs_dir / run_id
    work_dir = run_dir / "media"
    run_dir.mkdir(parents=True, exist_ok=True)
    target_s = float(target_s or cfg.edit.target_duration_s)
    must_include = must_include or []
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
        llm.unload()
        notify("llm_ready", {"available": llm.available()})

        # 1. 下载
        notify("download")
        source_path = work_dir / "source.mp4"
        download_meta = media.download_video(url, source_path, cfg, tracer)
        tracer.metric("source_bytes", download_meta["bytes"])
        tracer.metric("source_sha256", download_meta["sha256"])
        notify("downloaded", {"bytes": download_meta["bytes"]})

        # 2. 探测
        notify("probe")
        info = media.probe(source_path, cfg, tracer)
        _write_json(run_dir / "probe.json", info)
        if info["duration"] <= 0:
            raise ValueError("视频时长为 0，无法处理")
        if not info["has_audio"]:
            raise ValueError("素材没有音轨，当前版本无法做语音分段")

        # 3. 音频与镜头解析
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

        notify("scene")
        shots = media.detect_scenes(source_path, cfg, tracer)
        _write_json(run_dir / "shots.json", {"cut_count": len(shots), "cuts": shots})

        # 4. ASR
        notify("asr")
        asr_engine = speech.ASREngine(cfg)
        try:
            asr = asr_engine.transcribe(samples, 16000, tracer)
        finally:
            # 无论成功、无语音还是抛错，都把 ASR 显存还给 GPU，避免残留权重拖慢或 OOM 后续任务
            asr_engine.unload()
            tracer.log("asr_unloaded", note="释放显存给大模型")
        _write_json(run_dir / "asr.json", asr)
        if not asr["blocks"]:
            raise ValueError("没有识别到有效语音，无法分段")
        tracer.metric("blocks", len(asr["blocks"]))

        # 5. 语义分段
        notify("segment")
        segs, scores = segment.segment_blocks(
            asr["blocks"], shots, pauses, times, db, cfg.segment
        )
        _write_json(
            run_dir / "segments.json",
            {"count": len(segs), "boundary_scores": scores, "segments": [s.to_dict() for s in segs]},
        )
        tracer.metric("segments", len(segs))
        if not segs:
            raise ValueError("分段结果为空")

        # 6. 分段描述（此时 whisper 已释放显存，再把小模型加载进来）
        notify("describe", {"segments": len(segs)})
        llm.warmup()
        seg_dicts = [s.to_dict() for s in segs]
        descriptions = understand.describe_segments(seg_dicts, cfg, llm, tracer)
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
        _write_json(run_dir / "descriptions.json", descriptions)
        covered = sum(1 for d in descriptions if d["coverage"] >= 0.5 and not d["degraded"])
        tracer.metric("description_covered", covered)

        if do_edit:
            # 7. 主线
            notify("outline")
            outline = edit.build_outline(
                instruction, target_s, ratio, must_include, seg_dicts, descriptions, cfg, llm, tracer
            )
            _write_json(run_dir / "outline.json", outline)

            # 8. 召回
            notify("recall")
            catalog = edit.build_block_catalog(seg_dicts, asr["blocks"], descriptions)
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
            render_meta = render.render(source_path, timeline, cfg, tracer, work_dir, info["has_audio"])
            output = Path(render_meta["output_path"])
            final_path = run_dir / "output.mp4"
            shutil.copy2(output, final_path)
            render_meta["output_path"] = str(final_path)
            render_meta["output_sha256"] = _sha256(final_path)
            render_meta["actual_duration"] = render.probe_duration(final_path, cfg)
            _write_json(run_dir / "render.json", render_meta)
            tracer.artifact("output_video", final_path, bytes=render_meta["size"])
            tracer.metric("output_duration", render_meta["actual_duration"])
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
                "artifacts": sorted(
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
                ),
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
