import 'dart:convert';

class SourceItem {
  SourceItem({
    required this.id,
    required this.name,
    required this.path,
    required this.type,
    required this.durationS,
    required this.durLabel,
    required this.res,
    required this.fps,
    required this.sizeLabel,
    required this.audio,
    required this.lang,
    required this.status,
    required this.shots,
    required this.segmentsTotal,
    required this.avgSeg,
    required this.asrWords,
    required this.asrBlocks,
    required this.asrRtf,
    required this.note,
    required this.createdAt,
    this.analysisRunId,
  });

  final String id;
  final String name;
  final String path;
  final String type; // url / local / dvd
  final double? durationS;
  final String durLabel;
  final String res;
  final String fps;
  final String sizeLabel;
  final String audio;
  final String lang;
  final String status; // parsed / pending
  final int? shots;
  final int segmentsTotal;
  final double? avgSeg;
  final int? asrWords;
  final int? asrBlocks;
  final double? asrRtf;
  final String note;
  final String createdAt;

  /// 最近一次分析产物的运行 ID（出片时复用它，避免重跑前 7 个阶段）。
  final String? analysisRunId;

  bool get analyzed => (analysisRunId ?? '').isNotEmpty;

  String get typeLabel => switch (type) {
        'url' => '直链',
        'dvd' => 'DVD',
        _ => '本地',
      };

  Map<String, Object?> toMap() => {
        'id': id,
        'name': name,
        'path': path,
        'type': type,
        'duration_s': durationS,
        'dur_label': durLabel,
        'res': res,
        'fps': fps,
        'size_label': sizeLabel,
        'audio': audio,
        'lang': lang,
        'status': status,
        'shots': shots,
        'segments_total': segmentsTotal,
        'avg_seg': avgSeg,
        'asr_words': asrWords,
        'asr_blocks': asrBlocks,
        'asr_rtf': asrRtf,
        'note': note,
        'created_at': createdAt,
        'analysis_run_id': analysisRunId,
      };

  static SourceItem fromMap(Map<String, Object?> m) => SourceItem(
        id: m['id'] as String,
        name: m['name'] as String,
        path: m['path'] as String,
        type: m['type'] as String,
        durationS: (m['duration_s'] as num?)?.toDouble(),
        durLabel: m['dur_label'] as String? ?? '—',
        res: m['res'] as String? ?? '—',
        fps: m['fps'] as String? ?? '—',
        sizeLabel: m['size_label'] as String? ?? '—',
        audio: m['audio'] as String? ?? '—',
        lang: m['lang'] as String? ?? '—',
        status: m['status'] as String? ?? 'pending',
        shots: (m['shots'] as num?)?.toInt(),
        segmentsTotal: (m['segments_total'] as num?)?.toInt() ?? 0,
        avgSeg: (m['avg_seg'] as num?)?.toDouble(),
        asrWords: (m['asr_words'] as num?)?.toInt(),
        asrBlocks: (m['asr_blocks'] as num?)?.toInt(),
        asrRtf: (m['asr_rtf'] as num?)?.toDouble(),
        note: m['note'] as String? ?? '',
        createdAt: m['created_at'] as String? ?? '',
        analysisRunId: m['analysis_run_id'] as String?,
      );
}

class SegmentItem {
  SegmentItem({
    required this.sourceId,
    required this.idx,
    required this.time,
    required this.dur,
    required this.title,
    required this.summary,
    required this.coverage,
    required this.roles,
    required this.signals,
    this.rating = 0,
  });

  final String sourceId;
  final int idx;
  final String time;
  final double dur;
  final String title;
  final String summary;
  final double coverage;
  final List<String> roles;
  final Map<String, double> signals;
  final int rating;

  Map<String, Object?> toMap() => {
        'source_id': sourceId,
        'idx': idx,
        'time_label': time,
        'dur': dur,
        'title': title,
        'summary': summary,
        'coverage': coverage,
        'roles': jsonEncode(roles),
        'signals': jsonEncode(signals),
        'rating': rating,
      };

  static SegmentItem fromMap(Map<String, Object?> m) => SegmentItem(
        sourceId: m['source_id'] as String,
        idx: (m['idx'] as num).toInt(),
        time: m['time_label'] as String,
        dur: (m['dur'] as num).toDouble(),
        title: m['title'] as String? ?? '',
        summary: m['summary'] as String? ?? '',
        coverage: (m['coverage'] as num?)?.toDouble() ?? 0,
        roles: (jsonDecode(m['roles'] as String? ?? '[]') as List).cast<String>(),
        signals: (jsonDecode(m['signals'] as String? ?? '{}') as Map)
            .map((k, v) => MapEntry(k as String, (v as num).toDouble())),
        rating: (m['rating'] as num?)?.toInt() ?? 0,
      );

