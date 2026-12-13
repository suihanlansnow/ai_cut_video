# 混剪台 · 后端 API 接口文档（SQLite 数据模型对应）

> 版本：v1 · 适用：`aicut/api.py`（FastAPI）+ `app/`（Flutter + SQLite）
> 本文把客户端 SQLite 的 8 张表映射为等价的 HTTP 资源接口：既标注**已经实现**的端点，也给出**待补齐**的规范，保证表结构与接口一一对应、可双向同步。

---

## 1. 总览

| 项目 | 说明 |
| --- | --- |
| 基址 | `http://127.0.0.1:8000`（客户端可在 `settings.api_base` 修改） |
| 启动 | `python main.py serve --host 127.0.0.1 --port 8000` |
| 编码 | UTF-8，`Content-Type: application/json` |
| 鉴权 | 无（仅监听本机回环地址） |
| 交互式文档 | 启动后访问 `/docs`（FastAPI 自带 Swagger） |
| 客户端超时 | health 3s、submit 8s、查询 4s |
| 数据落地 | 客户端与后端共用 `<工程根>/work/mixcut.db`（两端都开 WAL）；媒体产物仍在 `runs/{run_id}/` |
| 实现位置 | 端点：[aicut/api.py](../aicut/api.py)；SQLite 读写：[aicut/store.py](../aicut/store.py) |

### 1.1 表 → 资源映射

| SQLite 表 | 主键 | 资源路径 | 现状 |
| --- | --- | --- | --- |
| `sources` | `id` | `/sources` | 已实现（含级联删分段） |
| `segments` | `(source_id, idx)` | `/sources/{id}/segments` | 已实现 |
| `jobs` | `id` | `/jobs` | 已实现（SQLite 持久化） |
| `stages` | `(job_id, stage_key)` | `/jobs/{id}/stages` | 已实现（执行中实时推进） |
| `artifacts` | `(job_id, name)` | `/jobs/{id}/artifacts` | 已实现（运行结束按 `runs/` 落库） |
| `config_entries` | `key` | `/config` | 已实现（库为空时补齐 33 项默认值） |
| `stats` | `stage` | `/stats` | 已实现（`shape=client` 返回客户端形状） |
| `settings` | `key` | `/settings` | 已实现 |

### 1.2 命名与类型约定

- 字段名统一 **snake_case**，与 SQLite 列名一致，不做驼峰转换。
- 时长统一为**秒**（`double`），除非字段名显式带 `_ms`。
- 时间字符串：客户端库内为 `"YYYY-MM-DD HH:mm"`；后端 trace/latency 为 ISO8601（`2026-12-12T14:22:31.482+08:00`）。接口层两者都接受，返回客户端形状时按前者格式化。
- 布尔值：数据库用 `0/1`，接口用 `true/false`（`no_edit`、`narration`、`is_output`）。
- JSON 列（`meta`、`output`、`descriptions`、`timeline`、`trace`、`roles`、`signals`）：库内是字符串，**接口层必须展开为对象/数组**，客户端入库时再 `jsonEncode`。
- 列表接口返回数组；分页用 `limit` / `offset` 查询参数，默认 `limit=50`，上限 `200`。

### 1.3 枚举字典

| 枚举 | 取值 | 说明 |
| --- | --- | --- |
| `jobs.status` | `queued` / `running` / `completed` / `failed` | 后端内部另有 `success`，返回前需映射为 `completed` |
| `stages.status` | `pend` / `run` / `done` / `fail` / `skip` | 后端 `success→done`、`running→run`、`failed→fail`、`skipped→skip` |
| `sources.type` | `url` / `local` / `dvd` | 直链 / 本地文件 / DVD 分片 |
| `sources.status` | `parsed` / `pending` | 已解析 / 待跑流水线 |
| `config_entries.type` | `text` / `bool` | 布尔用 `"true"` / `"false"` 字符串存 |
| `timeline[].tone` | `accent` / `info` / `warn` / `success` | 时间轴色带 |
| `timeline[].roles` | `hook` / `观点` / `冲突` / `解释` / `案例` / `总结` | 分段角色 |

### 1.4 错误响应

