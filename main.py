"""命令行入口：run / serve / stats / trace。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from aicut import understand
from aicut.config import load_config
from aicut.llm import LLMClient
from aicut.pipeline import run_pipeline
from aicut.tracing import Tracer, aggregate_stats, read_trace


def _fmt_ms(ms: float) -> str:
    if ms >= 1000:
        return f"{ms / 1000:.1f}s"
    return f"{ms:.0f}ms"


def print_latency(latency: dict) -> None:
    print("\n=== 延时总览 ===")
    print(f"run_id      : {latency['run_id']}")
    print(f"总墙钟耗时  : {_fmt_ms(latency['wall_ms'])}")
    print(f"已埋点耗时  : {_fmt_ms(latency['traced_top_ms'])}")
    print(f"未埋点耗时  : {_fmt_ms(latency['untraced_ms'])}")
    print(f"瓶颈环节    : {latency['bottleneck']}")
    header = f"{'环节':<18}{'调用':>6}{'总耗时':>12}{'占比':>9}{'最大单次':>12}{'预算':>10}{'超预算':>8}"
    print("\n" + header)
    print("-" * len(header))
    for s in latency["stages"]:
        budget = _fmt_ms(s["budget_ms"]) if s.get("budget_ms") else "-"
        print(
            f"{s['stage']:<18}{s['calls']:>6}{_fmt_ms(s['total_ms']):>12}"
            f"{s['share'] * 100:>8.1f}%{_fmt_ms(s['max_ms']):>12}{budget:>10}{s['over_budget']:>8}"
        )
    llm = latency["llm"]
    print(
        f"\nLLM: 调用 {llm['calls']} 次，输出 {llm['eval_tokens']} tokens，"
        f"吞吐 {llm['tokens_per_s']} tok/s，累计 {_fmt_ms(llm['total_ms'])}"
    )
    if latency["degradations"]:
        print("\n降级记录：")
        for d in latency["degradations"]:
            print(f"  - [{d['stage']}] {d['reason']}")


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config()
    try:
        result = run_pipeline(
            url=args.url,
            instruction=args.instruction,
            cfg=cfg,
            target_s=args.duration,
            ratio=args.ratio,
            must_include=args.must or [],
            run_id=args.run_id,
            do_edit=not args.no_edit,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"任务失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if result.get("output_video"):
            print(f"成片路径: {result['output_video']}")
            print(f"成片时长: {result['actual_duration']}s，时间轴片段 {result['timeline_items']} 个")
        print(f"运行目录: {result['run_dir']}")
        print(f"分段数: {result['segments']}")
        print(f"分段清单: {result['segments_path']}")
        print(f"分段理解: {result['descriptions_path']}")
        print_latency(result["latency"])
        print(f"\n完整追溯: {Path(result['run_dir']) / 'trace.jsonl'}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("aicut.api:app", host=args.host, port=args.port, reload=False)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    cfg = load_config()
    data = aggregate_stats(cfg.runs_dir, args.last)
    if data["runs"] == 0:
        print("暂无历史运行记录")
        return 0
    print(f"最近 {data['runs']} 次运行：")
    header = f"{'环节':<18}{'样本':>6}{'p50':>10}{'p95':>10}{'最大':>10}"
    print(header)
    print("-" * len(header))
    for stage, s in sorted(data["stages"].items(), key=lambda x: -x[1]["p95_ms"]):
        print(f"{stage:<18}{s['runs']:>6}{_fmt_ms(s['p50_ms']):>10}{_fmt_ms(s['p95_ms']):>10}{_fmt_ms(s['max_ms']):>10}")
    return 0


def cmd_trace(args: argparse.Namespace) -> int:
    cfg = load_config()
    spans = read_trace(cfg.runs_dir / args.run_id)
    if not spans:
        print("没有找到 trace")
        return 1
    for sp in spans:
        indent = "  " if sp.get("parent_span_id") else ""
        dur = _fmt_ms(sp["duration_ms"]) if sp.get("duration_ms") is not None else "-"
        flag = " [超预算]" if sp.get("over_budget") else ""
        print(f"{indent}{sp['stage']:<18}{sp['name']:<28}{dur:>10} {sp['status']}{flag}")
        if sp.get("error"):
            print(f"{indent}  ! {sp['error']}")
    return 0


def cmd_repair(args: argparse.Namespace) -> int:
    """只重写覆盖率不达标的分段描述，不重跑 ASR 与分段。"""
    cfg = load_config()
    run_dir = cfg.runs_dir / args.run_id
    seg_file = run_dir / "segments.json"
    desc_file = run_dir / "descriptions.json"
    if not seg_file.exists() or not desc_file.exists():
        print(f"缺少产物：{run_dir}", file=sys.stderr)
        return 1
    segments = json.loads(seg_file.read_text(encoding="utf-8"))["segments"]
    original = json.loads(desc_file.read_text(encoding="utf-8"))

    backup = run_dir / "descriptions.before_repair.json"
    if not backup.exists():
        backup.write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8")

    tracer = Tracer(f"{args.run_id}_repair", run_dir / "repair")
    llm = LLMClient(cfg.llm, tracer)
    updated, stats = understand.repair_descriptions(
        segments, original, cfg, llm, tracer, args.threshold
    )
    desc_file.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    latency = tracer.finish()

    print(f"待修复分段：{stats['targets']}（阈值 {stats['threshold']}）")
    print(f"模型修好：{stats['llm_fixed']}，规则兜底：{stats['rule_fixed']}，仍未修复：{stats['unfixed']}")
    print(f"修复耗时：{latency['wall_ms'] / 1000:.1f}s")
    repaired = set(stats.get("repaired_ids", []))
    for d in updated:
        if d["segment_id"] in repaired:
            print(f"  {d['segment_id']} cov={d['coverage']} [{d.get('repaired')}] {d['summary']}")
    print(f"\n已写回: {desc_file}\n原文件备份: {backup}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aicut", description="AI 智能混剪")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="跑一次完整混剪")
    p_run.add_argument("--url", required=True, help="远程视频直链")
    p_run.add_argument("--instruction", default="", help="用户剪辑意图")
    p_run.add_argument("--duration", type=float, default=None, help="目标时长（秒）")
    p_run.add_argument("--ratio", default="9:16")
    p_run.add_argument("--must", nargs="*", default=[], help="必须出现的内容")
    p_run.add_argument("--run-id", default=None)
    p_run.add_argument("--no-edit", action="store_true", help="只做拉取+分段+理解，不生成成片")
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_serve = sub.add_parser("serve", help="启动 HTTP 服务")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=cmd_serve)

    p_stats = sub.add_parser("stats", help="跨运行延时统计")
    p_stats.add_argument("--last", type=int, default=50)
    p_stats.set_defaults(func=cmd_stats)

    p_trace = sub.add_parser("trace", help="查看某次运行的完整链路")
    p_trace.add_argument("--run-id", required=True)
    p_trace.set_defaults(func=cmd_trace)

    p_repair = sub.add_parser("repair", help="只修复覆盖率不达标的分段描述")
    p_repair.add_argument("--run-id", required=True)
    p_repair.add_argument("--threshold", type=float, default=understand.COVERAGE_TARGET)
    p_repair.set_defaults(func=cmd_repair)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
