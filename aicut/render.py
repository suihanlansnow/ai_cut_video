"""成片合成：按时间轴裁切，xfade/acrossfade 拼接，保证切点与音频过渡自然。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .config import Config
from .tracing import Tracer

TRANSITION_FRAMES = {"cut": 1, "match_cut": 4, "dissolve": 10, "fade": 15}
XFADE_NAME = {"cut": "fade", "match_cut": "fade", "dissolve": "fade", "fade": "fadeblack"}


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

    clips: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        clip_path = work_dir / f"clip_{idx:02d}.mp4"
        with tracer.span(
            "render_clip",
            f"extract_{idx:02d}",
            budget_s=cfg.budget.render_s,
            block_id=item.get("block_id"),
            duration=item.get("duration"),
        ):
            _extract_clip(source, item, clip_path, cfg, has_audio)
        clips.append({"path": clip_path, "duration": float(item["duration"]), "item": item})

    output = work_dir / "output.mp4"
    with tracer.span(
        "render_assemble", "xfade_chain", budget_s=cfg.budget.render_s, clips=len(clips)
    ) as sp:
        cmd, total = _assemble_cmd(clips, output, cfg)
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=cfg.budget.render_s)
        if proc.returncode != 0:
            raise RuntimeError(f"合成失败：{proc.stderr[-1200:]}")
        sp.attrs.update({"cmd_len": len(cmd), "expected_duration": round(total, 2)})
    return {
        "output_path": str(output),
        "clips": len(clips),
        "expected_duration": round(total, 2),
        "size": output.stat().st_size if output.exists() else 0,
    }


def _extract_clip(source: Path, item: dict[str, Any], dest: Path, cfg: Config, has_audio: bool) -> None:
    start = float(item["src_in"])
    dur = float(item["duration"])
    vf = (
        f"scale={cfg.render.width}:{cfg.render.height}:force_original_aspect_ratio=decrease,"
        f"pad={cfg.render.width}:{cfg.render.height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"fps={cfg.render.fps},setsar=1"
    )
    # -ss 放在 -i 之前：走快速定位但仍是帧精确，避免每个片段都从头解码整条源视频
    cmd = [cfg.ffmpeg, "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", str(source)]
    if not has_audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={cfg.render.audio_rate}:cl=stereo"]
    cmd += ["-t", f"{dur:.3f}", "-map", "0:v:0"]
    if has_audio:
        cmd += ["-map", "0:a:0", "-af", _audio_filter(cfg)]
    else:
        cmd += ["-map", "1:a:0", "-shortest"]
    cmd += [
        "-vf", vf,
        "-c:v", "libx264", "-preset", cfg.render.preset, "-crf", str(cfg.render.crf),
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


def _assemble_cmd(clips: list[dict[str, Any]], output: Path, cfg: Config) -> tuple[list[str], float]:
    durations = [c["duration"] for c in clips]
    cmd = [cfg.ffmpeg, "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", str(c["path"])]

    if len(clips) == 1:
        total = durations[0]
        vf = f"fade=t=out:st={max(total - 0.3, 0):.2f}:d=0.3"
        filter_complex = f"[0:v]{vf}[v];[0:a]afade=t=out:st={max(total - 0.3, 0):.2f}:d=0.3[a]"
        cmd += ["-filter_complex", filter_complex, "-map", "[v]", "-map", "[a]"]
    else:
        parts: list[str] = []
        v_prev = "0:v"
        a_prev = "0:a"
        merged = durations[0]
        for idx in range(1, len(clips)):
            item = clips[idx]["item"]
            ttype = (item.get("transition_in") or {}).get("type", "cut")
            d = _transition_duration(item, durations[idx - 1], durations[idx], cfg)
            offset = max(merged - d, 0.0)
            v_out = f"v{idx}"
            a_out = f"a{idx}"
            parts.append(
                f"[{v_prev}][{idx}:v]xfade=transition={XFADE_NAME.get(ttype, 'fade')}:"
                f"duration={d:.3f}:offset={offset:.3f}[{v_out}]"
            )
            parts.append(f"[{a_prev}][{idx}:a]acrossfade=d={d:.3f}:c1=tri:c2=tri[{a_out}]")
            v_prev, a_prev = v_out, a_out
            merged = merged + durations[idx] - d
        total = merged
        parts.append(f"[{v_prev}]fade=t=out:st={max(total - 0.3, 0):.3f}:d=0.3[vout]")
        parts.append(f"[{a_prev}]afade=t=out:st={max(total - 0.3, 0):.3f}:d=0.3[aout]")
        cmd += [
            "-filter_complex", ";".join(parts),
            "-map", "[vout]", "-map", "[aout]",
        ]
    cmd += [
        "-c:v", "libx264", "-preset", cfg.render.preset, "-crf", str(cfg.render.crf),
        "-pix_fmt", "yuv420p", "-r", str(cfg.render.fps),
        "-c:a", "aac", "-b:a", "192k", "-ar", str(cfg.render.audio_rate), "-ac", "2",
        "-movflags", "+faststart",
        str(output),
    ]
    return cmd, total


def probe_duration(path: Path, cfg: Config) -> float:
    cmd = [cfg.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0