| 状态码 | 场景 | 响应体 |
| --- | --- | --- |
| 200 / 201 | 成功 | 资源对象或数组 |
| 400 | 参数语义错误（如 `ratio` 非 `16:9`/`9:16`） | `{"detail": "ratio 仅支持 16:9 / 9:16"}` |
| 404 | 资源不存在 | `{"detail": "job 不存在"}` |
| 409 | 状态冲突（如对 `completed` 作业再次提交修复） | `{"detail": "作业已结束"}` |
| 422 | 请求体字段校验失败（FastAPI 默认） | `{"detail": [{...}]}` |
| 503 | 渲染器 / ffmpeg 不可用 | `{"detail": "ffmpeg 未找到"}` |

---

## 2. 健康检查

### `GET /health`

已实现。客户端每 12s 轮询，用于侧边栏三盏健康灯。

```json
{
  "status": "ok",
  "runs_dir": "H:\\project\\ai_cut_video\\runs",
  "db": "H:\\project\\ai_cut_video\\work\\mixcut.db",
  "llm": { "model": "qwen2.5:3b", "host": "http://127.0.0.1:11434" },
  "asr": { "model": "small" }
}
```

客户端判定规则：`llm.model` 非空 → Ollama 在线；`asr.model` 非空 → faster-whisper 在线；请求成功 → 作业服务在线（`apiOnline`）。

---

## 3. 素材（`sources`）

### 3.1 `GET /sources`

按 `created_at DESC` 返回素材列表。

| 查询参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `type` | string | — | 过滤 `url` / `local` / `dvd` |
| `status` | string | — | 过滤 `parsed` / `pending` |
| `limit` / `offset` | int | 50 / 0 | 分页 |

```json
[
  {
    "id": "src_ted_talk",
    "name": "ted_talk.mp4",
    "path": "downloads/ted_talk.mp4",
    "type": "local",
    "duration_s": 857.0,
    "dur_label": "14:17",
    "res": "1920×1080",
    "fps": "30",
    "size_label": "1.24GB",
    "audio": "48kHz 立体声",
    "lang": "en",
    "status": "parsed",
    "shots": 54,
    "segments_total": 54,
    "avg_seg": 15.9,
    "asr_words": 2401,
    "asr_blocks": 202,
    "asr_rtf": 0.119,
    "note": "展示代表性 10 / 54 段",
    "created_at": "2026-12-12 14:22"
  }
]
```

### 3.2 `GET /sources/{id}`

单个素材；不存在返回 404。响应体同上（对象）。

### 3.3 `POST /sources`

登记素材（本地路径、直链或 DVD 目录）。等效于客户端「上传素材」对话框的入库动作。

```json
{
  "name": "music_mv.mp4",
  "path": "downloads/music_mv.mp4",
  "type": "local"
}
```

规则：
- `id` 由服务端生成：`src_` + 毫秒时间戳（与客户端一致）。
- 新素材 `status="pending"`，`dur_label="待探测"`，`res="待探测"`，指标字段为 `null`。
- 探测完成后由流水线回填 `duration_s`、`res`、`fps`、`shots` 等字段（见 3.4）。

响应 `201`：返回完整素材对象。

### 3.4 `PATCH /sources/{id}`

部分更新，允许字段：`name`、`path`、`type`、`duration_s`、`dur_label`、`res`、`fps`、`size_label`、`audio`、`lang`、`status`、`shots`、`segments_total`、`avg_seg`、`asr_words`、`asr_blocks`、`asr_rtf`、`note`。

```json
{
  "status": "parsed",
  "shots": 24,
  "segments_total": 6,
  "avg_seg": 36.0
}
```

### 3.5 `DELETE /sources/{id}`

删除素材，**级联删除**该素材下所有 `segments`（对应客户端 `AppDb.deleteSource`）。响应 `204`。

---

## 4. 作业（`jobs` 及子资源）

### 4.1 `POST /jobs`

已实现（内存排队），本节起补充持久化字段。

请求体：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `url` / `source` | string | 是 | 直链或本地路径；两个字段等价，`url` 为旧名 |
| `instruction` | string | 否 | 剪辑意图，默认 `""` |
| `target_duration` | number | 否 | 目标时长秒；缺省取 `RENDER_TARGET_DURATION_S` |
| `ratio` | string | 否 | `16:9` / `9:16`，默认 `9:16` |
| `must_include` | string[] | 否 | 必含要点 |
| `no_edit` | bool | 否 | 仅「拉取 + 分段 + 理解」，不出成片 |
| `narration` | bool | 否 | 生成旁白（edge-tts） |
| `source_type` | string | 否 | 缺省按路径推断：`http*` → `url`，含 `.vob` → `dvd`，其余 `local` |

