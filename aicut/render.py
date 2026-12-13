"""成片合成：按时间轴裁切，xfade/acrossfade 拼接，保证切点与音频过渡自然。"""

from __future__ import annotations

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import Config
from .tracing import Tracer

TRANSITION_FRAMES = {"cut": 1, "match_cut": 4, "dissolve": 10, "fade": 15}
XFADE_NAME = {"cut": "fade", "match_cut": "fade", "dissolve": "fade", "fade": "fadeblack"}


@lru_cache(maxsize=8)
def _has_encoder(ffmpeg: str, name: str) -> bool:
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        return name in (proc.stdout or "")
    except Exception:  # noqa: BLE001
        return False


def _pick_encoder(cfg: Config, tracer: Tracer) -> str:
    choice = (cfg.render.encoder or "auto").strip().lower()
    if choice in ("libx264", "h264_nvenc"):
        encoder = choice
    elif _has_encoder(cfg.ffmpeg, "h264_nvenc"):
        encoder = "h264_nvenc"
    else:
        encoder = "libx264"
    tracer.log("渲染编码器", encoder=encoder, mode=choice)
    return encoder


def _video_encode_args(cfg: Config, encoder: str) -> list[str]:
    if encoder == "h264_nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", cfg.render.nvenc_preset,
            "-rc", "vbr",
            "-cq", str(cfg.render.nvenc_cq),
            "-b:v", "0",
        ]
    return [
        "-c:v", "libx264",
        "-preset", cfg.render.preset,
        "-crf", str(cfg.render.crf),
    ]


def render(
    source: Path,
    timeline: dict[str, Any],
    cfg: Config,
    tracer: Tracer,
    work_dir: Path,
    has_audio: bool,
) -> dict[str, Any]:
    items = [i for i in timeline.get("timeline", []) if i.get("duration", 0) > 0]
    if not items:
        raise ValueError("时间轴为空，无法合成")
    work_dir.mkdir(parents=True, exist_ok=True)
    encoder = _pick_encoder(cfg, tracer)
    items = list(items)
    if cfg.render.fast_cuts:
        # 快速模式：所有转场降级为硬切，配合 concat 直拷
        items = [dict(x) for x in items]
        for it in items[1:]:
            it["transition_in"] = {"type": "cut", "frames": 0}
    copy_mode = _cut_only(items)

    def build_clips(enc: str) -> list[dict[str, Any]]:
        def one(idx: int) -> dict[str, Any]:
            item = items[idx]
            clip_path = work_dir / f"clip_{idx:02d}.mp4"
            with tracer.span(
                "render_clip",
                f"extract_{idx:02d}",
                budget_s=cfg.budget.render_s,
                block_id=item.get("block_id"),
                duration=item.get("duration"),
                encoder=enc,
                workers=cfg.render.clip_workers,
                end_fade=copy_mode and idx == len(items) - 1,
            ):
                _extract_clip(
                    source, item, clip_path, cfg, has_audio, enc,
                    end_fade=copy_mode and idx == len(items) - 1,
                )
            return {"path": clip_path, "duration": float(item["duration"]), "item": item}

        workers = max(1, min(int(cfg.render.clip_workers or 1), len(items)))
        if workers == 1:
            return [one(idx) for idx in range(len(items))]
        # 片段之间互不依赖，并行裁切；tracer 内部按线程隔离 span 栈
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="render_clip") as pool:
            return list(pool.map(one, range(len(items))))

    try:
        clips = build_clips(encoder)
    except RuntimeError:
        if encoder != "h264_nvenc":
            raise
        tracer.degrade("render", "NVENC 裁切失败，回退 libx264")
        encoder = "libx264"
        clips = build_clips(encoder)

    output = work_dir / "output.mp4"
    with tracer.span(
        "render_assemble",
        "concat_copy" if copy_mode else "parallel_av",
        budget_s=cfg.budget.render_s,
        clips=len(clips),
        encoder=encoder,
        fast_cuts=cfg.render.fast_cuts,
        parallel_av=cfg.render.parallel_av,
    ) as sp:
        mode = "xfade"
        total = 0.0
        track_stats: dict[str, float] = {}
        assembled = False
        if cfg.render.parallel_av and len(clips) > 1 and not copy_mode:
            try:
                total, track_stats = _assemble_parallel(clips, output, cfg, encoder)
                mode = "parallel"
                assembled = True
            except RuntimeError:
                if encoder == "h264_nvenc":
                    tracer.degrade("render", "NVENC 并行拼接失败，回退 libx264")
                    encoder = "libx264"
                    try:
                        total, track_stats = _assemble_parallel(clips, output, cfg, encoder)
                        mode = "parallel"
                        assembled = True
                    except RuntimeError:
                        tracer.degrade("render", "并行拼接失败，回退单进程拼接")
                else:
                    tracer.degrade("render", "并行拼接失败，回退单进程拼接")

        if not assembled:
            cmd, total, mode = _assemble_cmd(clips, output, cfg, encoder, copy_mode)
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.render_s)
            if proc.returncode != 0 and mode == "copy":
                tracer.degrade("render", "concat 直拷失败，回退重编码拼接")
                cmd, total, mode = _assemble_cmd(clips, output, cfg, encoder, False)
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.render_s)
            if proc.returncode != 0 and encoder == "h264_nvenc":
                tracer.degrade("render", "NVENC 合成失败，回退 libx264")
                encoder = "libx264"
                cmd, total, mode = _assemble_cmd(clips, output, cfg, encoder, copy_mode)
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.render_s)
            if proc.returncode != 0:
                raise RuntimeError(f"合成失败：{proc.stderr[-1200:]}")
        sp.attrs.update(
            {
                "expected_duration": round(total, 2),
                "encoder": encoder,
                "mode": mode,
                **track_stats,
            }
        )
    return {
        "output_path": str(output),
        "clips": len(clips),
        "expected_duration": round(total, 2),
        "size": output.stat().st_size if output.exists() else 0,
    }


