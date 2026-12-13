"""延时埋点与追溯：每个环节都产出结构化 span，可回放、可聚合。"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def new_run_id(prefix: str = "run") -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


@dataclass
class Span:
    run_id: str
    span_id: str
    parent_span_id: str | None
    stage: str
    name: str
    start_iso: str
    start_perf: float
    end_iso: str | None = None
    duration_ms: float | None = None
    status: str = "running"
    budget_ms: float | None = None
    over_budget: bool = False
    attrs: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "stage": self.stage,
            "name": self.name,
            "start": self.start_iso,
            "end": self.end_iso,
            "duration_ms": round(self.duration_ms, 2) if self.duration_ms is not None else None,
            "budget_ms": self.budget_ms,
            "over_budget": self.over_budget,
            "status": self.status,
            "attrs": self.attrs,
            "error": self.error,
        }


class Tracer:
    """一次混剪任务对应一个 run，落盘 trace.jsonl / latency.json / manifest.json。"""

    def __init__(self, run_id: str, run_dir: Path) -> None:
        self.run_id = run_id
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._spans: list[Span] = []
        self._artifacts: list[dict[str, Any]] = []
        self._degradations: list[dict[str, Any]] = []
        self._metrics: dict[str, Any] = {}
        self._start_perf = time.perf_counter()
        self._start_iso = _now_iso()
        self._trace_path = self.run_dir / "trace.jsonl"
        self._trace_path.write_text("", encoding="utf-8")

    @property
    def _stack(self) -> list[Span]:
        """每个线程独立的 span 栈，便于描述环节并发埋点。"""
        stack = getattr(self._local, "stack", None)
        if stack is None:
            stack = []
            self._local.stack = stack
        return stack

    # ---------- span ----------
    @contextmanager
    def span(
        self,
        stage: str,
        name: str | None = None,
        budget_s: float | None = None,
        **attrs: Any,
    ) -> Iterator[Span]:
        parent = self._stack[-1] if self._stack else None
        sp = Span(
            run_id=self.run_id,
            span_id=uuid.uuid4().hex[:12],
            parent_span_id=parent.span_id if parent else None,
            stage=stage,
            name=name or stage,
            start_iso=_now_iso(),
            start_perf=time.perf_counter(),
            budget_ms=budget_s * 1000 if budget_s else None,
            attrs=dict(attrs),
        )
        with self._lock:
            self._spans.append(sp)
            self._stack.append(sp)
        try:
            yield sp
            sp.status = "ok"
        except Exception as exc:  # noqa: BLE001 - 需要把异常写进 trace 后继续抛
            sp.status = "error"
            sp.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            sp.duration_ms = (time.perf_counter() - sp.start_perf) * 1000
            sp.end_iso = _now_iso()
            if sp.budget_ms and sp.duration_ms > sp.budget_ms:
                sp.over_budget = True
            with self._lock:
                if self._stack and self._stack[-1] is sp:
                    self._stack.pop()
            self._append_line(sp)

    @contextmanager
    def attach(self, parent: "Span") -> Iterator[None]:
        """把已有 span 作为当前线程的父级，让并发子任务挂回同一批次，避免统计把它算成顶层耗时。"""
        with self._lock:
            self._stack.append(parent)
        try:
            yield None
        finally:
            with self._lock:
                if self._stack and self._stack[-1] is parent:
                    self._stack.pop()

    def _append_line(self, sp: Span) -> None:
        line = json.dumps(sp.to_dict(), ensure_ascii=False)
        with self._lock:
            with self._trace_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    # ---------- 记录 ----------
    def artifact(self, name: str, path: Path | str, **meta: Any) -> None:
        entry = {"name": name, "path": str(path), "ts": _now_iso(), **meta}
        with self._lock:
            self._artifacts.append(entry)

    def degrade(self, stage: str, reason: str) -> None:
        entry = {"stage": stage, "reason": reason, "ts": _now_iso()}
        with self._lock:
            self._degradations.append(entry)
        print(f"[degrade] {stage}: {reason}")

    def metric(self, name: str, value: Any) -> None:
        with self._lock:
            self._metrics[name] = value

    def log(self, message: str, **attrs: Any) -> None:
        sp = Span(
            run_id=self.run_id,
            span_id=uuid.uuid4().hex[:12],
            parent_span_id=None,
            stage="log",
            name=message,
            start_iso=_now_iso(),
            start_perf=time.perf_counter(),
            status="info",
            attrs=attrs,
        )
        sp.duration_ms = 0.0
        sp.end_iso = sp.start_iso
        self._append_line(sp)

    # ---------- 汇总 ----------
    def summary(self) -> dict[str, Any]:
        wall_ms = (time.perf_counter() - self._start_perf) * 1000
        stages: dict[str, dict[str, Any]] = {}
        total_top_ms = 0.0
        for sp in self._spans:
            if sp.stage == "log":
                continue
            item = stages.setdefault(
                sp.stage,
                {
                    "stage": sp.stage,
                    "calls": 0,
                    "total_ms": 0.0,
                    "max_ms": 0.0,
                    "over_budget": 0,
                    "budget_ms": sp.budget_ms,
                },
            )
            item["calls"] += 1
            item["total_ms"] += sp.duration_ms or 0.0
            item["max_ms"] = max(item["max_ms"], sp.duration_ms or 0.0)
            item["over_budget"] += 1 if sp.over_budget else 0
            if sp.budget_ms:
                item["budget_ms"] = sp.budget_ms
            if sp.parent_span_id is None:
                total_top_ms += sp.duration_ms or 0.0

        stage_list = []
        for item in stages.values():
            item["total_ms"] = round(item["total_ms"], 2)
            item["max_ms"] = round(item["max_ms"], 2)
            item["avg_ms"] = round(item["total_ms"] / max(item["calls"], 1), 2)
            item["share"] = round(item["total_ms"] / total_top_ms, 4) if total_top_ms else 0.0
            stage_list.append(item)
        stage_list.sort(key=lambda x: x["total_ms"], reverse=True)

        llm_spans = [s for s in self._spans if "eval_tokens" in s.attrs]
        tokens_in = sum(int(s.attrs.get("prompt_tokens") or 0) for s in llm_spans)
        tokens_out = sum(int(s.attrs.get("eval_tokens") or 0) for s in llm_spans)
        llm_total_ms = sum(s.duration_ms or 0.0 for s in llm_spans)
        tok_per_s = round(tokens_out / (llm_total_ms / 1000), 2) if llm_total_ms > 0 else 0.0

        return {
            "run_id": self.run_id,
            "started_at": self._start_iso,
            "finished_at": _now_iso(),
            "wall_ms": round(wall_ms, 2),
            "traced_top_ms": round(total_top_ms, 2),
            "untraced_ms": round(max(wall_ms - total_top_ms, 0.0), 2),
            "stages": stage_list,
            "bottleneck": stage_list[0]["stage"] if stage_list else None,
            "llm": {
                "calls": len(llm_spans),
                "total_ms": round(llm_total_ms, 2),
                "prompt_tokens": tokens_in,
                "eval_tokens": tokens_out,
                "tokens_per_s": tok_per_s,
            },
            "degradations": self._degradations,
            "metrics": self._metrics,
            "artifacts": self._artifacts,
        }

    def finish(self) -> dict[str, Any]:
        data = self.summary()
        (self.run_dir / "latency.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        index_path = self.run_dir.parent / "latency_index.jsonl"
        line = {
            "run_id": self.run_id,
            "wall_ms": data["wall_ms"],
            "bottleneck": data["bottleneck"],
            "llm_calls": data["llm"]["calls"],
            "llm_tokens_out": data["llm"]["eval_tokens"],
            "stages": {s["stage"]: s["total_ms"] for s in data["stages"]},
            "degraded": len(self._degradations) > 0,
        }
        with self._lock:
            with index_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return data


def aggregate_stats(runs_dir: Path, last_n: int = 50) -> dict[str, Any]:
    """跨 run 的延时统计（p50 / p95），用于判断性能是否可控。"""
    index_path = Path(runs_dir) / "latency_index.jsonl"
    if not index_path.exists():
        return {"runs": 0, "stages": {}}
    rows: list[dict[str, Any]] = []
    with index_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    rows = rows[-last_n:]
    per_stage: dict[str, list[float]] = {}
    for row in rows:
        for stage, ms in (row.get("stages") or {}).items():
            per_stage.setdefault(stage, []).append(float(ms))

    def pct(values: list[float], p: float) -> float:
        if not values:
            return 0.0
        values = sorted(values)
        idx = min(len(values) - 1, int(round((len(values) - 1) * p)))
        return round(values[idx], 2)

    stats = {
        stage: {
            "runs": len(vals),
            "p50_ms": pct(vals, 0.5),
            "p95_ms": pct(vals, 0.95),
            "max_ms": round(max(vals), 2),
        }
        for stage, vals in per_stage.items()
    }
    return {"runs": len(rows), "stages": stats}


def read_trace(run_dir: Path) -> list[dict[str, Any]]:
    path = Path(run_dir) / "trace.jsonl"
    if not path.exists():
        return []
    out = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return out
