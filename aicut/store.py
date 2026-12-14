"""SQLite 存储层：与 Flutter 客户端 `app/lib/data/database.dart` 共用同一份库与表结构。

库文件：`<工程根>/work/mixcut.db`
- 后端用 `cfg.work_dir` 解析（默认 `<工程根>/work`）
- 客户端解析到工程根后同样使用 `work/mixcut.db`
两边都开 WAL，读写通过短连接 + 进程内锁避免互锁。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

# 与客户端 kStages 完全一致：key → (中文名, 预算秒)
STAGE_META: dict[str, tuple[str, int]] = {
    "llm_probe": ("模型探活", 60),
    "download": ("素材接入", 900),
    "probe": ("视频探测", 60),
    "audio": ("音频解析", 300),
    "scene": ("镜头切分", 300),
    "asr": ("语音识别", 2400),
    "segment": ("语义分段", 120),
    "describe": ("分段理解", 1800),
    "outline": ("叙事主线", 240),
    "timeline": ("召回与时间轴", 300),
    "render": ("成片合成", 2400),
}
STAGE_KEYS = list(STAGE_META.keys())

# 统计表里的阶段 → 中文标签（与客户端 stats 表一致）
STAGE_LABELS = {
    "describe": "分段理解",
    "describe_batch": "理解批处理",
    "asr": "语音识别",
    "render_clip": "单段裁切",
    "render_assemble": "成片装配",
    "download": "素材接入",
    "timeline": "时间轴",
    "outline": "叙事主线",
    "scene": "镜头切分",
    "segment": "语义分段",
}

# 配置项默认值：与客户端 seed.dart 的 33 项一致（库为空时由后端补齐）
DEFAULT_CONFIG: list[dict[str, Any]] = [
    {"key": "LLM_ENABLED", "group_name": "大模型 · LLMConfig", "label": "启用大模型", "env": "LLM_*", "type": "bool", "value": "true", "descr": "关闭后全链路走规则兜底", "sort": 1},
    {"key": "LLM_HOST", "group_name": "大模型 · LLMConfig", "label": "Ollama 地址", "env": "LLM_*", "type": "text", "value": "http://127.0.0.1:11434", "descr": "", "sort": 2},
    {"key": "LLM_MODEL", "group_name": "大模型 · LLMConfig", "label": "描述模型", "env": "LLM_*", "type": "text", "value": "qwen2.5:3b", "descr": "分段理解用快模型", "sort": 3},
    {"key": "LLM_MODEL_OUTLINE", "group_name": "大模型 · LLMConfig", "label": "主线模型", "env": "LLM_*", "type": "text", "value": "qwen2.5:7b", "descr": "叙事主线用强模型", "sort": 4},
    {"key": "LLM_DESCRIBE_WORKERS", "group_name": "大模型 · LLMConfig", "label": "描述并发", "env": "LLM_*", "type": "text", "value": "2", "descr": "与 Ollama 槽位对齐", "sort": 5},
    {"key": "LLM_NUM_CTX", "group_name": "大模型 · LLMConfig", "label": "上下文长度", "env": "LLM_*", "type": "text", "value": "4096", "descr": "显存预算关键", "sort": 6},
    {"key": "LLM_NUM_PREDICT", "group_name": "大模型 · LLMConfig", "label": "最大输出 token", "env": "LLM_*", "type": "text", "value": "1200", "descr": "", "sort": 7},
    {"key": "LLM_TEMPERATURE", "group_name": "大模型 · LLMConfig", "label": "采样温度", "env": "LLM_*", "type": "text", "value": "0.2", "descr": "", "sort": 8},
    {"key": "LLM_KEEP_ALIVE", "group_name": "大模型 · LLMConfig", "label": "驻留时间", "env": "LLM_*", "type": "text", "value": "30m", "descr": "", "sort": 9},
    {"key": "LLM_TRUST_ENV_PROXY", "group_name": "大模型 · LLMConfig", "label": "走系统代理", "env": "LLM_*", "type": "bool", "value": "false", "descr": "本机必须 false", "sort": 10},
    {"key": "LLM_MAX_RETRIES", "group_name": "大模型 · LLMConfig", "label": "重试次数", "env": "LLM_*", "type": "text", "value": "1", "descr": "", "sort": 11},
    {"key": "LLM_TIMEOUT", "group_name": "大模型 · LLMConfig", "label": "单次超时 (s)", "env": "LLM_*", "type": "text", "value": "180", "descr": "", "sort": 12},
    {"key": "ASR_MODEL_SIZE", "group_name": "语音识别 · ASRConfig", "label": "模型规格", "env": "ASR_*", "type": "text", "value": "small", "descr": "", "sort": 20},
    {"key": "ASR_DEVICE", "group_name": "语音识别 · ASRConfig", "label": "设备", "env": "ASR_*", "type": "text", "value": "auto", "descr": "", "sort": 21},
    {"key": "ASR_COMPUTE_TYPE", "group_name": "语音识别 · ASRConfig", "label": "计算精度", "env": "ASR_*", "type": "text", "value": "auto", "descr": "", "sort": 22},
    {"key": "ASR_LANGUAGE", "group_name": "语音识别 · ASRConfig", "label": "语种", "env": "ASR_*", "type": "text", "value": "auto", "descr": "三窗口投票", "sort": 23},
    {"key": "ASR_BEAM_SIZE", "group_name": "语音识别 · ASRConfig", "label": "Beam 宽度", "env": "ASR_*", "type": "text", "value": "5", "descr": "", "sort": 24},
    {"key": "ASR_VAD_FILTER", "group_name": "语音识别 · ASRConfig", "label": "VAD 过滤", "env": "ASR_*", "type": "bool", "value": "true", "descr": "", "sort": 25},
    {"key": "SEGMENT_MIN_SEGMENT_S", "group_name": "语义分段 · SegmentConfig", "label": "最小段长 (s)", "env": "SEGMENT_*", "type": "text", "value": "8", "descr": "", "sort": 30},
    {"key": "SEGMENT_MAX_SEGMENT_S", "group_name": "语义分段 · SegmentConfig", "label": "最大段长 (s)", "env": "SEGMENT_*", "type": "text", "value": "90", "descr": "", "sort": 31},
    {"key": "SEGMENT_MIN_SENTENCES", "group_name": "语义分段 · SegmentConfig", "label": "最少句数", "env": "SEGMENT_*", "type": "text", "value": "3", "descr": "", "sort": 32},
    {"key": "SEGMENT_LAM_DISPERSION", "group_name": "语义分段 · SegmentConfig", "label": "发散惩罚 λ", "env": "SEGMENT_*", "type": "text", "value": "0.55", "descr": "", "sort": 33},
    {"key": "SEGMENT_FORCE_BOUNDARY", "group_name": "语义分段 · SegmentConfig", "label": "强制边界分", "env": "SEGMENT_*", "type": "text", "value": "0.82", "descr": "", "sort": 34},
    {"key": "RENDER_TARGET_DURATION_S", "group_name": "剪辑 / 渲染", "label": "默认目标时长 (s)", "env": "RENDER_*", "type": "text", "value": "45", "descr": "", "sort": 40},
    {"key": "RENDER_CANDIDATES_PER_BEAT", "group_name": "剪辑 / 渲染", "label": "每 beat 召回数", "env": "RENDER_*", "type": "text", "value": "8", "descr": "", "sort": 41},
    {"key": "RENDER_MAX_BLOCKS_TOTAL", "group_name": "剪辑 / 渲染", "label": "时间轴最大片段", "env": "RENDER_*", "type": "text", "value": "40", "descr": "", "sort": 42},
    {"key": "RENDER_SAME_SOURCE_STREAK_S", "group_name": "剪辑 / 渲染", "label": "同源连续上限 (s)", "env": "RENDER_*", "type": "text", "value": "12", "descr": "", "sort": 43},
    {"key": "RENDER_FPS", "group_name": "剪辑 / 渲染", "label": "帧率", "env": "RENDER_*", "type": "text", "value": "30", "descr": "", "sort": 44},
    {"key": "RENDER_CRF", "group_name": "剪辑 / 渲染", "label": "CRF", "env": "RENDER_*", "type": "text", "value": "20", "descr": "", "sort": 45},
    {"key": "RENDER_PRESET", "group_name": "剪辑 / 渲染", "label": "预设", "env": "RENDER_*", "type": "text", "value": "veryfast", "descr": "", "sort": 46},
    {"key": "RENDER_LOUDNESS_LUFS", "group_name": "剪辑 / 渲染", "label": "响度 (LUFS)", "env": "RENDER_*", "type": "text", "value": "-14", "descr": "", "sort": 47},
    {"key": "RENDER_HANDLE_MS", "group_name": "剪辑 / 渲染", "label": "片段余量 (ms)", "env": "RENDER_*", "type": "text", "value": "150", "descr": "", "sort": 48},
    {"key": "RENDER_SIZE", "group_name": "剪辑 / 渲染", "label": "分辨率", "env": "RENDER_*", "type": "text", "value": "1080×1920", "descr": "竖屏默认", "sort": 49},
    {"key": "RENDER_ENCODER", "group_name": "剪辑 / 渲染", "label": "视频编码器", "env": "RENDER_*", "type": "text", "value": "auto", "descr": "auto / libx264 / h264_nvenc", "sort": 50},
    {"key": "RENDER_NVENC_PRESET", "group_name": "剪辑 / 渲染", "label": "NVENC 预设", "env": "RENDER_*", "type": "text", "value": "p4", "descr": "p1(最快) - p7(最慢)", "sort": 51},
    {"key": "RENDER_NVENC_CQ", "group_name": "剪辑 / 渲染", "label": "NVENC CQ", "env": "RENDER_*", "type": "text", "value": "20", "descr": "越小画质越高", "sort": 52},
    {"key": "RENDER_CLIP_WORKERS", "group_name": "剪辑 / 渲染", "label": "切片并行度", "env": "RENDER_*", "type": "text", "value": "4", "descr": "1 = 串行", "sort": 53},
    {"key": "RENDER_FAST_CUTS", "group_name": "剪辑 / 渲染", "label": "快速拼接", "env": "RENDER_*", "type": "bool", "value": "false", "descr": "全部硬切 + concat 直拷（无转场）", "sort": 54},
    {"key": "RENDER_PARALLEL_AV", "group_name": "剪辑 / 渲染", "label": "音视频并行拼接", "env": "RENDER_*", "type": "bool", "value": "true", "descr": "视频/音频分轨并行后封装", "sort": 55},
    {"key": "RENDER_SCALE_MODE", "group_name": "剪辑 / 渲染", "label": "缩放模式", "env": "RENDER_*", "type": "text", "value": "pad", "descr": "pad 补黑边 / fill 裁剪铺满", "sort": 56},
    {"key": "VIS_MIN", "group_name": "视觉分段 · VisionConfig", "label": "视觉最小段长 (s)", "env": "VISION_*", "type": "text", "value": "3", "descr": "无音轨素材生效", "sort": 60},
    {"key": "VIS_MAX", "group_name": "视觉分段 · VisionConfig", "label": "视觉最大段长 (s)", "env": "VISION_*", "type": "text", "value": "15", "descr": "画面信息密度高，段长更短", "sort": 61},
    {"key": "VIS_MIN_UNITS", "group_name": "视觉分段 · VisionConfig", "label": "最少镜头数", "env": "VISION_*", "type": "text", "value": "2", "descr": "", "sort": 62},
    {"key": "VIS_SAMPLE_FPS", "group_name": "视觉分段 · VisionConfig", "label": "采样帧率", "env": "VISION_*", "type": "text", "value": "2", "descr": "画面变化分析用", "sort": 63},
    {"key": "VIS_OCR", "group_name": "视觉分段 · VisionConfig", "label": "启用画面文字识别", "env": "VISION_*", "type": "bool", "value": "true", "descr": "无音轨时的主要语义来源", "sort": 64},
    {"key": "VIS_OCR_MAX_UNITS", "group_name": "视觉分段 · VisionConfig", "label": "OCR 镜头上限", "env": "VISION_*", "type": "text", "value": "120", "descr": "超过则只保留画面统计", "sort": 65},
    {"key": "VIS_VLM", "group_name": "视觉分段 · VisionConfig", "label": "启用视觉大模型", "env": "VISION_*", "type": "bool", "value": "true", "descr": "无音轨时用 qwen2.5vl 单帧描述画面", "sort": 66},
    {"key": "VIS_VLM_MODEL", "group_name": "视觉分段 · VisionConfig", "label": "视觉模型名", "env": "VISION_*", "type": "text", "value": "qwen2.5vl:3b", "descr": "本地缺失时自动退回规则描述", "sort": 67},
    {"key": "VIS_VLM_FRAMES", "group_name": "视觉分段 · VisionConfig", "label": "每段抽帧数", "env": "VISION_*", "type": "text", "value": "2", "descr": "逐帧调用，1 帧约 3.5s", "sort": 68},
    {"key": "VIS_VLM_MAX_SEGMENTS", "group_name": "视觉分段 · VisionConfig", "label": "视觉模型段数上限", "env": "VISION_*", "type": "text", "value": "40", "descr": "超出部分走规则描述", "sort": 69},
]

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS sources(
        id TEXT PRIMARY KEY, name TEXT, path TEXT, type TEXT,
        duration_s REAL, dur_label TEXT, res TEXT, fps TEXT, size_label TEXT,
        audio TEXT, lang TEXT, status TEXT, shots INTEGER, segments_total INTEGER,
        avg_seg REAL, asr_words INTEGER, asr_blocks INTEGER, asr_rtf REAL,
        note TEXT, created_at TEXT, analysis_run_id TEXT)""",
    """CREATE TABLE IF NOT EXISTS segments(
        id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, idx INTEGER,
        time_label TEXT, dur REAL, title TEXT, summary TEXT, coverage REAL,
        roles TEXT, signals TEXT, rating INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, source TEXT, source_type TEXT, instruction TEXT,
        status TEXT, target TEXT, target_duration_s INTEGER, ratio TEXT,
        created_at TEXT, end_to_end REAL, degradations INTEGER, current_stage INTEGER,
        no_edit INTEGER, narration INTEGER, meta TEXT, output TEXT,
        timeline_total REAL, descriptions TEXT, timeline TEXT, trace TEXT)""",
    """CREATE TABLE IF NOT EXISTS stages(
        job_id TEXT, stage_key TEXT, status TEXT, dur REAL,
        PRIMARY KEY(job_id, stage_key))""",
    """CREATE TABLE IF NOT EXISTS artifacts(
        job_id TEXT, name TEXT, descr TEXT, is_output INTEGER,
        PRIMARY KEY(job_id, name))""",
    """CREATE TABLE IF NOT EXISTS config_entries(
        key TEXT PRIMARY KEY, group_name TEXT, label TEXT, env TEXT,
        type TEXT, value TEXT, descr TEXT, sort INTEGER)""",
    """CREATE TABLE IF NOT EXISTS stats(
        stage TEXT PRIMARY KEY, label TEXT, p50 REAL, p95 REAL, max REAL)""",
    "CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)",
]