  SegmentItem copyWith({
    String? time,
    double? dur,
    String? title,
    String? summary,
    int? rating,
  }) =>
      SegmentItem(
        sourceId: sourceId,
        idx: idx,
        time: time ?? this.time,
        dur: dur ?? this.dur,
        title: title ?? this.title,
        summary: summary ?? this.summary,
        coverage: coverage,
        roles: roles,
        signals: signals,
        rating: rating ?? this.rating,
      );
}

class StageItem {
  StageItem({required this.key, required this.status, this.dur});

  final String key;
  String status; // done / run / pend / fail / skip
  double? dur;

  Map<String, Object?> toMap(String jobId) => {
        'job_id': jobId,
        'stage_key': key,
        'status': status,
        'dur': dur,
      };

  static StageItem fromMap(Map<String, Object?> m) => StageItem(
        key: m['stage_key'] as String,
        status: m['status'] as String,
        dur: (m['dur'] as num?)?.toDouble(),
      );
}

class ArtifactItem {
  ArtifactItem({required this.name, required this.desc, required this.isOutput});

  final String name;
  final String desc;
  final bool isOutput;

  Map<String, Object?> toMap(String jobId) =>
      {'job_id': jobId, 'name': name, 'descr': desc, 'is_output': isOutput ? 1 : 0};

  static ArtifactItem fromMap(Map<String, Object?> m) => ArtifactItem(
        name: m['name'] as String,
        desc: m['descr'] as String,
        isOutput: (m['is_output'] as num).toInt() == 1,
      );
}

class DescriptionRow {
  DescriptionRow({
    required this.idx,
    required this.time,
    required this.summary,
    required this.coverage,
    required this.roles,
  });

  final int idx;
  final String time;
  final String summary;
  double coverage;
  final List<String> roles;

  Map<String, Object?> toJson() => {
        'idx': idx,
        'time': time,
        'summary': summary,
        'coverage': coverage,
        'roles': roles,
      };

  static DescriptionRow fromJson(Map<String, Object?> m) => DescriptionRow(
        idx: (m['idx'] as num).toInt(),
        time: m['time'] as String,
        summary: m['summary'] as String,
        coverage: (m['coverage'] as num).toDouble(),
        roles: (m['roles'] as List).cast<String>(),
      );
}

class TimelineBlock {
  TimelineBlock({required this.label, required this.start, required this.dur, required this.tone});

  final String label;
  final double start;
  final double dur;
  final String tone; // accent / info / warn / success

  Map<String, Object?> toJson() =>
      {'label': label, 'start': start, 'dur': dur, 'tone': tone};

  static TimelineBlock fromJson(Map<String, Object?> m) => TimelineBlock(
        label: m['label'] as String,
        start: (m['start'] as num).toDouble(),
        dur: (m['dur'] as num).toDouble(),
        tone: m['tone'] as String? ?? 'accent',
      );
}

class TraceSpanItem {
  TraceSpanItem({
    required this.name,
    required this.dur,
    required this.budget,
    required this.over,
    this.depth = 1,
  });

  final String name;
  final double dur;
  final double? budget;
  final bool over;
  final int depth;

  Map<String, Object?> toJson() =>
      {'name': name, 'dur': dur, 'budget': budget, 'over': over, 'depth': depth};

  static TraceSpanItem fromJson(Map<String, Object?> m) => TraceSpanItem(
        name: m['name'] as String,
        dur: (m['dur'] as num).toDouble(),
        budget: (m['budget'] as num?)?.toDouble(),
        over: m['over'] as bool? ?? false,
        depth: (m['depth'] as num?)?.toInt() ?? 1,
      );
}

class OutputInfo {
  OutputInfo({required this.duration, required this.res, required this.size, required this.lufs});

  final String duration;
  final String res;
  final String size;
  final String lufs;

  Map<String, Object?> toJson() =>
      {'duration': duration, 'res': res, 'size': size, 'lufs': lufs};

  static OutputInfo fromJson(Map<String, Object?> m) => OutputInfo(
        duration: m['duration'] as String,
        res: m['res'] as String,
        size: m['size'] as String,
        lufs: m['lufs'] as String,
      );
}

