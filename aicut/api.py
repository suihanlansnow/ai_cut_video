"""HTTP 服务：提交远程链接，异步跑完整混剪，随时查询进度与延时。"""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import load_config
from .pipeline import run_pipeline
from .tracing import aggregate_stats, read_trace

app = FastAPI(title="AI 智能混剪", version="0.1.0")
_cfg = load_config()
# 只能串行：一次运行会占满 GPU（whisper + 7B），并发会互相抢显存导致双双失败
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aicut")
_jobs: dict[str, dict[str, Any]] = {}
_jobs_max = 50
_lock = threading.Lock()


def _prune_jobs() -> None:
    """只保留最近 50 条已结束的作业状态，避免内存无限增长。"""
    with _lock:
        overflow = len(_jobs) - _jobs_max
        if overflow <= 0:
            return
        finished = [jid for jid, j in _jobs.items() if j["status"] in {"success", "failed"}]
        for jid in finished[:overflow]:
            _jobs.pop(jid, None)


class JobRequest(BaseModel):
    url: str = Field(..., description="远程视频直链")
    instruction: str = Field("", description="用户剪辑意图")
    target_duration: float | None = Field(None, description="目标时长（秒）")
    ratio: str = Field("9:16")
    must_include: list[str] = Field(default_factory=list)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "runs_dir": str(_cfg.runs_dir),
        "llm": {"model": _cfg.llm.model, "host": _cfg.llm.host},
        "asr": {"model": _cfg.asr.model_size},
    }


@app.post("/jobs")
def create_job(req: JobRequest) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    with _lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "url": req.url,
            "instruction": req.instruction,
            "run_id": None,
            "result": None,
            "error": None,
            "progress": [],
        }
    _prune_jobs()
    _executor.submit(_run_job, job_id, req)
    return {"job_id": job_id, "status": "queued"}


def _run_job(job_id: str, req: JobRequest) -> None:
    def progress(stage: str, payload: dict[str, Any]) -> None:
        with _lock:
            _jobs[job_id]["progress"].append({"stage": stage, **payload})
            if stage not in {"done"}:
                _jobs[job_id]["status"] = "running"

    with _lock:
        _jobs[job_id]["status"] = "running"
    try:
        result = run_pipeline(
            url=req.url,
            instruction=req.instruction,
            cfg=_cfg,
            target_s=req.target_duration,
            ratio=req.ratio,
            must_include=req.must_include,
            progress=progress,
        )
        with _lock:
            _jobs[job_id].update(
                {"status": "success", "run_id": result["run_id"], "result": result}
            )
    except Exception as exc:  # noqa: BLE001
        with _lock:
            _jobs[job_id].update({"status": "failed", "error": f"{type(exc).__name__}: {exc}"})


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with _lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="job 不存在")
    data = dict(job)
    if job.get("run_id"):
        latency = Path(_cfg.runs_dir) / job["run_id"] / "latency.json"
        if latency.exists():
            import json

            data["latency"] = json.loads(latency.read_text(encoding="utf-8"))
    return data


@app.get("/jobs/{job_id}/trace")
def get_trace(job_id: str) -> list[dict[str, Any]]:
    with _lock:
        job = _jobs.get(job_id)
    if not job or not job.get("run_id"):
        raise HTTPException(status_code=404, detail="trace 不存在")
    return read_trace(Path(_cfg.runs_dir) / job["run_id"])


@app.get("/jobs/{job_id}/output")
def get_output(job_id: str):
    with _lock:
        job = _jobs.get(job_id)
    if not job or not job.get("run_id"):
        raise HTTPException(status_code=404, detail="成片不存在")
    path = Path(_cfg.runs_dir) / job["run_id"] / "output.mp4"
    if not path.exists():
        raise HTTPException(status_code=404, detail="成片不存在")
    return FileResponse(path, media_type="video/mp4", filename=f"{job['run_id']}.mp4")


@app.get("/stats")
def stats(last: int = 50) -> dict[str, Any]:
    return aggregate_stats(_cfg.runs_dir, last)