def _extract_clip(
    source: Path,
    item: dict[str, Any],
    dest: Path,
    cfg: Config,
    has_audio: bool,
    encoder: str,
    end_fade: bool = False,
) -> None:
    start = float(item["src_in"])
    dur = float(item["duration"])
    fade_st = max(dur - 0.3, 0.0)
    if (cfg.render.scale_mode or "pad").lower() == "fill":
        # 铺满画幅：等比放大后居中裁剪，避免黑边但会切掉画面边缘
        vf = (
            f"scale={cfg.render.width}:{cfg.render.height}:force_original_aspect_ratio=increase,"
            f"crop={cfg.render.width}:{cfg.render.height},"
            f"fps={cfg.render.fps},setsar=1"
        )
    else:
        vf = (
            f"scale={cfg.render.width}:{cfg.render.height}:force_original_aspect_ratio=decrease,"
            f"pad={cfg.render.width}:{cfg.render.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"fps={cfg.render.fps},setsar=1"
        )
    if end_fade:
        # 直拷拼接无法在成片上再做淡出，把片尾淡出提前烘进最后一段
        vf += f",fade=t=out:st={fade_st:.3f}:d=0.3"
    af = _audio_filter(cfg)
    if end_fade:
        af += f",afade=t=out:st={fade_st:.3f}:d=0.3"
    # -ss 放在 -i 之前：走快速定位但仍是帧精确，避免每个片段都从头解码整条源视频
    cmd = [cfg.ffmpeg, "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(source)]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={cfg.render.audio_rate}:cl=stereo"]
    cmd += ["-t", f"{dur:.3f}", "-map", "0:v:0"]
    if has_audio:
        cmd += ["-map", "0:a:0", "-af", af]
    else:
        cmd += ["-map", "1:a:0", "-shortest"]
    cmd += [
        "-vf", vf,
        *_video_encode_args(cfg, encoder),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", str(cfg.render.audio_rate), "-ac", "2",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.render_s)
    if proc.returncode != 0:
        raise RuntimeError(f"裁切 {item.get('block_id')} 失败：{proc.stderr[-800:]}")


def _audio_filter(cfg: Config) -> str:
    return (
        f"loudnorm=I={cfg.render.loudness_lufs}:TP=-1.5:LRA=11,"
        f"highpass=f=60,afade=t=in:st=0:d=0.03,"
        f"aresample={cfg.render.audio_rate}"
    )


def _transition_duration(item: dict[str, Any], prev_dur: float, cur_dur: float, cfg: Config) -> float:
    ttype = (item.get("transition_in") or {}).get("type", "cut")
    frames = int((item.get("transition_in") or {}).get("frames") or TRANSITION_FRAMES.get(ttype, 1))
    # xfade 需要至少 2 帧才有有效过渡区，1 帧会导致整条视频链被截断
    dur = max(frames, 2) / cfg.render.fps
    return min(dur, prev_dur * 0.4, cur_dur * 0.4)


def _cut_only(items: list[dict[str, Any]]) -> bool:
    """除首段外全部为硬切时可直接 concat 拷贝，省掉整条重编码链路。"""
    return all(
        ((it.get("transition_in") or {}).get("type") or "cut") == "cut"
        for it in items[1:]
    )


def _xfade_filters(
    clips: list[dict[str, Any]], cfg: Config
) -> tuple[list[str], list[str], float]:
    """视频 xfade 链与音频 acrossfade 链使用同一组偏移，返回 (视频段, 音频段, 总时长)。"""
    durations = [c["duration"] for c in clips]
    v_parts: list[str] = []
    a_parts: list[str] = []
    v_prev, a_prev = "0:v", "0:a"
    merged = durations[0]
    for idx in range(1, len(clips)):
        item = clips[idx]["item"]
        ttype = (item.get("transition_in") or {}).get("type", "cut")
        d = _transition_duration(item, durations[idx - 1], durations[idx], cfg)
        offset = max(merged - d, 0.0)
        v_out, a_out = f"v{idx}", f"a{idx}"
        v_parts.append(
            f"[{v_prev}][{idx}:v]xfade=transition={XFADE_NAME.get(ttype, 'fade')}:"
            f"duration={d:.3f}:offset={offset:.3f}[{v_out}]"
        )
        a_parts.append(f"[{a_prev}][{idx}:a]acrossfade=d={d:.3f}:c1=tri:c2=tri[{a_out}]")
        v_prev, a_prev = v_out, a_out
        merged = merged + durations[idx] - d
    total = merged
    fade_st = max(total - 0.3, 0)
    v_parts.append(f"[{v_prev}]fade=t=out:st={fade_st:.3f}:d=0.3[vout]")
    a_parts.append(f"[{a_prev}]afade=t=out:st={fade_st:.3f}:d=0.3[aout]")
    return v_parts, a_parts, total


def _run_track(
    clips: list[dict[str, Any]],
    dest: Path,
    cfg: Config,
    encoder: str,
    parts: list[str],
    label: str,
    video: bool,
) -> float:
    cmd = [cfg.ffmpeg, "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", str(c["path"])]
    cmd += ["-filter_complex", ";".join(parts), "-map", label]
    if video:
        cmd += [*_video_encode_args(cfg, encoder), "-pix_fmt", "yuv420p", "-r", str(cfg.render.fps), "-an"]
    else:
        cmd += ["-vn", "-c:a", "aac", "-b:a", "192k", "-ar", str(cfg.render.audio_rate), "-ac", "2"]
    cmd += [str(dest)]
    started = time.perf_counter()
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=cfg.budget.render_s,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"轨道合成失败：{proc.stderr[-1000:]}")
    return time.perf_counter() - started