class JobItem {
  JobItem({
    required this.id,
    required this.source,
    required this.sourceType,
    required this.instruction,
    required this.status,
    required this.target,
    required this.targetDurationS,
    required this.ratio,
    required this.createdAt,
    this.endToEnd,
    this.degradations = 0,
    this.currentStage = 0,
    this.noEdit = false,
    this.narration = false,
    Map<String, String>? meta,
    this.output,
    this.timelineTotal = 0,
    List<StageItem>? stages,
    List<ArtifactItem>? artifacts,
    List<DescriptionRow>? descriptions,
    List<TimelineBlock>? timeline,
    List<TraceSpanItem>? trace,
  })  : meta = meta ?? {},
        stages = stages ?? [],
        artifacts = artifacts ?? [],
        descriptions = descriptions ?? [],
        timeline = timeline ?? [],
        trace = trace ?? [];

  final String id;
  final String source;
  final String sourceType;
  final String instruction;
  String status; // queued / running / completed / failed
  final String target;
  final int targetDurationS;
  final String ratio;
  final String createdAt;
  double? endToEnd;
  int degradations;
  int currentStage;
  final bool noEdit;
  final bool narration;
  final Map<String, String> meta;
  OutputInfo? output;
  double timelineTotal;
  final List<StageItem> stages;
  final List<ArtifactItem> artifacts;
  final List<DescriptionRow> descriptions;
  final List<TimelineBlock> timeline;
  final List<TraceSpanItem> trace;

  /// 运行中的阶段开始时间（由后端给出，用于界面实时计时）。
  Map<String, DateTime> stageStarted = {};

  /// 后端上报的当前阶段与逐段进度（如语音识别 42%）。
  String? runningStage;
  double? livePercent;
  double? liveDoneS;
  double? liveTotalS;

  /// 分段理解这类「按段推进」的阶段：已完成段数与总段数
  int? liveDoneCount;
  int? liveTotalCount;

  bool get isDone => status == 'completed';

  bool get isRunning => status == 'running' || status == 'queued';

  Map<String, Object?> toMap() => {
        'id': id,
        'source': source,
        'source_type': sourceType,
        'instruction': instruction,
        'status': status,
        'target': target,
        'target_duration_s': targetDurationS,
        'ratio': ratio,
        'created_at': createdAt,
        'end_to_end': endToEnd,
        'degradations': degradations,
        'current_stage': currentStage,
        'no_edit': noEdit ? 1 : 0,
        'narration': narration ? 1 : 0,
        'meta': jsonEncode(meta),
        'output': jsonEncode(output?.toJson()),
        'timeline_total': timelineTotal,
        'descriptions': jsonEncode(descriptions.map((d) => d.toJson()).toList()),
        'timeline': jsonEncode(timeline.map((t) => t.toJson()).toList()),
        'trace': jsonEncode(trace.map((t) => t.toJson()).toList()),
      };

  static JobItem fromMap(Map<String, Object?> m) => JobItem(
        id: m['id'] as String,
        source: m['source'] as String,
        sourceType: m['source_type'] as String,
        instruction: m['instruction'] as String,
        status: m['status'] as String,
        target: m['target'] as String,
        targetDurationS: (m['target_duration_s'] as num?)?.toInt() ?? 45,
        ratio: m['ratio'] as String? ?? '9:16',
        createdAt: m['created_at'] as String,
        endToEnd: (m['end_to_end'] as num?)?.toDouble(),
        degradations: (m['degradations'] as num?)?.toInt() ?? 0,
        currentStage: (m['current_stage'] as num?)?.toInt() ?? 0,
        noEdit: ((m['no_edit'] as num?)?.toInt() ?? 0) == 1,
        narration: ((m['narration'] as num?)?.toInt() ?? 0) == 1,
        meta: (jsonDecode(m['meta'] as String? ?? '{}') as Map)
            .map((k, v) => MapEntry(k as String, '$v')),
        output: (m['output'] as String?) == null || m['output'] == 'null'
            ? null
            : OutputInfo.fromJson(
                (jsonDecode(m['output'] as String) as Map).cast<String, Object?>()),
        timelineTotal: (m['timeline_total'] as num?)?.toDouble() ?? 0,
        descriptions: (jsonDecode(m['descriptions'] as String? ?? '[]') as List)
            .map((e) => DescriptionRow.fromJson((e as Map).cast<String, Object?>()))
            .toList(),
        timeline: (jsonDecode(m['timeline'] as String? ?? '[]') as List)
            .map((e) => TimelineBlock.fromJson((e as Map).cast<String, Object?>()))
            .toList(),
        trace: (jsonDecode(m['trace'] as String? ?? '[]') as List)
            .map((e) => TraceSpanItem.fromJson((e as Map).cast<String, Object?>()))
            .toList(),
      );
}

