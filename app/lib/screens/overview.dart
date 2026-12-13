import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';
import '../widgets/table.dart';

class OverviewScreen extends StatelessWidget {
  const OverviewScreen({super.key, required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final jobs = state.jobs;
    final running = state.runningCount;
    final completed = state.completedWithOutput;
    final active = state.activeJob;
    final recents = jobs.take(6).toList();

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      LayoutBuilder(builder: (context, c) {
        final cols = c.maxWidth >= 1100 ? 4 : (c.maxWidth >= 640 ? 2 : 1);
        final w = (c.maxWidth - (cols - 1) * 12) / cols;
        final kpis = [
          KpiCard(
            label: '运行中作业',
            value: '$running',
            unit: '条',
            foot: '共 ${jobs.length} 条历史',
            dot: T.info,
          ),
          KpiCard(
            label: '已完成成片',
            value: '$completed',
            unit: '条',
            foot: '含 10 分钟婚礼 · 3 分钟 MV',
            dot: T.success,
          ),
          KpiCard(
            label: '标准场景端到端',
            value: fmtNum(state.standardE2E, digits: 2),
            unit: 's',
            foot: '约 4× 实时（857s 素材）',
            dot: T.success,
          ),
          const KpiCard(
            label: '埋点覆盖率',
            value: '98.2',
            unit: '%',
            foot: '本机 Xeon ×2 · RTX 3070 8GB',
            dot: T.success,
          ),
        ];
        return Wrap(
          spacing: 12,
          runSpacing: 12,
          children: [for (final k in kpis) SizedBox(width: w, child: k)],
        );
      }),
      const SizedBox(height: 22),
      if (active != null) ...[
        SectionHead(
          title: '正在运行',
          action: '查看详情',
          onAction: () => state.nav('job', id: active.id),
        ),
        CardBox(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Row(children: [
                    IdCell(active.id, onTap: () => state.nav('job', id: active.id)),
                    const SizedBox(width: 10),
                    Pill.status(active.status),
                  ]),
                  const SizedBox(height: 5),
                  Text(active.instruction,
                      style: const TextStyle(fontSize: 12.5, color: T.muted),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis),
                ]),
              ),
              const SizedBox(width: 14),
              Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Text(
                    '阶段 ${active.status == 'queued' ? 0 : (active.currentStage + 1).clamp(1, kStages.length)} / ${kStages.length} · ${_stageName(active)}',
                    style: T.mono(size: 13, weight: FontWeight.w600)),
                const SizedBox(height: 3),
                Text('素材 ${active.source}',
                    style: T.tiny, overflow: TextOverflow.ellipsis),
              ]),
            ]),
            const SizedBox(height: 14),
            ProgressTrack(
              value: active.status == 'queued'
                  ? 0
                  : (active.currentStage + 1) / kStages.length,
              color: T.info,
            ),
          ]),
        ),
      ] else
        const Padding(
          padding: EdgeInsets.only(top: 6),
          child: CardBox(
            padding: EdgeInsets.all(16),
            child: EmptyState('当前无运行中的作业'),
          ),
        ),
      const SizedBox(height: 26),
      SectionHead(title: '最近作业', action: '全部记录', onAction: () => state.nav('runs')),
      CardBox(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
          child: DsTable(
            cols: const [
              DsCol('运行 ID', flex: 3),
              DsCol('素材', flex: 4),
              DsCol('目标', flex: 2),
              DsCol('状态', flex: 2),
              DsCol('端到端耗时', flex: 2, right: true),
              DsCol('降级', flex: 1, right: true),
              DsCol('创建时间', flex: 3, right: true),
            ],
            rows: [
              for (final j in recents)
                [
                  IdCell(j.id, onTap: () => state.nav('job', id: j.id)),
                  Cell(j.source, muted: true, maxWidth: 220),
                  Cell(j.target, mono: true),
                  Pill.status(j.status),
                  Cell(j.endToEnd != null ? '${fmtNum(j.endToEnd!)}s' : '—', mono: true),
                  j.degradations > 0
                      ? BadgeText('${j.degradations} 降级', tone: 'rule')
                      : const Cell('0', mono: true),
                  Cell(j.createdAt, faint: true),
                ],
            ],
          ),
        ),
      ),
    ]);
  }

  String _stageName(JobItem job) {
    if (job.status == 'queued') return '待开始';
    // current_stage 是 0 起的阶段索引（与后端 stages_advance 一致）
    final idx = job.currentStage.clamp(0, kStages.length - 1);
    return kStages[idx].name;
  }
}
