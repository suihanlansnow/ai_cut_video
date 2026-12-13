import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';
import '../widgets/table.dart';

class StatsScreen extends StatelessWidget {
  const StatsScreen({super.key, required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final stats = [...state.stats]..sort((a, b) => b.p95.compareTo(a.p95));
    final maxP95 = stats.isEmpty ? 1.0 : stats.first.p95;

    return LayoutBuilder(builder: (context, c) {
      final narrow = c.maxWidth < 980;
      final left = CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const SectionHead(title: '分阶段耗时 · p95', sub: '按降序'),
          for (final s in stats)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 5),
              child: Row(children: [
                SizedBox(
                  width: 88,
                  child: Text(s.label,
                      style: const TextStyle(fontSize: 12, color: T.muted),
                      overflow: TextOverflow.ellipsis),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: ProgressTrack(value: s.p95 / maxP95, color: T.accent, height: 8),
                ),
                const SizedBox(width: 10),
                SizedBox(
                  width: 96,
                  child: Text.rich(
                    TextSpan(children: [
                      TextSpan(
                        text: '${fmtNum(s.p95)}s ',
                        style: T.mono(size: 11.5, weight: FontWeight.w600),
                      ),
                      TextSpan(
                        text: '/ p50 ${fmtNum(s.p50)}s',
                        style: const TextStyle(fontSize: 10.5, color: T.faint),
                      ),
                    ]),
                    textAlign: TextAlign.right,
                  ),
                ),
              ]),
            ),
        ]),
      );

      const right = Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        CardBox(
          padding: EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SectionHead(title: '实测性能'),
            KvRow('标准场景（857s TED）', '端到端 215.33s'),
            KvRow('ASR 实时比 RTF', '0.119（≈8.4×）'),
            KvRow('识别规模', '2401 词 / 202 句块'),
            KvRow('分段', '54 段 · 均长 15.9s'),
            KvRow('描述吞吐', '46.9 tok/s'),
            KvRow('覆盖率均值', '1.00 · 降级 0'),
          ]),
        ),
        SizedBox(height: 12),
        CardBox(
          padding: EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            SectionHead(title: '长素材场景'),
            KvRow('婚庆 DVD（3614s）', '253 切点'),
            KvRow('VOB → 章节', '3 → 30 章'),
            KvRow('10 分钟成片', '22 段 · 689MB'),
            KvRow('5:58 故事版', '26 段 · 358s'),
          ]),
        ),
      ]);

      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (narrow) ...[left, const SizedBox(height: 12), right] else
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(flex: 2, child: left),
            const SizedBox(width: 12),
            const Expanded(child: right),
          ]),
        const SizedBox(height: 14),
        CardBox(
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
            child: DsTable(
              cols: const [
                DsCol('环节', flex: 3),
                DsCol('样本', flex: 1, right: true),
                DsCol('p50', flex: 2, right: true),
                DsCol('p95', flex: 2, right: true),
                DsCol('最大', flex: 2, right: true),
              ],
              rows: [
                for (final s in stats)
                  [
                    Cell(s.label, muted: true),
                    const Cell('—', mono: true),
                    Cell('${fmtNum(s.p50)}s', mono: true),
                    Cell('${fmtNum(s.p95)}s', mono: true),
                    Cell('${fmtNum(s.max)}s', mono: true),
                  ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        const Text(
          '数据来源：runs/*/latency.json 与 trace.jsonl 聚合（main.py stats --last 50）',
          style: TextStyle(fontSize: 11.5, color: T.faint),
        ),
      ]);
    });
  }
}