JOB_COLUMNS = [
    "id", "source", "source_type", "instruction", "status", "target",
    "target_duration_s", "ratio", "created_at", "end_to_end", "degradations",
    "current_stage", "no_edit", "narration", "meta", "output",
    "timeline_total", "descriptions", "timeline", "trace",
]
JOB_JSON = ("meta", "output", "descriptions", "timeline", "trace")

SOURCE_COLUMNS = [
    "id", "name", "path", "type", "duration_s", "dur_label", "res", "fps",
    "size_label", "audio", "lang", "status", "shots", "segments_total",
    "avg_seg", "asr_words", "asr_blocks", "asr_rtf", "note", "created_at",
    "analysis_run_id",
]


def now_label() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _dump(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return 1 if value else 0
    return value


def _load(value: Any, fallback: Any) -> Any:
    if value is None or value == "" or value == "null":
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _decode_job(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["meta"] = _load(data.get("meta"), {})
    data["output"] = _load(data.get("output"), None)
    data["descriptions"] = _load(data.get("descriptions"), [])
    data["timeline"] = _load(data.get("timeline"), [])
    data["trace"] = _load(data.get("trace"), [])
    data["no_edit"] = bool(data.get("no_edit") or 0)
    data["narration"] = bool(data.get("narration") or 0)
    return data


def _decode_segment(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data.pop("id", None)
    data["time"] = data.pop("time_label", "")
    data["roles"] = _load(data.get("roles"), [])
    data["signals"] = _load(data.get("signals"), {})
    return data


def _decode_config(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["group"] = data.pop("group_name", "")
    data["desc"] = data.pop("descr", "") or ""
    return data


class Store:
    """短连接 + 进程内写锁：FastAPI 的多线程与单线程执行器都可安全调用。"""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init(self) -> None:
        with self._lock, self._connect() as conn:
            for ddl in SCHEMA:
                conn.execute(ddl)
            self._migrate(conn)
        self.seed_defaults()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """给老库补新增字段：分段人工评分、素材的分析产物指针都是后加的。"""
        cols = {row[1] for row in conn.execute("PRAGMA table_info(segments)")}
        if "rating" not in cols:
            conn.execute("ALTER TABLE segments ADD COLUMN rating INTEGER DEFAULT 0")
        src_cols = {row[1] for row in conn.execute("PRAGMA table_info(sources)")}
        if "analysis_run_id" not in src_cols:
            conn.execute("ALTER TABLE sources ADD COLUMN analysis_run_id TEXT")

    def seed_defaults(self) -> None:
        """补齐默认配置行；已存在的 key 原样保留（客户端可能已改过值）。"""
        with self._lock, self._connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO config_entries"
                "(key, group_name, label, env, type, value, descr, sort)"
                " VALUES(:key, :group_name, :label, :env, :type, :value, :descr, :sort)",
                DEFAULT_CONFIG,
            )

    # ── sources ──────────────────────────────────────────────
    def sources(self, type_: Optional[str] = None, status: Optional[str] = None,
                limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        sql = "SELECT * FROM sources"
        where, args = [], []
        if type_:
            where.append("type = ?")
            args.append(type_)
        if status:
            where.append("status = ?")
            args.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    def source_get(self, source_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            return dict(row) if row else None

    def source_by_path(self, path: str) -> Optional[dict[str, Any]]:
        """按素材地址找已入库记录，供跑完流水线后回写分段。"""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sources WHERE path = ? LIMIT 1", (path,)).fetchone()
            return dict(row) if row else None

    def source_upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = {c: _dump(data.get(c)) for c in SOURCE_COLUMNS}
        payload["segments_total"] = int(payload.get("segments_total") or 0)
        cols = ", ".join(SOURCE_COLUMNS)
        marks = ", ".join(f":{c}" for c in SOURCE_COLUMNS)
        with self._lock, self._connect() as conn:
            conn.execute(f"INSERT OR REPLACE INTO sources({cols}) VALUES({marks})", payload)
        return self.source_get(payload["id"]) or payload

    def source_patch(self, source_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = [c for c in SOURCE_COLUMNS if c != "id" and c in fields]
        if not allowed:
            return self.source_get(source_id)
        sets = ", ".join(f"{c} = ?" for c in allowed)
        args = [_dump(fields[c]) for c in allowed] + [source_id]
        with self._lock, self._connect() as conn:
            cur = conn.execute(f"UPDATE sources SET {sets} WHERE id = ?", args)
            if cur.rowcount == 0:
                return None
        return self.source_get(source_id)

    def source_delete(self, source_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
            conn.execute("DELETE FROM segments WHERE source_id = ?", (source_id,))
            return cur.rowcount > 0

    # ── segments ─────────────────────────────────────────────
    def segments(self, source_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE source_id = ? ORDER BY idx", (source_id,)
            ).fetchall()
            return [_decode_segment(r) for r in rows]

    def segments_replace(self, source_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for i, item in enumerate(items):
            rows.append((
                source_id,
                int(item.get("idx", i)),
                item.get("time") or item.get("time_label") or "",
                float(item.get("dur") or 0),
                item.get("title") or "",
                item.get("summary") or "",
                float(item.get("coverage") or 0),
                _dump(item.get("roles") or []),
                _dump(item.get("signals") or {}),
                int(item.get("rating") or 0),
            ))
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM segments WHERE source_id = ?", (source_id,))
            conn.executemany(
                "INSERT INTO segments(source_id, idx, time_label, dur, title, summary,"
                " coverage, roles, signals, rating) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return self.segments(source_id)

    def segment_upsert(self, source_id: str, idx: int, item: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM segments WHERE source_id = ? AND idx = ?", (source_id, idx)
            )
            conn.execute(
                "INSERT INTO segments(source_id, idx, time_label, dur, title, summary,"
                " coverage, roles, signals, rating) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    source_id, idx,
                    item.get("time") or item.get("time_label") or "",
                    float(item.get("dur") or 0),
                    item.get("title") or "",
                    item.get("summary") or "",
                    float(item.get("coverage") or 0),
                    _dump(item.get("roles") or []),
                    _dump(item.get("signals") or {}),
                    int(item.get("rating") or 0),
                ),
            )
        found = [s for s in self.segments(source_id) if s["idx"] == idx]
        return found[0] if found else {}

    def segment_patch(self, source_id: str, idx: int, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        mapping = {
            "time": "time_label", "time_label": "time_label", "dur": "dur",
            "title": "title", "summary": "summary", "coverage": "coverage",
            "roles": "roles", "signals": "signals", "rating": "rating",
        }
        sets, args = [], []
        for key, value in fields.items():
            col = mapping.get(key)
            if not col:
                continue
            sets.append(f"{col} = ?")
            args.append(_dump(value))
        if not sets:
            return None
        args += [source_id, idx]
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                f"UPDATE segments SET {', '.join(sets)} WHERE source_id = ? AND idx = ?", args
            )
            if cur.rowcount == 0:
                return None
        found = [s for s in self.segments(source_id) if s["idx"] == idx]
        return found[0] if found else None

    def segment_delete(self, source_id: str, idx: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM segments WHERE source_id = ? AND idx = ?", (source_id, idx)
            )
            return cur.rowcount > 0

    # ── jobs ─────────────────────────────────────────────────
    def jobs(self, status: Optional[str] = None, q: Optional[str] = None,
             limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        sql = "SELECT * FROM jobs"
        where, args = [], []
        if status:
            where.append("status = ?")
            args.append(status)
        if q:
            where.append("(id LIKE ? OR source LIKE ? OR instruction LIKE ?)")
            like = f"%{q}%"
            args += [like, like, like]
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        with self._connect() as conn:
            return [_decode_job(r) for r in conn.execute(sql, args)]

    def job_get(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return _decode_job(row) if row else None

    def job_upsert(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = {c: _dump(data.get(c)) for c in JOB_COLUMNS}
        payload["target_duration_s"] = int(payload.get("target_duration_s") or 0)
        payload["degradations"] = int(payload.get("degradations") or 0)
        payload["current_stage"] = int(payload.get("current_stage") or 0)
        payload["timeline_total"] = float(payload.get("timeline_total") or 0)
        cols = ", ".join(JOB_COLUMNS)
        marks = ", ".join(f":{c}" for c in JOB_COLUMNS)
        with self._lock, self._connect() as conn:
            conn.execute(f"INSERT OR REPLACE INTO jobs({cols}) VALUES({marks})", payload)
        return self.job_get(payload["id"]) or payload

    def job_patch(self, job_id: str, fields: dict[str, Any]) -> Optional[dict[str, Any]]:
        allowed = [c for c in JOB_COLUMNS if c != "id" and c in fields]
        if not allowed:
            return self.job_get(job_id)
        sets = ", ".join(f"{c} = ?" for c in allowed)
        args = [_dump(fields[c]) for c in allowed] + [job_id]
        with self._lock, self._connect() as conn:
            cur = conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", args)
            if cur.rowcount == 0:
                return None
        return self.job_get(job_id)

    def job_delete(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.execute("DELETE FROM stages WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM artifacts WHERE job_id = ?", (job_id,))
            return cur.rowcount > 0

    # ── stages ───────────────────────────────────────────────
    def stages(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT stage_key, status, dur FROM stages WHERE job_id = ?", (job_id,)
            ).fetchall()
        by_key = {r["stage_key"]: dict(r) for r in rows}
        out = []
        for key in STAGE_KEYS:
            item = by_key.get(key) or {"stage_key": key, "status": "pend", "dur": None}
            out.append(item)
        return out

    def stages_replace(self, job_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for item in items:
            key = item.get("stage_key") or item.get("key")
            if key not in STAGE_META:
                continue
            rows.append((job_id, key, item.get("status") or "pend", item.get("dur")))
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM stages WHERE job_id = ?", (job_id,))
            conn.executemany(
                "INSERT OR REPLACE INTO stages(job_id, stage_key, status, dur)"
                " VALUES(?, ?, ?, ?)", rows
            )
        return self.stages(job_id)

    def stage_set(self, job_id: str, stage_key: str, status: str,
                  dur: Optional[float] = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO stages(job_id, stage_key, status, dur)"
                " VALUES(?, ?, ?, ?)", (job_id, stage_key, status, dur)
            )

    def stages_advance(self, job_id: str, stage_key: str) -> None:
        """把当前阶段之前仍为 pend/run 的阶段标记 done，当前阶段置 run。"""
        if stage_key not in STAGE_META:
            return
        idx = STAGE_KEYS.index(stage_key)
        current = {s["stage_key"]: s for s in self.stages(job_id)}
        with self._lock, self._connect() as conn:
            for key in STAGE_KEYS[:idx]:
                if current.get(key, {}).get("status") in {"pend", "run"}:
                    conn.execute(
                        "INSERT OR REPLACE INTO stages(job_id, stage_key, status, dur)"
                        " VALUES(?, ?, 'done', ?)",
                        (job_id, key, current.get(key, {}).get("dur")),
                    )
            conn.execute(
                "INSERT OR REPLACE INTO stages(job_id, stage_key, status, dur)"
                " VALUES(?, ?, 'run', NULL)", (job_id, stage_key)
            )

    # ── artifacts ────────────────────────────────────────────
    def artifacts(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name, descr, is_output FROM artifacts WHERE job_id = ?", (job_id,)
            ).fetchall()
        return [
            {"name": r["name"], "desc": r["descr"] or "", "is_output": bool(r["is_output"])}
            for r in rows
        ]

    def artifact_upsert(self, job_id: str, item: dict[str, Any]) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO artifacts(job_id, name, descr, is_output)"
                " VALUES(?, ?, ?, ?)",
                (job_id, item["name"], item.get("desc", ""), 1 if item.get("is_output") else 0),
            )
        return self.artifacts(job_id)

    def artifacts_replace(self, job_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM artifacts WHERE job_id = ?", (job_id,))
            conn.executemany(
                "INSERT OR REPLACE INTO artifacts(job_id, name, descr, is_output)"
                " VALUES(?, ?, ?, ?)",
                [
                    (job_id, i["name"], i.get("desc", ""), 1 if i.get("is_output") else 0)
                    for i in items
                ],
            )
        return self.artifacts(job_id)

    # ── config ───────────────────────────────────────────────
    def config(self, group: Optional[str] = None,
               prefix: Optional[str] = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM config_entries"
        where, args = [], []
        if group:
            where.append("group_name = ?")
            args.append(group)
        if prefix:
            where.append("key LIKE ?")
            args.append(f"{prefix}%")
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY sort"
        with self._connect() as conn:
            return [_decode_config(r) for r in conn.execute(sql, args)]

    def config_get(self, key: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM config_entries WHERE key = ?", (key,)).fetchone()
            return _decode_config(row) if row else None

    def config_patch(self, key: str, value: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE config_entries SET value = ? WHERE key = ?", (value, key)
            )
            if cur.rowcount == 0:
                return None
        return self.config_get(key)

    def config_upsert(self, key: str, value: str) -> dict[str, Any]:
        row = self.config_get(key) or {
            "key": key, "group": "自定义", "label": key, "env": "—",
            "type": "text", "desc": "", "sort": 999,
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO config_entries"
                "(key, group_name, label, env, type, value, descr, sort)"
                " VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (key, row["group"], row["label"], row["env"], row["type"],
                 value, row.get("desc", ""), row.get("sort", 999)),
            )
        return self.config_get(key) or row

    # ── settings ─────────────────────────────────────────────
    def settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}

    def setting_get(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else None

    def setting_put(self, key: str, value: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, value)
            )

    def setting_delete(self, key: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            return cur.rowcount > 0