```json
{
  "url": "https://example.com/product-launch.mp4",
  "instruction": "讲清楚这个产品的卖点",
  "target_duration": 45,
  "ratio": "9:16",
  "must_include": ["价格", "续航"],
  "no_edit": false,
  "narration": false
}
```

响应 `200`（保持与现有实现兼容，客户端只读这两个字段）：

```json
{ "job_id": "run_20261213_164103_a1b2c3", "status": "queued" }
```

服务端同时落一行 `jobs`：

```json
{
  "id": "run_20261213_164103_a1b2c3",
  "source": "https://example.com/product-launch.mp4",
  "source_type": "url",
  "instruction": "讲清楚这个产品的卖点",
  "status": "queued",
  "target": "45s · 9:16",
  "target_duration_s": 45,
  "ratio": "9:16",
  "created_at": "2026-12-13 16:41",
  "end_to_end": null,
  "degradations": 0,
  "current_stage": 0,
  "no_edit": false,
  "narration": false,
  "meta": { "必含": "价格 / 续航" },
  "output": null,
  "timeline_total": 0,
  "descriptions": [],
  "timeline": [],
  "trace": []
}
```

约束：
- 后端执行器为**单线程**（一次运行会占满 GPU），重复提交不会并行执行，只排队。
- `ratio` 非法返回 400；`url` 为空返回 422。

### 4.2 `GET /jobs`

作业列表，按 `created_at DESC`。

| 查询参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `status` | string | — | `queued` / `running` / `completed` / `failed` |
| `q` | string | — | 在 `id` / `source` / `instruction` 上模糊匹配（对应客户端搜索框） |
| `limit` / `offset` | int | 50 / 0 | 分页 |

返回 `JobItem` 数组（结构见 4.3），列表可**省略** `descriptions` / `timeline` / `trace` 三个大字段，仅带 `stages` 与 `artifacts`；客户端列表页不消费这三个字段。

### 4.3 `GET /jobs/{id}`

已实现（当前返回内存态 + `latency`）。规范化后的响应应直接对应客户端 `JobItem.fromMap`：

```json
{
  "id": "run_20261212_ted_asr",
  "source": "本地 · ted_talk.mp4",
  "source_type": "local",
  "instruction": "提取核心观点，剪出 5 分钟精华",
  "status": "completed",
  "target": "仅分段+理解 · 16:9",
  "target_duration_s": 45,
  "ratio": "16:9",
  "created_at": "2026-12-12 14:22",
  "end_to_end": 215.33,
  "degradations": 0,
  "current_stage": 7,
  "no_edit": true,
  "narration": false,
  "meta": {
    "RTF": "0.119",
    "词数": "2401",
    "句块": "202",
    "分段": "54",
    "LLM 调用": "69",
    "吞吐": "46.9 tok/s",
    "覆盖率": "1.00"
  },
  "output": null,
  "timeline_total": 0,
  "stages": [
    { "stage_key": "llm_probe", "status": "done", "dur": 0.6 },
    { "stage_key": "download", "status": "done", "dur": 45.2 },
    { "stage_key": "asr", "status": "done", "dur": 101.98 }
  ],
  "artifacts": [
    { "name": "asr.json", "desc": "语种、词块（词级时间戳）", "is_output": false }
  ],
  "descriptions": [
    {
      "idx": 0,
      "time": "00:01–00:27",
      "summary": "作者第一次离家上大学时的心情与期待",
      "coverage": 1.0,
      "roles": ["观点"]
    }
  ],
  "timeline": [
    { "label": "片头", "start": 0, "dur": 22, "tone": "accent" }
  ],
  "trace": [
    { "name": "asr", "dur": 101.98, "budget": 2400, "over": false, "depth": 1 }
  ]
}
```

字段来源说明：