class ConfigField {
  ConfigField({
    required this.key,
    required this.group,
    required this.label,
    required this.env,
    required this.type,
    required this.value,
    required this.desc,
    required this.sort,
  });

  final String key;
  final String group;
  final String label;
  final String env;
  final String type; // text / bool
  final String value;
  final String desc;
  final int sort;
}

class StatRow {
  StatRow({required this.stage, required this.label, required this.p50, required this.p95, required this.max});

  final String stage;
  final String label;
  final double p50;
  final double p95;
  final double max;
}

/// 流水线阶段定义（与后端 pipeline 顺序一致）
class StageDef {
  const StageDef(this.key, this.name, this.desc, this.budget);

  final String key;
  final String name;
  final String desc;
  final int budget;
}

const kStages = <StageDef>[
  StageDef('llm_probe', '模型探活', 'Ollama 探活 + 释放残留显存，校验 8GB 显存预算', 60),
  StageDef('download', '素材接入', '直链流式下载 / 本地复制，边下边算 SHA256，体积上限 4096MB', 900),
  StageDef('probe', '视频探测', '时长 / 码率 / 分辨率 / 帧率 / 音轨，写入 probe.json', 60),
  StageDef('audio', '音频解析', '16kHz PCM → RMS 能量 → 停顿（-38dB / 0.35s）→ BPM', 300),
  StageDef('scene', '镜头切分', 'ffmpeg scene 阈值 0.32，抽取切点', 300),
  StageDef('asr', '语音识别', 'faster-whisper small · CUDA int8 · beam 5 · 三窗口语种投票', 2400),
  StageDef('segment', '语义分段', '六信号加权 + 约束动态规划 + 完整性修复', 120),
  StageDef('describe', '分段理解', 'qwen2.5:3b 并发 2，结构化描述 + 覆盖率自检（阈值 0.7）', 1800),
  StageDef('outline', '叙事主线', 'qwen2.5:7b 生成 beats + 硬校验 + autofix', 240),
  StageDef('timeline', '召回与时间轴', 'Top-K 召回 + 三重校验（容差 / 覆盖 / 连续段）+ 贪心兜底', 300),
  StageDef('render', '成片合成', '裁切 / 转场 / 响度 -14 LUFS，crf 20 输出 mp4', 2400),
];

/// 成片模板：固定几种形态，选中即给出默认剪辑方向，用户不必写自由描述。
class JobTemplate {
  const JobTemplate(this.key, this.label, this.hint);

  final String key;
  final String label;
  final String hint;
}

/// 预览用的可播放文件：整片是原文件，分段是后端切好的小片。
class PreviewClip {
  const PreviewClip({required this.path, this.start = 0, this.duration = 0});

  final String path;
  final double start;
  final double duration;
}

const kTemplates = [
  JobTemplate('auto', '自动', '不预设方向，由模型按素材内容自行组织'),
  JobTemplate('talk', '口播讲解', '按讲解逻辑梳理观点，保留论据与结论'),
  JobTemplate('review', '产品测评', '先结论后证据，每个卖点配对应画面'),
  JobTemplate('vlog', 'Vlog 纪实', '按时间顺序串联事件，保留现场氛围'),
  JobTemplate('music', '音乐卡点', '跟随音乐节拍切换，优先动作与情绪高点'),
  JobTemplate('wedding', '婚礼纪事', '按备婚 / 迎亲 / 仪式 / 喜宴流程推进'),
  JobTemplate('highlight', '纯剪高光', '只保留信息密度最高或情绪最强的片段'),
];

/// 分段策略：同一素材可用不同策略重跑，结果都会回写到素材库。
const kSegmentModes = [
  ('auto', '自动', '按语音密度判断，语音过少自动切画面分段'),
  ('speech', '语音分段', '强制按句子语义边界切分'),
  ('visual', '画面分段', '强制按镜头与画面变化切分'),
];

String fmtNum(double? v, {int digits = 1}) {
  if (v == null) return '—';
  if (v >= 100) return v.toStringAsFixed(0);
  if (v >= 10) return v.toStringAsFixed(digits);
  return v.toStringAsFixed(v < 1 ? 2 : digits);
}
