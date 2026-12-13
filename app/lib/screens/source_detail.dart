import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';
import '../widgets/table.dart';

class SourceDetailScreen extends StatefulWidget {
  const SourceDetailScreen({super.key, required this.state, required this.source});

  final AppState state;
  final SourceItem source;

  @override
  State<SourceDetailScreen> createState() => _SourceDetailScreenState();
}

class _SourceDetailScreenState extends State<SourceDetailScreen> {
  late Future<List<SegmentItem>> _segments;

  @override
  void initState() {
    super.initState();
    _segments = widget.state.loadSegments(widget.source.id);
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.source;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Row(children: [
                Text(s.name,
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
                const SizedBox(width: 10),
                BadgeText(s.typeLabel, tone: s.type == 'dvd' ? 'rule' : 'accent'),
                const SizedBox(width: 8),
                Pill(
                  text: s.status == 'parsed' ? '已解析' : '待处理',
                  fg: s.status == 'parsed' ? T.success : T.muted,
                  bg: s.status == 'parsed' ? T.successSoft : T.fgSoft,
                  dot: s.status == 'parsed' ? T.success : T.faint,
                ),
              ]),
            ),
            AppButton(
              label: '用该素材新建',
              icon: Icons.add,
              dense: true,
              onTap: () => widget.state.openInEditor(s.path),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '移除',
              kind: 'secondary',
              dense: true,
              icon: Icons.delete_outline,
              onTap: () => _confirmRemove(s),
            ),
          ]),
          const SizedBox(height: 6),
          Text(s.path, style: T.mono(size: 11.5, color: T.faint)),
          const SizedBox(height: 14),
          Wrap(spacing: 34, runSpacing: 12, children: [
            _kv('时长', s.durLabel),
            _kv('分辨率', s.res),
            _kv('帧率', '${s.fps} fps'),
            _kv('体积', s.sizeLabel),
            _kv('音轨', s.audio),
            _kv('语种', s.lang),
            _kv('镜头切点', s.shots?.toString() ?? '—'),
            _kv('分段数', '${s.segmentsTotal}'),
            _kv('平均段长', s.avgSeg != null ? '${fmtNum(s.avgSeg!)}s' : '—'),
            if (s.asrWords != null) _kv('ASR 词数', '${s.asrWords}'),
            if (s.asrBlocks != null) _kv('句块', '${s.asrBlocks}'),
            if (s.asrRtf != null) _kv('RTF', s.asrRtf!.toStringAsFixed(3)),
          ]),
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(color: T.bg, borderRadius: BorderRadius.circular(6)),
            child: Row(children: [
              const Icon(Icons.info_outline, size: 14, color: T.faint),
              const SizedBox(width: 7),
              Expanded(
                child: Text(s.note, style: const TextStyle(fontSize: 11.5, color: T.muted)),
              ),
            ]),
          ),
        ]),
      ),
      const SizedBox(height: 16),
      const SectionHead(title: '分段与理解', sub: '六信号边界分 + LLM 描述 + 覆盖率校验'),
      CardBox(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
          child: FutureBuilder<List<SegmentItem>>(
            future: _segments,
            builder: (context, snap) {
              if (!snap.hasData) {
                return const Padding(
                  padding: EdgeInsets.symmetric(vertical: 40),
                  child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
                );
              }
              final segs = snap.data!;
              if (segs.isEmpty) return const EmptyState('该素材还没有分段记录');
              return DsTable(
                cols: const [
                  DsCol('段', flex: 1),
                  DsCol('时间', flex: 2),
                  DsCol('时长', flex: 1, right: true),
                  DsCol('标题', flex: 2),
                  DsCol('理解摘要', flex: 5),
                  DsCol('角色', flex: 2),
                  DsCol('信号', flex: 3),
                  DsCol('覆盖', flex: 1, right: true),
                ],
                rows: [
                  for (final seg in segs)
                    [
                      Mono(seg.idx.toString().padLeft(2, '0'), size: 11, color: T.faint),
                      Mono(seg.time, size: 11, color: T.muted),
                      Mono('${fmtNum(seg.dur)}s', size: 11),
                      Cell(seg.title),
                      Cell(seg.summary, muted: true),
                      Wrap(spacing: 4, children: [
                        for (final r in seg.roles.take(2)) BadgeText(r, tone: 'default'),
                      ]),
                      Mono(_signals(seg.signals), size: 10.5, color: T.faint),
                      BadgeText(seg.coverage.toStringAsFixed(2),
                          tone: seg.coverage >= 0.7 ? 'accent' : 'rule'),
                    ],
                ],
              );
            },
          ),
        ),
      ),
    ]);
  }

  String _signals(Map<String, double> s) {
    final parts = <String>[];
    for (final e in s.entries) {
      if (e.value >= 0.5) parts.add('${e.key} ${e.value.toStringAsFixed(2)}');
    }
    return parts.isEmpty ? '—' : parts.take(3).join(' · ');
  }

  Widget _kv(String k, String v) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(k, style: const TextStyle(fontSize: 10.5, color: T.faint)),
        const SizedBox(height: 2),
        Text(v, style: T.mono(size: 12, weight: FontWeight.w500)),
      ]);

  Future<void> _confirmRemove(SourceItem s) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: T.surface,
        title: const Text('移除素材', style: TextStyle(fontSize: 15)),
        content: Text('将从本地素材库移除 ${s.name}（不影响磁盘上的原文件）。',
            style: const TextStyle(fontSize: 13, color: T.muted)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('移除')),
        ],
      ),
    );
    if (ok == true) await widget.state.removeSource(s.id);
  }
}
