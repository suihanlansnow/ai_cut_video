import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/player_dialog.dart';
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
              label: '预览原片',
              kind: 'secondary',
              dense: true,
              icon: Icons.play_circle_outline,
              onTap: () => previewSourceInApp(context, widget.state, s),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '用该素材出片',
              icon: Icons.add,
              dense: true,
              onTap: () => widget.state.openInEditor(s),
            ),
            const SizedBox(width: 8),
            PopupMenuButton<String>(
              tooltip: '重新分析（会覆盖现有分段）',
              padding: EdgeInsets.zero,
              itemBuilder: (_) => const [
                PopupMenuItem(value: 'auto', child: Text('重新分析 · 自动分段', style: TextStyle(fontSize: 12))),
                PopupMenuItem(value: 'speech', child: Text('重新分析 · 语音分段', style: TextStyle(fontSize: 12))),
                PopupMenuItem(value: 'visual', child: Text('重新分析 · 画面分段', style: TextStyle(fontSize: 12))),
              ],
              onSelected: (mode) => widget.state.analyzeSource(s, segmentMode: mode),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                decoration: BoxDecoration(
                  border: Border.all(color: T.border),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: const Row(mainAxisSize: MainAxisSize.min, children: [
                  Text('重新分析', style: TextStyle(fontSize: 12)),
                  SizedBox(width: 4),
                  Icon(Icons.arrow_drop_down, size: 16, color: T.faint),
                ]),
              ),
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
      const SectionHead(
        title: '分段与理解',
        sub: '自动分段结果 · 点星标打分，右侧「更多」可改摘要 / 合段 / 拆分 / 删除',
      ),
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
                  DsCol('预览', flex: 2),
                  DsCol('段', flex: 1),
                  DsCol('时间', flex: 2),
                  DsCol('时长', flex: 1, right: true),
                  DsCol('标题', flex: 2),
                  DsCol('理解摘要', flex: 5),
                  DsCol('角色', flex: 2),
                  DsCol('信号', flex: 2),
                  DsCol('覆盖', flex: 1, right: true),
                  DsCol('评分', flex: 2),
                  DsCol('更多', flex: 1),
                ],
                rows: [
                  for (final seg in segs)
                    [
                      _segThumb(seg),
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
                      _stars(seg),
                      _more(seg),
                    ],
                ],
              );
            },
          ),
        ),
      ),
    ]);
  }

  /// 分段缩略图：点一下在应用内只放这一段，右侧信息就是该段的文字描述。
  Widget _segThumb(SegmentItem seg) => Tooltip(
        message: '预览这一段 ${seg.time}',
        child: InkWell(
          onTap: () => previewSourceInApp(
            context,
            widget.state,
            widget.source,
            index: seg.idx,
            subtitle: '第 ${seg.idx + 1} 段 · ${seg.time}',
          ),
          borderRadius: BorderRadius.circular(4),
          child: ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: SizedBox(
              width: 56,
              height: 32,
              child: Stack(fit: StackFit.expand, children: [
                Image.network(
                  widget.state.api.thumbUrl(widget.source.id, index: seg.idx),
                  fit: BoxFit.cover,
                  // 切帧失败（直链 / DVD 分片）时退回占位图标，不影响其他信息
                  errorBuilder: (_, __, ___) => Container(
                    color: T.bg,
                    child: const Icon(Icons.movie_outlined, size: 14, color: T.faint),
                  ),
                ),
                Container(
                  color: Colors.black26,
                  alignment: Alignment.center,
                  child: const Icon(Icons.play_arrow_rounded, size: 16, color: Colors.white),
                ),
              ]),
            ),
          ),
        ),
      );

  /// 五颗星打分：再点当前分值可清零。
  Widget _stars(SegmentItem seg) => Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (var i = 1; i <= 5; i++)
            InkWell(
              onTap: () => _rate(seg, seg.rating == i ? 0 : i),
              borderRadius: BorderRadius.circular(4),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 1, vertical: 2),
                child: Icon(
                  i <= seg.rating ? Icons.star_rounded : Icons.star_border_rounded,
                  size: 13,
                  color: i <= seg.rating ? T.accent : T.faint,
                ),
              ),
            ),
        ],
      );

  Widget _more(SegmentItem seg) => PopupMenuButton<String>(
        tooltip: '纠正这一段',
        padding: EdgeInsets.zero,
        icon: const Icon(Icons.more_horiz, size: 16, color: T.faint),
        onSelected: (v) => _onAction(seg, v),
        itemBuilder: (_) => const [
          PopupMenuItem(value: 'edit', child: Text('编辑标题/摘要', style: TextStyle(fontSize: 12))),
          PopupMenuItem(value: 'merge', child: Text('与下一段合并', style: TextStyle(fontSize: 12))),
          PopupMenuItem(value: 'split', child: Text('按时间拆分', style: TextStyle(fontSize: 12))),
          PopupMenuItem(value: 'delete', child: Text('删除该段', style: TextStyle(fontSize: 12))),
        ],
      );

  void _reload(String sourceId) {
    setState(() => _segments = widget.state.loadSegments(sourceId));
  }

  Future<void> _rate(SegmentItem seg, int value) async {
    final ok = await widget.state.patchSegment(seg.sourceId, seg.idx, {'rating': value});
    if (ok && mounted) _reload(seg.sourceId);
  }

  Future<void> _onAction(SegmentItem seg, String action) async {
    if (action == 'edit') {
      await _edit(seg);
    } else if (action == 'merge') {
      await _merge(seg);
    } else if (action == 'split') {
      await _split(seg);
    } else if (action == 'delete') {
      await _delete(seg);
    }
  }

  Future<void> _edit(SegmentItem seg) async {
    final title = TextEditingController(text: seg.title);
    final summary = TextEditingController(text: seg.summary);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: T.surface,
        title: Text('编辑第 ${seg.idx.toString().padLeft(2, '0')} 段',
            style: const TextStyle(fontSize: 15)),
        content: SizedBox(
          width: 420,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(
              controller: title,
              decoration: const InputDecoration(labelText: '标题'),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: summary,
              maxLines: 4,
              decoration: const InputDecoration(labelText: '理解摘要'),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          TextButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('保存')),
        ],
      ),
    );
    if (ok != true) return;
    final done = await widget.state.patchSegment(
      seg.sourceId,
      seg.idx,
      {'title': title.text.trim(), 'summary': summary.text.trim()},
    );
    if (done && mounted) _reload(seg.sourceId);
  }

  /// 把本段与下一段合成一段：时间取首段起点到次段终点，摘要用分号拼接。
  Future<void> _merge(SegmentItem seg) async {
    final segs = await widget.state.loadSegments(seg.sourceId);
    final i = segs.indexWhere((s) => s.idx == seg.idx);
    if (i < 0 || i >= segs.length - 1) {
      widget.state.showToast('已经是最后一段，无法向后合并');
      return;
    }
    final next = segs[i + 1];
    final head = _span(seg.time);
    final tail = _span(next.time);
    final start = head?.$1 ?? 0.0;
    final end = tail?.$2 ?? (start + seg.dur + next.dur);
    final merged = seg.copyWith(
      time: '${_label(start)}–${_label(end)}',
      dur: seg.dur + next.dur,
      title: seg.title.isEmpty ? next.title : seg.title,
      summary: [seg.summary, next.summary].where((e) => e.isNotEmpty).join('；'),
    );
    final list = [...segs];
    list[i] = merged;
    list.removeAt(i + 1);
    final ok = await widget.state.replaceSegments(seg.sourceId, list);
    if (ok && mounted) _reload(seg.sourceId);
  }

  /// 按时间拆分：输入相对本段起点的偏移秒数。
  Future<void> _split(SegmentItem seg) async {
    final input = TextEditingController(text: fmtNum(seg.dur / 2));
    final offset = await showDialog<double>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: T.surface,
        title: Text('拆分第 ${seg.idx.toString().padLeft(2, '0')} 段',
            style: const TextStyle(fontSize: 15)),
        content: SizedBox(
          width: 360,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('该段 ${seg.time}（${fmtNum(seg.dur)}s），输入相对起点的拆分秒数',
                style: const TextStyle(fontSize: 12, color: T.muted)),
            const SizedBox(height: 10),
            TextField(
              controller: input,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(labelText: '偏移（秒）'),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('取消')),
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(double.tryParse(input.text.trim())),
            child: const Text('拆分'),
          ),
        ],
      ),
    );
    if (offset == null || offset <= 0 || offset >= seg.dur) {
      if (offset != null) widget.state.showToast('偏移需在 0 到 ${fmtNum(seg.dur)} 秒之间');
      return;
    }
    final segs = await widget.state.loadSegments(seg.sourceId);
    final i = segs.indexWhere((s) => s.idx == seg.idx);
    if (i < 0) return;
    final start = _span(seg.time)?.$1 ?? 0.0;
    final mid = start + offset;
    final first = seg.copyWith(
      time: '${_label(start)}–${_label(mid)}',
      dur: offset,
      summary: '${seg.summary}（前段）',
    );
    final second = seg.copyWith(
      time: '${_label(mid)}–${_label(start + seg.dur)}',
      dur: seg.dur - offset,
      summary: '${seg.summary}（后段）',
    );
    final list = [...segs];
    list[i] = first;
    list.insert(i + 1, second);
    final ok = await widget.state.replaceSegments(seg.sourceId, list);
    if (ok && mounted) _reload(seg.sourceId);
  }

  Future<void> _delete(SegmentItem seg) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: T.surface,
        title: const Text('删除分段', style: TextStyle(fontSize: 15)),
        content: Text('删除 ${seg.time}「${seg.title}」这一段？删除后可用「生成成片」重新分析生成。',
            style: const TextStyle(fontSize: 13, color: T.muted)),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          TextButton(onPressed: () => Navigator.of(ctx).pop(true), child: const Text('删除')),
        ],
      ),
    );
    if (ok != true) return;
    final done = await widget.state.deleteSegment(seg.sourceId, seg.idx);
    if (done && mounted) _reload(seg.sourceId);
  }

  /// 解析 `00:36–01:12` 这类时间标签，返回（起点秒，终点秒）。
  (double, double)? _span(String label) {
    final parts = label.split(RegExp(r'[–\-~—]')).map((e) => e.trim()).toList();
    if (parts.length != 2) return null;
    final a = _sec(parts[0]);
    final b = _sec(parts[1]);
    if (a == null || b == null || b <= a) return null;
    return (a, b);
  }

  double? _sec(String text) {
    final bits = text.split(':');
    if (bits.length != 2) return null;
    final m = double.tryParse(bits[0]);
    final s = double.tryParse(bits[1]);
    if (m == null || s == null) return null;
    return m * 60 + s;
  }

  String _label(double sec) {
    final total = sec.round();
    final m = total ~/ 60;
    final s = total % 60;
    return '${m.toString().padLeft(2, '0')}:${s.toString().padLeft(2, '0')}';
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
