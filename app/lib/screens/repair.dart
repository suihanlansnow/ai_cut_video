import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class _Candidate {
  _Candidate(this.job, this.desc);

  final JobItem job;
  final DescriptionRow desc;
}

class RepairScreen extends StatefulWidget {
  const RepairScreen({super.key, required this.state});

  final AppState state;

  @override
  State<RepairScreen> createState() => _RepairScreenState();
}

class _RepairScreenState extends State<RepairScreen> {
  double _threshold = 0.7;
  final Set<String> _selected = {};
  int? _fixedCount;

  String _key(_Candidate c) => '${c.job.id}#${c.desc.idx}';

  List<_Candidate> get _candidates {
    final list = <_Candidate>[];
    for (final j in widget.state.jobs) {
      for (final d in j.descriptions) {
        if (d.coverage < _threshold) list.add(_Candidate(j, d));
      }
    }
    list.sort((a, b) => a.desc.coverage.compareTo(b.desc.coverage));
    return list;
  }

  Future<void> _run() async {
    final selected = _candidates.where((c) => _selected.contains(_key(c))).toList();
    var fixed = 0;
    var failed = 0;
    final byJob = <String, List<int>>{};
    for (final c in selected) {
      byJob.putIfAbsent(c.job.id, () => []).add(c.desc.idx);
    }
    for (final e in byJob.entries) {
      final job = widget.state.jobById(e.key);
      if (job == null) continue;
      final n = await widget.state.repairDescriptions(
        job,
        e.value,
        threshold: _threshold,
      );
      if (n == null) {
        failed++;
      } else {
        fixed += n;
      }
    }
    if (!mounted) return;
    setState(() {
      _selected.clear();
      _fixedCount = fixed;
    });
    widget.state.showToast(
      failed == 0
          ? '已重写 $fixed 处分段描述'
          : '失败 $failed 个作业：后端未连接或缺少该作业产物',
    );
  }

  @override
  Widget build(BuildContext context) {
    final candidates = _candidates;
    final lowAll = widget.state.jobs
        .expand((j) => j.descriptions.map((d) => (j, d)))
        .where((e) => e.$2.coverage < _threshold)
        .length;

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Row(children: [
            Expanded(
              child: Text(
                '定点重写低覆盖率的分段描述，不重跑 ASR。覆盖前会自动备份为 descriptions.before_repair.json。',
                style: TextStyle(fontSize: 12, color: T.muted, height: 1.55),
              ),
            ),
          ]),
          const SizedBox(height: 14),
          Row(children: [
            const Text('覆盖率阈值', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
            const SizedBox(width: 12),
            for (final t in [0.5, 0.7, 0.9])
              Padding(
                padding: const EdgeInsets.only(right: 6),
                child: InkWell(
                  onTap: () => setState(() {
                    _threshold = t;
                    _selected.clear();
                  }),
                  borderRadius: BorderRadius.circular(999),
                  child: Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: _threshold == t ? T.fg : T.surface,
                      border: Border.all(color: _threshold == t ? T.fg : T.border),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      '$t',
                      style: T.mono(
                        size: 11.5,
                        color: _threshold == t ? T.onAccent : T.muted,
                      ),
                    ),
                  ),
                ),
              ),
            const SizedBox(width: 8),
            Text('当前命中 $lowAll 段',
                style: const TextStyle(fontSize: 12, color: T.faint)),
            const Spacer(),
            AppButton(
              label: '全选',
              kind: 'secondary',
              dense: true,
              onTap: () => setState(() {
                _selected
                  ..clear()
                  ..addAll(candidates.map(_key));
              }),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '重写选中（${_selected.length}）',
              icon: Icons.auto_fix_high_outlined,
              dense: true,
              onTap: _selected.isEmpty ? null : _run,
            ),
          ]),
          if (_fixedCount != null) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: T.successSoft,
                borderRadius: BorderRadius.circular(T.radius),
              ),
              child: Row(children: [
                const Icon(Icons.check_circle_outline, size: 15, color: T.success),
                const SizedBox(width: 8),
                Text(
                  '本轮已修复 $_fixedCount 处，覆盖率已回写到 descriptions.json；'
                  '后端可执行 main.py repair --run-id <id> 完成实际重写',
                  style: const TextStyle(fontSize: 12, color: T.success),
                ),
              ]),
            ),
          ],
        ]),
      ),
      const SizedBox(height: 16),
      SectionHead(
        title: '待修复分段',
        sub: '按覆盖率升序',
        action: candidates.isEmpty ? null : '清空选择',
        onAction: () => setState(_selected.clear),
      ),
      CardBox(
        child: candidates.isEmpty
            ? const EmptyState('当前阈值下没有低于标准的描述段')
            : Column(children: [
                for (var i = 0; i < candidates.length; i++)
                  _row(candidates[i], last: i == candidates.length - 1),
              ]),
      ),
    ]);
  }

  Widget _row(_Candidate c, {required bool last}) {
    final k = _key(c);
    final checked = _selected.contains(k);
    return InkWell(
      onTap: () => setState(() {
        if (!checked) {
          _selected.add(k);
        } else {
          _selected.remove(k);
        }
      }),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
        decoration: BoxDecoration(
          border: Border(
            bottom: BorderSide(color: last ? Colors.transparent : T.border.withValues(alpha: 0.7)),
          ),
        ),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(
            width: 18,
            height: 18,
            child: Checkbox(
              value: checked,
              onChanged: (v) => setState(() {
                if (v == true) {
                  _selected.add(k);
                } else {
                  _selected.remove(k);
                }
              }),
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
              visualDensity: VisualDensity.compact,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Mono('${c.job.id} · seg${c.desc.idx.toString().padLeft(4, '0')}',
                    size: 11.5, color: T.accentStrong, weight: FontWeight.w600),
                const SizedBox(width: 8),
                Text(c.desc.time, style: T.mono(size: 11, color: T.faint)),
                const SizedBox(width: 8),
                BadgeText('coverage ${c.desc.coverage.toStringAsFixed(2)}', tone: 'rule'),
              ]),
              const SizedBox(height: 3),
              Text(c.desc.summary,
                  style: const TextStyle(fontSize: 12.5, color: T.muted, height: 1.45)),
            ]),
          ),
        ]),
      ),
    );
  }
}