| 响应字段 | 来源 |
| --- | --- |
| `stages` | 11 个阶段按 `kStages` 顺序归一，缺失补 `{"status":"pend"}`；耗时优先取 `latency.json` 的 `stages[].total_ms / 1000` |
| `artifacts` | `manifest.json` 的 `artifacts[]`，`is_output` 仅 `output.mp4` 为 `true` |
| `descriptions` | `descriptions.json`，逐条含 `coverage` |
| `timeline` | `timeline.json` 的 `timeline[]` |
| `trace` | `trace.jsonl` 转换：`dur = duration_ms/1000`、`budget = budget_ms/1000`、`over = over_budget`、`depth` 由 `parent_span_id` 树深计算（根为 0） |
| `end_to_end` | `latency.json` 的 `wall_ms/1000` |
| `degradations` | `latency.json` 的 `degradations` 数组长度 |

### 4.4 `PATCH /jobs/{id}`

允许字段：`status`、`current_stage`、`end_to_end`、`degradations`、`meta`、`output`、`timeline_total`、`instruction`、`target`。

```json
{ "status": "running", "current_stage": 5, "meta": { "asr": "识别中…" } }
```

状态只允许单向流转：`queued → running → completed|failed`，回退返回 409。

### 4.5 `DELETE /jobs/{id}`

删除作业记录（不删 `runs/{run_id}` 产物）。响应 `204`。

### 4.6 阶段子资源

#### `GET /jobs/{id}/stages`

```json
[
  { "stage_key": "llm_probe", "status": "done", "dur": 0.6 },
  { "stage_key": "download", "status": "done", "dur": 45.2 },
  { "stage_key": "probe", "status": "done", "dur": 0.7 },
  { "stage_key": "audio", "status": "done", "dur": 1.9 },
  { "stage_key": "scene", "status": "done", "dur": 6.0 },
  { "stage_key": "asr", "status": "run", "dur": null },
  { "stage_key": "segment", "status": "pend", "dur": null },
  { "stage_key": "describe", "status": "pend", "dur": null },
  { "stage_key": "outline", "status": "pend", "dur": null },
  { "stage_key": "timeline", "status": "pend", "dur": null },
  { "stage_key": "render", "status": "pend", "dur": null }
]
```

11 个阶段的固定定义（`stage_key` → 名称 / 预算秒），与客户端 `kStages`、后端 `BudgetConfig` 对齐：

| # | stage_key | 名称 | 预算 (s) | 后端预算字段 |
| --- | --- | --- | --- | --- |
| 0 | `llm_probe` | 模型探活 | 60 | 客户端固定值（后端无独立预算项） |
| 1 | `download` | 素材接入 | 900 | `BUDGET_DOWNLOAD` |
| 2 | `probe` | 视频探测 | 60 | `BUDGET_PROBE` |
| 3 | `audio` | 音频解析 | 300 | `BUDGET_AUDIO` |
| 4 | `scene` | 镜头切分 | 300 | `BUDGET_SCENE` |
| 5 | `asr` | 语音识别 | 2400 | `BUDGET_ASR` |
| 6 | `segment` | 语义分段 | 120 | `BUDGET_SEGMENT` |
| 7 | `describe` | 分段理解 | 1800 | `BUDGET_DESCRIBE` |
| 8 | `outline` | 叙事主线 | 240 | `BUDGET_OUTLINE` |
| 9 | `timeline` | 召回与时间轴 | 300 | `BUDGET_TIMELINE` |
| 10 | `render` | 成片合成 | 2400 | `BUDGET_RENDER` |

#### `PUT /jobs/{id}/stages`

整体替换（客户端 `saveJob` 的行为：先删后插），请求体为上表的数组；缺省阶段按 `pend` 处理。响应返回归一后的数组。

#### `PATCH /jobs/{id}/stages/{stage_key}`

```json
{ "status": "done", "dur": 101.98 }
```

`stage_key` 不在 11 个固定值内返回 422。

### 4.7 产物子资源

#### `GET /jobs/{id}/artifacts`

```json
[
  { "name": "probe.json", "desc": "视频规格", "is_output": false },
  { "name": "output.mp4", "desc": "成片", "is_output": true }
]
```

标准产物顺序：`input.json → probe.json → audio.json → shots.json → asr.json → segments.json → descriptions.json → latency.json → trace.jsonl → outline.json → timeline.json → output.mp4`（`no_edit=true` 时后三项可能不存在）。

#### `POST /jobs/{id}/artifacts`

