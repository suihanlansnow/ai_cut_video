import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';
import '../widgets/table.dart';

class RunsScreen extends StatefulWidget {
  const RunsScreen({super.key, required this.state});

  final AppState state;

  @override
  State<RunsScreen> createState() => _RunsScreenState();
}

class _RunsScreenState extends State<RunsScreen> {
  final _q = TextEditingController();
  String _status = 'all';

  @override
  void dispose() {
    _q.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final statuses = ['all', 'queued', 'running', 'completed', 'failed'];
    final jobs = widget.state.jobs.where((j) {
      final text = _q.text.trim();
      final matchQ = text.isEmpty ||
          j.id.contains(text) ||
          j.source.contains(text) ||
          j.instruction.contains(text);
      final matchS = _status == 'all' || j.status == _status;
      return matchQ && matchS;
    }).toList();

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Wrap(
        spacing: 10,
        runSpacing: 10,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Container(
            width: 300,
            height: 36,
            padding: const EdgeInsets.symmetric(horizontal: 10),
            decoration: BoxDecoration(
              color: T.surface,
              border: Border.all(color: T.border),
              borderRadius: BorderRadius.circular(T.radius),
            ),
            child: Row(children: [
              const Icon(Icons.search, size: 16, color: T.faint),
              const SizedBox(width: 7),
              Expanded(
                child: TextField(
                  controller: _q,
                  onChanged: (_) => setState(() {}),
                  style: const TextStyle(fontSize: 13),
                  decoration: const InputDecoration(
                    isDense: true,
                    border: InputBorder.none,
                    hintText: '搜索运行 ID / 素材 / 指令',
                    hintStyle: TextStyle(fontSize: 13, color: T.faint),
                  ),
                ),
              ),
            ]),
          ),
          for (final s in statuses)
            _Chip(
              label: s == 'all' ? '全部' : (statusMeta[s]?.label ?? s),
              active: _status == s,
              onTap: () => setState(() => _status = s),
            ),
        ],
      ),
      const SizedBox(height: 14),
      CardBox(
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
          child: DsTable(
            emptyText: '无匹配的作业',
            cols: const [
              DsCol('运行 ID', flex: 4),
              DsCol('素材', flex: 4),
              DsCol('任务', flex: 1),
              DsCol('来源', flex: 1),
              DsCol('状态', flex: 2),
              DsCol('目标', flex: 2),
              DsCol('端到端耗时', flex: 2, right: true),
              DsCol('降级', flex: 1, right: true),
              DsCol('创建时间', flex: 3, right: true),
              DsCol('操作', flex: 1, right: true),
            ],
            rows: [
              for (final j in jobs)
                [
                  IdCell(j.id, onTap: () => widget.state.nav('job', id: j.id)),
                  Cell(j.source, muted: true, maxWidth: 220),
                  BadgeText(j.noEdit ? '分析' : '出片', tone: j.noEdit ? 'default' : 'accent'),
                  BadgeText(_typeLabel(j.sourceType)),
                  Pill.status(j.status),
                  Cell(j.target, mono: true),
                  Cell(j.endToEnd != null ? '${fmtNum(j.endToEnd!)}s' : '—', mono: true),
                  j.degradations > 0 ? BadgeText('${j.degradations}', tone: 'rule') : const Cell('0', mono: true),
                  Cell(j.createdAt, faint: true),
                  AppButton(
                    label: '详情',
                    kind: 'ghost',
                    dense: true,
                    onTap: () => widget.state.nav('job', id: j.id),
                  ),
                ],
            ],
          ),
        ),
      ),
    ]);
  }

  String _typeLabel(String t) => switch (t) {
        'url' => '直链',
        'dvd' => 'DVD',
        _ => '本地',
      };
}

class _Chip extends StatelessWidget {
  const _Chip({required this.label, required this.active, required this.onTap});

  final String label;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Material(
        color: active ? T.fg : T.surface,
        borderRadius: BorderRadius.circular(999),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(999),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            decoration: BoxDecoration(
              border: Border.all(color: active ? T.fg : T.border),
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              label,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w500,
                color: active ? T.onAccent : T.muted,
              ),
            ),
          ),
        ),
      );
}
