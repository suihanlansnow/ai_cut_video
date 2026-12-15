import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class JobDetailScreen extends StatefulWidget {
  const JobDetailScreen({super.key, required this.state, required this.job});

  final AppState state;
  final JobItem job;

  @override
  State<JobDetailScreen> createState() => _JobDetailScreenState();
}

class _JobDetailScreenState extends State<JobDetailScreen> {
  Timer? _ticker;

  JobItem get job => widget.job;
  AppState get state => widget.state;

  @override
  void initState() {
    super.initState();
    _syncTicker();
  }

  @override
  void didUpdateWidget(covariant JobDetailScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncTicker();
  }

  @override
  void dispose() {
    _ticker?.cancel();
    super.dispose();
  }

  /// 运行期间每 200ms 重绘：阶段用时与识别进度连续走，不用等轮询
  void _syncTicker() {
    if (!job.isRunning) {
      _ticker?.cancel();
      _ticker = null;
      return;
    }
    _ticker ??= Timer.periodic(const Duration(milliseconds: 200), (_) {
      if (mounted) setState(() {});
    });
  }

  /// 当前阶段已用时（优先后端给的开始时间，其次用久存的完成耗时）
  double? _liveSeconds(StageItem st) {
    if (st.dur != null) return st.dur;
    if (st.status != 'run') return null;
    final startedAt = job.stageStarted[st.key];
    if (startedAt == null) return null;
    return DateTime.now().difference(startedAt).inMilliseconds / 1000.0;
  }