新增/覆盖单条（`ON CONFLICT(job_id,name) DO UPDATE`）：

```json
{ "name": "output.mp4", "desc": "成片", "is_output": true }
```

### 4.8 理解结果与时间轴

#### `GET /jobs/{id}/descriptions`

```json
[
  { "idx": 3, "time": "01:10–01:20", "summary": "离开研讨会时听到一个平静的声音预告将发生的事", "coverage": 0.62, "roles": ["观点"] }
]
```

#### `PUT /jobs/{id}/descriptions`

整体替换（对应 `AppDb.saveJobDescriptions`）。

#### `GET /jobs/{id}/timeline`

```json
[
  { "label": "片头", "start": 0, "dur": 22, "tone": "accent" },
  { "label": "备婚", "start": 22, "dur": 56, "tone": "info" }
]
```

#### `PUT /jobs/{id}/timeline`

整体替换，同时更新 `jobs.timeline_total = Σ dur`。

### 4.9 全链路 trace

#### `GET /jobs/{id}/trace`

已实现，返回 `trace.jsonl` 原始 span 数组（字段：`run_id`、`span_id`、`parent_span_id`、`stage`、`name`、`start`、`end`、`duration_ms`、`budget_ms`、`over_budget`、`status`、`attrs`、`error`）。`runs/{id}/` 不存在时回退为库内精简 trace。

客户端 `TraceSpanItem` 是精简视图，转换规则：

```
dur   = duration_ms / 1000
budget= budget_ms / 1000          (null 表示无预算)
over  = over_budget
depth = parent_span_id 链深度      (根 span 为 0)
```

### 4.10 成片下载

#### `GET /jobs/{id}/output`

已实现。返回 `video/mp4` 文件流（`Content-Disposition: attachment; filename="{run_id}.mp4"`）。不存在返回 404。

### 4.11 修复描述

#### `POST /jobs/{id}/repair`

与 CLI `python main.py repair --run-id <id> --threshold 0.7` 等价；只重写覆盖率不达标的分段描述，**不重跑 ASR**。

```json
{ "threshold": 0.7, "indices": [3, 6] }
```

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `threshold` | number | 0.7 | 低于该 `coverage` 的分段才重写 |
| `indices` | int[] | `null` | 指定分段；缺省为全部不达标分段 |

响应：

```json
{ "fixed": 2, "remaining": 0, "descriptions": [ { "idx": 3, "coverage": 1.0 } ] }
```

客户端修复页已直接调用本接口，并在覆盖前把原描述备份为 `descriptions.before_repair.json`；后端未连接或缺少该作业产物时只提示失败原因，不再本地改写 `coverage`。

---

## 5. 配置（`config_entries`）

### 5.1 `GET /config`

按 `sort` 升序返回全部条目（演示库 33 项）。

| 查询参数 | 类型 | 说明 |
| --- | --- | --- |
| `group` | string | 例如 `大模型 · LLMConfig` |
| `prefix` | string | 例如 `LLM_` |

```json
[
  {
    "key": "LLM_MODEL",
    "group": "大模型 · LLMConfig",
    "label": "描述模型",
    "env": "LLM_*",
    "type": "text",
    "value": "qwen2.5:3b",
    "desc": "分段理解用快模型",
    "sort": 3
  },
  {
    "key": "ASR_BEAM_SIZE",
    "group": "语音识别 · ASRConfig",
    "label": "Beam 宽度",
    "env": "ASR_*",
    "type": "text",
    "value": "5",
    "desc": "",
    "sort": 24
  }
]
```

分组与键前缀（与后端 `config.py` 的 dataclass 一一对应）：

| 分组 | 键前缀 | 后端来源 |
| --- | --- | --- |
| `大模型 · LLMConfig` | `LLM_*` | `AICUT_LLM_*` |
| `语音识别 · ASRConfig` | `ASR_*` | `AICUT_ASR_*` |
| `语义分段 · SegmentConfig` | `SEGMENT_*` | `AICUT_SEGMENT_*` |
| `剪辑 / 渲染` | `RENDER_*` | `AICUT_EDIT_*` / `AICUT_RENDER_*` |

### 5.2 `GET /config/{key}`

单条；不存在 404。

### 5.3 `PATCH /config/{key}`

只改 `value`，`value` 一律为**字符串**（`bool` 类型传 `"true"` / `"false"`）。

