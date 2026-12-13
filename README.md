# AI 智能混剪（ai_cut_video）

> 全本地运行的视频理解与自动剪辑系统：一段素材进，结构化分段、逐段语义理解、叙事时间轴和成片出。

本项目把「看懂素材 → 决定剪什么 → 真的剪出来」串成一条可观测、可降级、可复现的流水线，全部依赖跑在本机（faster-whisper + Ollama + FFmpeg），不调用任何云端 API。

- **素材接入**：远程直链 / 本地文件 / `file://`，带体积上限、流式哈希与代理绕过
- **理解**：词级 ASR → 整句块 → 六信号边界打分 + 约束 DP 分段 → LLM 结构化描述（带证据与覆盖率自检）
- **决策**：叙事主线（beats）→ 素材召回 → 时间轴编排，三重校验 + 三级降级
- **合成**：帧精确裁切、xfade 转场、响度归一
- **可观测**：每个环节都有 span、预算、降级记录与跨运行统计

---

## 目录

- [快速开始](#快速开始)
- [系统架构](#系统架构)
- [流水线](#流水线)
- [命令行](#命令行)
- [HTTP API](#http-api)
- [配置](#配置)
- [产物结构](#产物结构)
- [实测性能](#实测性能)
- [已验证场景](#已验证场景)
- [文档](#文档)
- [已知限制](#已知限制)
- [路线图](#路线图)

---

## 快速开始

### 环境要求

| 依赖 | 版本 / 说明 |
|---|---|
| Python | 3.11+ |
| FFmpeg | 需 `ffmpeg`、`ffprobe` 在 PATH |
| Ollama | 本地服务，默认 `http://127.0.0.1:11434` |
| 模型 | `qwen2.5:3b`（分段描述）、`qwen2.5:7b`（主线生成） |
| GPU | 建议 8GB+（faster-whisper CUDA 加速） |
| 可选 | `edge-tts`（旁白配音） |

### 安装

```bash
git clone https://github.com/suihanlansnow/ai_cut_video.git
cd ai_cut_video
pip install -r requirements.txt

# 拉取本地大模型（需先启动 ollama serve）
ollama pull qwen2.5:3b
ollama pull qwen2.5:7b
```

### 跑一次

```bash
# 完整混剪：45s 竖屏，指定意图
python main.py run --url "http://example.com/video.mp4" \
  --instruction "讲清楚这个产品的三个卖点" --duration 45

# 只做拉取 + 分段 + 理解，不出成片
python main.py run --url "file:///data/movie.mp4" --no-edit

# 启动 HTTP 服务
python main.py serve --port 8000

# 性能统计 / 单次链路 / 定点修复描述
python main.py stats --last 50
python main.py trace --run-id run_20261212_ted_asr
python main.py repair --run-id run_20261212_ted_asr --threshold 0.7
```

一次运行结束后，产物在 `runs/run_<时间戳>_<hash>/`，成片为 `output.mp4`，延时报告为 `latency.json`。

---

## 系统架构

```
┌──────────────────────────────────────────────────────────────┐
│ 接入层  media.py     下载/本地接入 · ffprobe · PCM · 能量 · 镜头 │
├──────────────────────────────────────────────────────────────┤
│ 理解层  speech.py    ASR（词级时间戳）→ 整句块（原子单位）        │
│        segment.py   六信号边界打分 → 约束 DP → 完整性修复         │
│        understand.py 结构化描述 → 证据锚定 → 覆盖率自检/修复       │
├──────────────────────────────────────────────────────────────┤
│ 决策层  edit.py     主线生成 → 素材召回 → 时间轴 → 三重校验/兜底   │
├──────────────────────────────────────────────────────────────┤
│ 合成层  render.py   帧精确裁切 → xfade 链 → 响度归一 → 成片       │
├──────────────────────────────────────────────────────────────┤
│ 观测层  tracing.py  span 树 · 预算 · 降级 · 聚合统计              │
│        llm.py       Ollama 客户端（探活/预热/卸载/JSON 修复）      │
└──────────────────────────────────────────────────────────────┘
```

| 模块 | 职责 |
|---|---|
| `aicut/config.py` | 全局配置与耗时预算（环境变量覆盖） |
| `aicut/media.py` | 下载、探测、PCM、能量、停顿、BPM、镜头切分 |
| `aicut/speech.py` | ASR 引擎、整句块构造、语种多窗口投票 |
| `aicut/segment.py` | 六信号打分、约束 DP、完整性修复、步骤链识别 |
| `aicut/understand.py` | 分段理解、覆盖率校验、定点修复 |
| `aicut/edit.py` | 主线、召回、时间轴、三重校验与兜底 |
| `aicut/render.py` | 裁切、转场、音频处理、响度归一 |
| `aicut/pipeline.py` | 端到端编排与工件落盘 |
| `aicut/api.py` | FastAPI 作业服务 |
| `aicut/llm.py` | Ollama 客户端 |
| `aicut/tracing.py` | span 埋点、延时汇总、跨运行统计 |

---

## 流水线

```
URL / 本地文件
  → source.mp4                下载（流式 + sha256）
  → probe.json                探测（时长/分辨率/帧率/音轨）
  → PCM 16k mono              音频解码
      ├→ audio.json           停顿 / BPM / 能量帧
      └→ shots.json           镜头切点
  → asr.json                  词级时间戳 → 整句块
  → segments.json             边界分 + 语义分段
  → descriptions.json         摘要 / 要点 / 证据 / 角色 / 覆盖率
  → outline.json              beats + 时间预算（7B）
  → blocks.json / candidates.json   检索目录 + 每拍召回
  → timeline.json             剪辑决策 + 转场类型
  → output.mp4                裁切 + xfade + loudnorm
  → trace.jsonl / latency.json / manifest.json
```

### 分段为什么不是阈值

单一阈值在长素材上会把流程切碎（连续短停）或切不开（连读）。本项目对相邻句块计算六信号边界分（停顿 0.26、话题漂移 0.24、标点 0.14、镜头 0.14、能量 0.10、承接词 −0.12），再用**约束动态规划**求全局最优：

```
max Σ_段 [ boundary(i) − 0.55 × dispersion(j, i) ]
s.t. 段 ≥ 3 句、8s ≤ 段长 ≤ 90s
```

切完再做三元完整性修复：首句指代 → 向前并段；尾句未完 → 向后并段；步骤链（首先/其次/最后）绑定成组。实测 857s 素材切成 54 段，均长 15.9s，修复触发 0 次。

### 描述怎么防幻觉

本地 3B 模型容易写出「听起来对但原文没有」的摘要，因此有两道闸门：

1. **证据锚定**：每条要点必须带 `evidence`，且必须能在原文里逐字找到；
2. **覆盖率投影**：把要点+证据的 bigram 投影回原文句子，计算被覆盖的句子比例，低于 `0.7` 自动重试；重试仍低则用原文句子做规则兜底。

`main.py repair` 可以对历史运行定点重写描述，不重跑 ASR，覆盖前自动备份。

---

## 命令行

| 命令 | 主要参数 | 说明 |
|---|---|---|
| `run` | `--url` `--instruction` `--duration` `--ratio` `--must` `--run-id` `--no-edit` `--json` | 跑一次完整流程 |
| `serve` | `--host` `--port` | 启动 HTTP 服务 |
| `stats` | `--last N` | 跨运行分阶段 p50/p95/max |
| `trace` | `--run-id` | 打印 span 树（含超预算标记） |
| `repair` | `--run-id` `--threshold` | 只重写不达标的分段描述 |

---

## HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 服务状态、runs 目录、LLM/ASR 配置摘要 |
| POST | `/jobs` | 提交作业：`url`、`instruction`、`target_duration`、`ratio`、`must_include` |
| GET | `/jobs/{job_id}` | 查询状态与进度事件，成功附 `latency` |
| GET | `/jobs/{job_id}/trace` | 该作业的完整 span 列表 |
| GET | `/jobs/{job_id}/output` | 下载成片 mp4 |
| GET | `/stats?last=50` | 跨运行性能统计 |

```bash
curl -X POST http://127.0.0.1:8000/jobs \
  -H "Content-Type: application/json" \
  -d '{"url":"http://example.com/a.mp4","instruction":"三个卖点","target_duration":45}'
```

---

## 配置

全部集中在 `aicut/config.py`，均可用 `AICUT_*` 环境变量覆盖。

### 大模型

| 字段 | 环境变量 | 默认 |
|---|---|---|
| `model` | `LLM_MODEL` | `qwen2.5:3b` |
| `model_outline` | `LLM_MODEL_OUTLINE` | `qwen2.5:7b` |
| `host` | `LLM_HOST` | `http://127.0.0.1:11434` |
| `describe_workers` | `LLM_DESCRIBE_WORKERS` | 2 |
| `num_ctx` | `LLM_NUM_CTX` | 4096 |
| `num_predict` | `LLM_NUM_PREDICT` | 1200 |
| `temperature` | `LLM_TEMPERATURE` | 0.2 |
| `keep_alive` | `LLM_KEEP_ALIVE` | 30m |
| `trust_env_proxy` | `LLM_TRUST_ENV_PROXY` | false |

### 语音识别

`model_size=small`、`device=auto`、`compute_type=auto`、`language=auto`（三窗口投票）、`beam_size=5`、`vad_filter=true`。

### 渲染

`1080×1920`、`fps=30`、`crf=20`、`preset=veryfast`、`loudness=-14 LUFS`、`handle=150ms`。

### 显存关键约束

```
num_ctx × OLLAMA_NUM_PARALLEL ≤ 8192
```

超过则 7B 的 KV 缓存溢出到内存，吞吐从 ~23 tok/s/路 掉到 7.8 tok/s。8GB 显卡推荐 `num_ctx=4096` + `parallel=2`。

---

## 产物结构

```
runs/run_<时间戳>_<hash>/
├── input.json          运行输入与配置快照
├── probe.json          视频规格
├── audio.json          停顿数、停顿总时长、BPM
├── shots.json          镜头切点
├── asr.json            语种、词块（词级时间戳）
├── segments.json       分段 + 边界分数
├── descriptions.json   分段理解（含 coverage）
├── outline.json        叙事主线
├── blocks.json         检索目录
├── candidates.json     每拍召回结果
├── timeline.json       最终时间轴
├── render.json         编码参数与实际时长
├── latency.json        分阶段耗时 / 预算 / 吞吐 / 降级
├── trace.jsonl         全链路 span
├── manifest.json       状态 / 版本 / 工件哈希
├── output.mp4          成片
└── media/source.mp4    素材副本
```

---

## 实测性能

测试机：Xeon E5-2696 v2 ×2（48 线程）/ RTX 3070 8GB / 64GB 内存。

| 场景 | 素材 | 耗时 | 说明 |
|---|---|---|---|
| 标准分析 | 857s TED 演讲 | 215.3s | ASR RTF 0.119；54 段；描述 46.9 tok/s；0 降级 |
| 完整混剪 | 45s 成片 | 356s | 含主线、召回、渲染 |
| 长素材拆分 | 60 分钟婚庆 DVD | 约 4 分钟 | 253 镜头切点、30 章节 |
| 成片合成 | 10 分钟 1080p | 约 6 分钟 | nvenc 编码 |

跨运行分阶段（`main.py stats`）：

| 环节 | p50 | p95 |
|---|---|---|
| describe | 11.9s | 174.8s |
| asr | 7.7s | 112.8s |
| render_clip | 22.0s | 48.4s |
| timeline | 14.8s | 29.4s |
| outline | 2.3s | 20.9s |

---

## 已验证场景

| 场景 | 做法 |
|---|---|
| 抖音等反爬页面 | 直链不可得时，用浏览器取 DASH 流分别下载再合流 |
| 无语音素材（婚礼、MV） | ASR 判空不阻断，改用镜头切点 + 抽帧核对拆分 |
| DVD 多分片 VOB | PTS 全片连续，按「文件起止区间」映射切点，不能按文件内相对时间 seek |
| 单一背景乐铺设 | 自动挑选最平稳的 300s 音乐窗，淡入淡出接缝延展到目标长度 |
| 切片 + 字幕 | 只在「安全句界」下刀，逐条生成 SRT |
| 故事版成片 | 六幕结构 + 溶解/黑场转场，全程无旁白 |

---

## 文档

- [系统功能说明](docs/系统功能说明.md) —— 面向使用：能力清单、CLI/API、配置、产物
- [技术实现说明](docs/技术实现说明.md) —— 面向二次开发：算法细节、复杂度、降级矩阵
- [代码审查报告](docs/代码审查报告.md) —— 12 条问题与修复建议（含 1 个高危）

---

## 已知限制

- 只支持直链与本地文件，不内置各站点解析器（反爬页面需先自行取流）
- 无视觉理解模型，画面内容依赖抽帧核对或画面内字幕
- 转场为硬切/溶解/黑场，无 3D、遮罩类复杂转场
- 默认竖屏 1080×1920，横屏素材会被裁切或加黑边
- 时间轴切点未与音乐节拍对齐（无 beat detection）
- 8GB 显存下 7B 全量驻留需要严格控制 `num_ctx × parallel`

---

## 路线图

- [ ] 接入本地视觉模型，支持纯画面素材的语义描述
- [ ] 音乐节拍检测，切点吸附到最近拍
- [ ] 描述请求合并批处理，降低 LLM 调用次数
- [ ] 场景化编排层（婚庆、口播、产品）复用决策链
- [ ] 作业状态持久化与服务端并发限流

---

## 目录结构

```
ai_cut_video/
├── main.py                 CLI 入口
├── requirements.txt
├── aicut/                  核心包（见上表）
├── docs/                   功能、实现与审查文档
├── runs/                   运行产物（不入库）
├── work/                   中间工作区（不入库）
├── data/                   原始素材（不入库）
├── downloads/              下载缓存（不入库）
└── models/                 whisper 权重（不入库）
```

## 许可

本项目基于 [MIT License](LICENSE) 发布。你可以自由使用、修改、分发，包括商业用途，只需保留版权声明与许可声明。