  static String _clock(double seconds) {
    final s = seconds.clamp(0, 86400).round();
    return '${(s ~/ 60).toString().padLeft(2, '0')}:${(s % 60).toString().padLeft(2, '0')}';
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final narrow = c.maxWidth < 980;
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        _summaryCard(),
        const SizedBox(height: 16),
        const SectionHead(title: '流水线', sub: '按 STAGES 顺序执行 · 预算来自 config.budget'),
        _stageCard(),
        const SizedBox(height: 16),
        if (narrow) ...[
          _descriptionCard(),
          const SizedBox(height: 12),
          _artifactCard(),
        ] else
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(flex: 3, child: _descriptionCard()),
            const SizedBox(width: 12),
            Expanded(flex: 2, child: _artifactCard()),
          ]),
        if (job.output != null) ...[
          const SizedBox(height: 16),
          _outputCard(),
        ],
        if (job.status == 'failed') ...[
          const SizedBox(height: 16),
          CardBox(
            padding: const EdgeInsets.all(16),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Icon(Icons.error_outline, size: 16, color: T.danger),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  '失败原因：${job.meta['原因'] ?? '未知'}；可在「运行记录」重新提交，或先用浏览器取流后改为本地路径。',
                  style: const TextStyle(fontSize: 12.5, color: T.danger, height: 1.5),
                ),
              ),
            ]),
          ),
        ],
      ]);
    });
  }

  Widget _summaryCard() => CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Mono(job.id, size: 15, weight: FontWeight.w600),
            const SizedBox(width: 10),
            Pill.status(job.status),
            const Spacer(),
            AppButton(
              label: '去修复描述',
              kind: 'secondary',
              dense: true,
              icon: Icons.auto_fix_high_outlined,
              onTap: () => state.nav('repair'),
            ),
          ]),
          const SizedBox(height: 6),
          Text(job.instruction, style: const TextStyle(fontSize: 13, color: T.muted)),
          const SizedBox(height: 14),
          Wrap(spacing: 40, runSpacing: 4, children: [
            _meta('目标', job.target),
            _meta('素材类型', _typeLabel(job.sourceType)),
            _meta('创建时间', job.createdAt),
            if (job.isRunning)
              _meta('已用时', _elapsedLabel())
            else
              _meta('端到端', job.endToEnd != null ? '${fmtNum(job.endToEnd!)}s' : '—'),
            _meta('降级', '${job.degradations}'),
            if (job.noEdit) _meta('模式', '仅分段 + 理解'),
            if (job.narration) _meta('旁白', 'edge-tts'),
          ]),
          const SizedBox(height: 10),
          Text(job.source, style: T.mono(size: 11.5, color: T.faint)),
          if (job.meta.isNotEmpty) ...[
            const SizedBox(height: 12),
            Wrap(spacing: 8, runSpacing: 8, children: [
              for (final e in job.meta.entries)
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                  decoration: BoxDecoration(
                    color: T.bg,
                    border: Border.all(color: T.border),
                    borderRadius: BorderRadius.circular(6),
                  ),
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    Text('${e.key} ', style: const TextStyle(fontSize: 11, color: T.faint)),
                    Text(e.value, style: T.mono(size: 11.5, color: T.fg)),
                  ]),
                ),
            ]),
          ],
        ]),
      );

  Widget _meta(String k, String v) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(k, style: const TextStyle(fontSize: 10.5, color: T.faint)),
        const SizedBox(height: 2),
        Text(v, style: T.mono(size: 12.5, weight: FontWeight.w500)),
      ]);

  Widget _stageCard() => CardBox(
        child: Column(children: [
          for (var i = 0; i < job.stages.length && i < kStages.length; i++)
            _stageRow(kStages[i], job.stages[i], i == job.stages.length - 1),
        ]),
      );

  /// 运行中的总耗时：按创建时间与当前时刻实时跳动
  String _elapsedLabel() {
    final created = DateTime.tryParse(job.createdAt.replaceFirst(' ', 'T'));
    if (created == null) return '—';
    final seconds = DateTime.now().difference(created).inMilliseconds / 1000.0;
    if (seconds < 0) return '—';
    return seconds < 60 ? '${seconds.toStringAsFixed(0)}s' : _clock(seconds);
  }

  Widget _stageRow(StageDef def, StageItem st, bool last) {
    final (icon, color) = switch (st.status) {
      'done' => (Icons.check_circle, T.success),
      'run' => (Icons.play_circle_fill, T.info),
      'fail' => (Icons.error, T.danger),
      'skip' => (Icons.remove_circle_outline, T.faint),
      _ => (Icons.circle_outlined, T.faint),
    };
    final running = st.status == 'run';
    final liveS = _liveSeconds(st);
    // 只有「正在跑的阶段」才展示逐段进度，切换阶段后自动消失
    final pct = running && job.runningStage == st.key ? job.livePercent : null;
    final elapsed = running && liveS != null ? liveS : 0.0;
    final speed = pct != null && elapsed > 0.5 && job.liveDoneS != null
        ? job.liveDoneS! / elapsed
        : null;
    final remainS = speed != null && speed > 0 && job.liveTotalS != null && job.liveDoneS != null
        ? (job.liveTotalS! - job.liveDoneS!) / speed
        : null;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      decoration: BoxDecoration(
        color: running ? T.infoSoft.withValues(alpha: 0.35) : Colors.transparent,        border: Border(
          bottom: BorderSide(color: last ? Colors.transparent : T.border.withValues(alpha: 0.7)),
        ),
      ),
      child: Row(children: [
        Icon(icon, size: 15, color: color),
        const SizedBox(width: 10),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(def.name,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  color: st.status == 'pend' ? T.faint : T.fg,
                )),
            const SizedBox(height: 1),
            Text(def.desc,
                style: const TextStyle(fontSize: 11, color: T.faint, height: 1.4)),
            if (pct != null) ...[
              const SizedBox(height: 6),
              ClipRRect(
                borderRadius: BorderRadius.circular(999),
                child: LinearProgressIndicator(
                  value: pct.clamp(0.0, 1.0),
                  minHeight: 4,
                  backgroundColor: T.border,
                  valueColor: const AlwaysStoppedAnimation(T.info),
                ),
              ),
              const SizedBox(height: 4),
              Text(
                [
                  '${(pct * 100).clamp(0, 100).toStringAsFixed(0)}%',
                  if (job.liveDoneCount != null && job.liveTotalCount != null)
                    '${job.liveDoneCount}/${job.liveTotalCount} 段',
                  if (speed != null) '实速 ${speed.toStringAsFixed(1)}×',
                  if (remainS != null && remainS > 0) '剩余约 ${_clock(remainS)}',
                ].join(' · '),
                style: T.mono(size: 10.5, color: T.info),
              ),
            ],
          ]),
        ),
        const SizedBox(width: 10),
        SizedBox(
          width: 64,
          child: Text(
            liveS != null
                ? '${liveS.toStringAsFixed(1)}s'
                : (running ? '执行中' : '—'),
            textAlign: TextAlign.right,
            style: T.mono(
              size: 11.5,
              color: running ? T.info : (st.status == 'pend' ? T.faint : T.fg),
            ),
          ),
        ),
        const SizedBox(width: 12),
        BudgetTrack(
          ratio: liveS != null ? (liveS / def.budget).clamp(0.01, 1.0) : 0.0,
          over: liveS != null && liveS > def.budget,
          width: 96,
        ),
        const SizedBox(width: 8),
        SizedBox(
          width: 62,
          child: Text('预算 ${def.budget}s',
              textAlign: TextAlign.right,
              style: T.mono(size: 10.5, color: T.faint)),
        ),
      ]),
    );
  }

  Widget _descriptionCard() => CardBox(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 6),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SectionHead(
            title: '分段理解',
            sub: '共 ${job.descriptions.length} 段 · 覆盖率 ≥ 0.7',
          ),
          if (job.descriptions.isEmpty)
            const EmptyState('该作业尚未产出分段描述')
          else
            for (final d in job.descriptions.take(12))
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 7),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  SizedBox(
                    width: 34,
                    child: Text(d.idx.toString().padLeft(2, '0'),
                        style: T.mono(size: 11, color: T.faint)),
                  ),
                  SizedBox(
                    width: 92,
                    child: Text(d.time, style: T.mono(size: 11, color: T.muted)),
                  ),
                  Expanded(
                    child: Text(d.summary,
                        style: const TextStyle(fontSize: 12.5, color: T.fg, height: 1.45)),
                  ),
                  const SizedBox(width: 8),
                  BadgeText(
                    d.coverage >= 0.7 ? 'cov ${d.coverage.toStringAsFixed(2)}' : 'cov ${d.coverage.toStringAsFixed(2)}',
                    tone: d.coverage >= 0.7 ? 'accent' : 'rule',
                  ),
                ]),
              ),
          if (job.descriptions.length > 12)
            const Padding(
              padding: EdgeInsets.only(top: 6, bottom: 10),
              child: Text('仅展示前 12 段，其余写入 descriptions.json',
                  style: T.tiny),
            ),
        ]),
      );

  Widget _artifactCard() => CardBox(
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 10),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SectionHead(title: '产物', sub: '${job.artifacts.length} 个文件'),
          if (job.artifacts.isEmpty)
            const EmptyState('暂无产物')
          else
            for (final a in job.artifacts)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 5),
                child: Row(children: [
                  Icon(
                    a.isOutput ? Icons.movie_outlined : Icons.description_outlined,
                    size: 14,
                    color: a.isOutput ? T.accentStrong : T.faint,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(a.name,
                          style: T.mono(
                            size: 11.5,
                            weight: a.isOutput ? FontWeight.w600 : FontWeight.w400,
                            color: a.isOutput ? T.accentStrong : T.fg,
                          )),
                      Text(a.desc,
                          style: const TextStyle(fontSize: 10.5, color: T.faint),
                          overflow: TextOverflow.ellipsis),
                    ]),
                  ),
                  if (a.isOutput)
                    AppButton(
                      label: '下载',
                      dense: true,
                      kind: 'secondary',
                      onTap: () => state.downloadOutput(job),
                    ),
                ]),
              ),
          const SizedBox(height: 10),
          const Divider(height: 1, color: T.border),
          const SizedBox(height: 12),
          const SectionHead(title: '延时埋点', sub: 'span · 预算对比'),
          if (job.trace.isEmpty)
            const EmptyState('暂无 trace')
          else
            for (final t in job.trace)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 5),
                child: Row(children: [
                  const SizedBox(width: 4),
                  Expanded(
                    child: Text(t.name,
                        style: T.mono(
                          size: 11.5,
                          color: t.depth == 0 ? T.fg : T.muted,
                          weight: t.depth == 0 ? FontWeight.w600 : FontWeight.w400,
                        )),
                  ),
                  Text('${fmtNum(t.dur)}s',
                      style: T.mono(size: 11.5, color: t.over ? T.danger : T.fg)),
                  if (t.budget != null) ...[
                    const SizedBox(width: 10),
                    BudgetTrack(
                      ratio: (t.dur / t.budget!).clamp(0.01, 1.0),
                      over: t.dur > t.budget!,
                      width: 76,
                    ),
                  ],
                ]),
              ),
        ]),
      );

  Widget _outputCard() {
    final o = job.output!;
    return CardBox(
      padding: const EdgeInsets.all(16),
      child: Row(children: [
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: T.accentSoft,
            borderRadius: BorderRadius.circular(10),
          ),
          child: const Icon(Icons.play_arrow_rounded, color: T.accentStrong),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('成片已完成',
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
            const SizedBox(height: 3),
            Text('时长 ${o.duration} · ${o.res} · ${o.size} · ${o.lufs} LUFS',
                style: T.mono(size: 11.5, color: T.muted)),
          ]),
        ),
        AppButton(
          label: '打开输出目录',
          kind: 'secondary',
          dense: true,
          onTap: () => state.revealRunDir(job),
        ),
      ]),
    );
  }

  String _typeLabel(String t) => switch (t) {
        'url' => '直链',
        'dvd' => 'DVD 分片',
        _ => '本地文件',
      };
}