```json
{ "value": "qwen2.5:7b" }
```

规则：
- 值需符合 `type`：`bool` 仅接受 `"true"`/`"false"`，否则 400。
- 写入后立即落盘到 `.env`（键名 = `AICUT_` + `key`），并提示「新值在下次作业生效」。
- 环境变量优先于库内值：`AICUT_*` 已存在时以环境变量为准，接口返回 `"effective_value"` 以示区分。

### 5.4 `POST /config/reload`

重新从 `load_config()` 读取，覆盖库内非环境变量项，返回刷新后的完整列表。

---

## 6. 性能统计（`stats`）

### 6.1 `GET /stats`

已实现，形状为后端原生（毫秒）：

```json
{
  "runs": 6,
  "stages": {
    "describe": { "runs": 6, "p50_ms": 11.9, "p95_ms": 174.8, "max_ms": 175.9 },
    "asr":      { "runs": 6, "p50_ms": 7700,  "p95_ms": 112800, "max_ms": 459100 }
  }
}
```

| 查询参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `last` | int | 50 | 取最近 N 次 run |

### 6.2 客户端形状

`stats` 表字段为 `stage`、`label`、`p50`、`p95`、`max`（单位秒）。两种取值方式，任选其一：

1. 直接请求 `GET /stats?unit=s&shape=client`（已实现），返回：

```json
[
  { "stage": "describe", "label": "分段理解", "p50": 11.9, "p95": 174.8, "max": 175.9 },
  { "stage": "asr", "label": "语音识别", "p50": 7.7, "p95": 112.8, "max": 459.1 }
]
```

2. 保留原接口，由客户端转换：`p50 = p50_ms/1000`，`label` 用下表映射。

| stage | label |
| --- | --- |
| `describe` | 分段理解 |
| `describe_batch` | 理解批处理 |
| `asr` | 语音识别 |
| `render_clip` | 单段裁切 |
| `render_assemble` | 成片装配 |
| `download` | 素材接入 |
| `timeline` | 时间轴 |
| `outline` | 叙事主线 |
| `scene` | 镜头切分 |
| `segment` | 语义分段 |

> 无 `runs/latency_index.jsonl` 时返回 `{"runs": 0, "stages": {}}`，客户端据此保留本地种子数据。

---

## 7. 键值设置（`settings`）

### 7.1 `GET /settings`

```json
{ "api_base": "http://127.0.0.1:8000", "theme": "light" }
```

### 7.2 `GET /settings/{key}`

返回 `{"key":"api_base","value":"http://127.0.0.1:8000"}`；不存在 404。

### 7.3 `PUT /settings/{key}`

```json
{ "value": "http://192.168.1.20:8000" }
```

Upsert（对应 `AppDb.setSetting`）。`api_base` 变更后客户端会立即重新探活。

### 7.4 `DELETE /settings/{key}`

响应 `204`。

---

## 8. 端到端调用示例

```
1) POST /jobs                          → { job_id, status: "queued" }
2) 每 3~5s GET /jobs/{id}              → status: queued → running → completed
3) GET /jobs/{id}/stages               → 11 行阶段状态（进度条数据）
4) GET /jobs/{id}/descriptions         → 分段理解 + coverage
5) GET /jobs/{id}/timeline             → 时间轴色带
6) GET /jobs/{id}/artifacts            → 产物清单，is_output=true 即可下载
7) GET /jobs/{id}/output               → mp4 文件流
8) GET /jobs/{id}/trace                → span 树（预算超限定位）
9) GET /stats?last=50                  → 汇总 p50/p95
```

```bash
curl -s http://127.0.0.1:8000/health

curl -s -X POST http://127.0.0.1:8000/jobs \
  -H "Content-Type: application/json" \
  -d "{\"url\":\"https://example.com/a.mp4\",\"instruction\":\"讲清楚卖点\",\"target_duration\":45,\"ratio\":\"9:16\"}"

curl -s "http://127.0.0.1:8000/jobs?status=completed&limit=20"
curl -s http://127.0.0.1:8000/jobs/run_20261212_ted_asr/stages
curl -s -X PATCH http://127.0.0.1:8000/config/LLM_MODEL \
  -H "Content-Type: application/json" -d "{\"value\":\"qwen2.5:7b\"}"
```