def _assemble_parallel(
    clips: list[dict[str, Any]],
    output: Path,
    cfg: Config,
    encoder: str,
) -> tuple[float, dict[str, float]]:
    """视频/音频两条 ffmpeg 并行，最后 -c copy 封装。"""
    v_parts, a_parts, total = _xfade_filters(clips, cfg)
    video_path = output.parent / "video_track.mp4"
    audio_path = output.parent / "audio_track.m4a"
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="assemble") as pool:
        fv = pool.submit(_run_track, clips, video_path, cfg, encoder, v_parts, "[vout]", True)
        fa = pool.submit(_run_track, clips, audio_path, cfg, encoder, a_parts, "[aout]", False)
        video_s = fv.result()
        audio_s = fa.result()
    parallel_s = time.perf_counter() - started
    mux_started = time.perf_counter()
    mux = [
        cfg.ffmpeg, "-y", "-v", "error", "-i", str(video_path), "-i", str(audio_path),
        "-c", "copy", "-movflags", "+faststart", str(output),
    ]
    proc = subprocess.run(
        mux, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=cfg.budget.render_s,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"音视频封装失败：{proc.stderr[-1000:]}")
    return total, {
        "video_s": round(video_s, 2),
        "audio_s": round(audio_s, 2),
        "track_parallel_s": round(parallel_s, 2),
        "mux_s": round(time.perf_counter() - mux_started, 2),
    }


def _assemble_cmd(
    clips: list[dict[str, Any]], output: Path, cfg: Config, encoder: str, copy_mode: bool = False
) -> tuple[list[str], float, str]:
    durations = [c["duration"] for c in clips]
    cmd = [cfg.ffmpeg, "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", str(c["path"])]

    if copy_mode:
        total = sum(durations)
        list_path = output.parent / "concat_list.txt"
        lines = [
            "file '" + str(c["path"].as_posix()).replace("'", "'\\''") + "'"
            for c in clips
        ]
        list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return [
            cfg.ffmpeg, "-y", "-v", "error", "-f", "concat", "-safe", "0",
            "-i", str(list_path), "-c", "copy", "-movflags", "+faststart", str(output),
        ], total, "copy"

    if len(clips) == 1:
        total = durations[0]
        vf = f"fade=t=out:st={max(total - 0.3, 0):.2f}:d=0.3"
        filter_complex = f"[0:v]{vf}[v];[0:a]afade=t=out:st={max(total - 0.3, 0):.2f}:d=0.3[a]"
        cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "[a]"]
        mode = "single"
    else:
        v_parts, a_parts, total = _xfade_filters(clips, cfg)
        cmd += [
            "-filter_complex", ";".join(v_parts + a_parts),
            "-map", "[vout]", "-map", "[aout]",
        ]
        mode = "xfade"
    cmd += [
        *_video_encode_args(cfg, encoder),
        "-pix_fmt", "yuv420p", "-r", str(cfg.render.fps),
        "-c:a", "aac", "-b:a", "192k", "-ar", str(cfg.render.audio_rate), "-ac", "2",
        "-movflags", "+faststart",
        str(output),
    ]
    return cmd, total, mode


def probe_duration(path: Path, cfg: Config) -> float:
    cmd = [cfg.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0