客户端对应实现见 [api_client.dart](../app/lib/data/api_client.dart)：`health()`、`submitJob()`、`job()`、`trace()`、`stats()`，异常一律返回 `null` 并回退本地库。

---

## 9. 实现说明

后端已在 [aicut/api.py](../aicut/api.py) 中补齐本文全部端点，SQLite 读写集中在 [aicut/store.py](../aicut/store.py)（短连接 + 进程内写锁 + WAL）。

| 端点 | 状态 | 实现要点 |
| --- | --- | --- |
| `GET /health` | 已实现 | 额外返回 `db` 库文件路径 |
| `POST /jobs` | 已实现 | `job_id` 即 `run_id`；落库 + 初始化 11 行 `stages`（`no_edit` 时后三阶段为 `skip`） |
| `GET /jobs` | 已实现 | `status` / `q` / `limit` / `offset`，列表省略三个大 JSON 字段 |
| `GET /jobs/{id}` | 已实现 | 返回库内完整作业 + `stages` + `artifacts`；执行中附 `progress` |
| `PATCH /jobs/{id}` | 已实现 | 终止态回退返回 409 |
| `GET /jobs/{id}/trace` | 已实现 | 优先 `runs/{id}/trace.jsonl` 原始 span；历史作业回退库内精简 trace |
| `POST /jobs/{id}/repair` | 已实现 | 复用 `understand.repair_descriptions`，写回 `descriptions.json` 与库 |
| `GET /stats` | 已实现 | `unit=s&shape=client` 直接返回客户端数组 |
| `sources` / `segments` / `stages` / `artifacts` / `config` / `settings` | 已实现 | 按第 3、4、5、7 节；`/config/reload` 补齐 33 项默认值 |

执行过程中的落库行为：

1. `POST /jobs` 立即写入状态 `queued` 与 11 行 `pend` 阶段。
2. 流水线每次 `notify`：当前阶段置 `run`、之前阶段置 `done`、`jobs.current_stage` 同步推进。
3. 运行成功：用 `latency.json` 回填各阶段耗时、`end_to_end`、`degradations`；用 `trace.jsonl`、`timeline.json`、`descriptions.json`、`segments.json` 生成客户端结构并写入；产物按 `runs/{id}/` 实际文件生成清单。
4. 运行失败：`status=failed`，错误信息写入 `jobs.meta["错误"]`。

约定映射（实现时已处理）：

| 差异点 | 后端内部 | 落库/响应 | 处理方式 |
| --- | --- | --- | --- |
| 作业状态 | `success` / `failed` | `completed` / `failed` | 成功后统一写 `completed` |
| 阶段状态 | notify 阶段名（`downloaded`、`describe_repair` 等） | `run` / `done` / `skip` | `NOTIFY_STAGE` 映射（`describe_repair→describe`、`recall→outline`） |
| 阶段耗时 | 多个 span（如 `describe` + `describe_batch`） | 合并到 11 个阶段 | `LATENCY_GROUPS` 求和 |
| 时间格式 | ISO8601 带时区 | `YYYY-MM-DD HH:mm` | 写入库前格式化 |
| 统计单位 | 毫秒 | 秒 | `shape=client` 时除以 1000 |
| 作业存储 | 进程内字典（上限 50，仅用于进度事件） | SQLite `jobs` 表 | 内存只做 `_prune_jobs`，事实来源是库 |
| 产物描述 | 文件名 | 中文 `desc` | `ARTIFACT_DESC` 固定文案 |

---

## 附录 A · SQLite 建表语句（客户端）

```sql
CREATE TABLE sources(
  id TEXT PRIMARY KEY, name TEXT, path TEXT, type TEXT,
  duration_s REAL, dur_label TEXT, res TEXT, fps TEXT, size_label TEXT,
  audio TEXT, lang TEXT, status TEXT, shots INTEGER, segments_total INTEGER,
  avg_seg REAL, asr_words INTEGER, asr_blocks INTEGER, asr_rtf REAL,
  note TEXT, created_at TEXT
);

CREATE TABLE segments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, idx INTEGER,
  time_label TEXT, dur REAL, title TEXT, summary TEXT, coverage REAL,
  roles TEXT, signals TEXT
);

CREATE TABLE jobs(
  id TEXT PRIMARY KEY, source TEXT, source_type TEXT, instruction TEXT,
  status TEXT, target TEXT, target_duration_s INTEGER, ratio TEXT,
  created_at TEXT, end_to_end REAL, degradations INTEGER, current_stage INTEGER,
  no_edit INTEGER, narration INTEGER, meta TEXT, output TEXT,
  timeline_total REAL, descriptions TEXT, timeline TEXT, trace TEXT
);

CREATE TABLE stages(
  job_id TEXT, stage_key TEXT, status TEXT, dur REAL,
  PRIMARY KEY(job_id, stage_key)
);

CREATE TABLE artifacts(
  job_id TEXT, name TEXT, descr TEXT, is_output INTEGER,
  PRIMARY KEY(job_id, name)
);

CREATE TABLE config_entries(
  key TEXT PRIMARY KEY, group_name TEXT, label TEXT, env TEXT,
  type TEXT, value TEXT, descr TEXT, sort INTEGER
);

CREATE TABLE stats(
  stage TEXT PRIMARY KEY, label TEXT, p50 REAL, p95 REAL, max REAL
);

CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);
```

## 附录 B · 字段字典

### `sources`

| 字段 | 类型 | 可空 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 否 | `src_` + 时间戳 |
| `name` / `path` | string | 否 | 展示名 / 实际路径（直链或本地） |
| `type` | string | 否 | `url` / `local` / `dvd` |
| `duration_s` | number | 是 | 总时长秒 |
| `dur_label` | string | 否 | `mm:ss` 展示值 |
| `res` / `fps` | string | 否 | `1920×1080` / `30` |
| `size_label` | string | 否 | `1.24GB` |
| `audio` / `lang` | string | 否 | 音轨描述 / 语种 |
| `status` | string | 否 | `parsed` / `pending` |
| `shots` | int | 是 | 镜头数 |
| `segments_total` | int | 否 | 分段总数 |
| `avg_seg` | number | 是 | 平均段长秒 |
| `asr_words` / `asr_blocks` / `asr_rtf` | int / int / number | 是 | ASR 规模与实时比 |
| `note` | string | 否 | 备注（展示代表性分段等） |
| `created_at` | string | 否 | 入库时间 |

### `segments`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `source_id` | string | 外键 → `sources.id` |
| `idx` | int | 段序号（0 起） |
| `time_label` | string | `00:01–00:27` |
| `dur` | number | 段长秒 |
| `title` | string | 短标题 |
| `summary` | string | 语义摘要 |
| `coverage` | number | 覆盖率 0~1 |
| `roles` | string(JSON) | 角色数组 |
| `signals` | string(JSON) | 六信号得分：停顿 / 标点 / 话题 / 镜头 / 能量 / 承接 |

### `jobs`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | run_id |
| `source` / `source_type` | string | 输入与类型 |
| `instruction` | string | 剪辑意图 |
| `status` | string | 见 1.3 |
| `target` | string | 展示用 `45s · 9:16` |
| `target_duration_s` | int | 目标时长秒 |
| `ratio` | string | `16:9` / `9:16` |
| `end_to_end` | number | 端到端耗时秒 |
| `degradations` | int | 降级次数 |
| `current_stage` | int | 当前阶段索引 0~10 |
| `no_edit` | bool | 仅分段不出片 |
| `narration` | bool | 是否生成旁白 |
| `meta` | JSON | 关键指标键值对 |
| `output` | JSON | `{duration,res,size,lufs}` |
| `timeline_total` | number | 时间轴总长秒 |
| `descriptions` / `timeline` / `trace` | JSON 数组 | 见 4.8 / 4.9 |

### `stages` / `artifacts` / `config_entries` / `stats` / `settings`

| 表 | 字段 | 说明 |
| --- | --- | --- |
| `stages` | `job_id`, `stage_key`, `status`, `dur` | 联合主键，`dur` 可空 |
| `artifacts` | `job_id`, `name`, `descr`, `is_output` | 联合主键 |
| `config_entries` | `key`, `group_name`, `label`, `env`, `type`, `value`, `descr`, `sort` | `group_name` 在 API 中名为 `group`（保留字），映射时改名 |
| `stats` | `stage`, `label`, `p50`, `p95`, `max` | 单位秒 |
| `settings` | `key`, `value` | 纯字符串键值 |
