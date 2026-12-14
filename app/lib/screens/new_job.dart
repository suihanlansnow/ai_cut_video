import 'package:material_ui/material_ui.dart';

import '../data/api_client.dart';
import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';

/// 生成成片：选素材 → 选参与分段 → 选形式 → 出片。
///
/// 素材的分段与分析结果来自「素材分析」，这里不再重跑接入/ASR/分段/理解，
/// 成片提示词完全建立在已有分段描述之上。
class NewJobScreen extends StatefulWidget {
  const NewJobScreen({super.key, required this.state});

  final AppState state;

  @override
  State<NewJobScreen> createState() => _NewJobScreenState();
}

class _NewJobScreenState extends State<NewJobScreen> {
  final _instruction = TextEditingController();
  final _duration = TextEditingController(text: '45');
  final _must = TextEditingController();
  String _ratio = '9:16';
  String _template = 'auto';
  bool _submitting = false;
  String? _error;

  SourceItem? _source;
  List<SegmentItem> _segments = const [];
  final Set<int> _picked = {};
  bool _loading = false;

  @override
  void initState() {
    super.initState();
    _source = _initialSource();
    if (_source != null) _loadSegments();
  }

  @override
  void dispose() {
    _instruction.dispose();
    _duration.dispose();
    _must.dispose();
    super.dispose();
  }

  SourceItem? _initialSource() {
    final mine = widget.state.sourceById(widget.state.prefillSourceId);
    if (mine != null) return mine;
    final list = widget.state.sources;
    if (list.isEmpty) return null;
    for (final s in list) {
      if (s.analyzed) return s;
    }
    return list.first;
  }

  Future<void> _loadSegments() async {
    final src = _source;
    if (src == null) return;
    setState(() => _loading = true);
    final list = await widget.state.loadSegments(src.id);
    if (!mounted) return;
    setState(() {
      _segments = list;
      _picked
        ..clear()
        ..addAll(list.map((e) => e.idx));
      _loading = false;
    });
  }

  void _pickSource(SourceItem? src) {
    if (src == null) return;
    setState(() {
      _source = src;
      _segments = const [];
      _picked.clear();
      _error = null;
    });
    _loadSegments();
  }

  double get _pickedDuration => _segments
      .where((s) => _picked.contains(s.idx))
      .fold(0.0, (sum, s) => sum + s.dur);

  Future<void> _submit() async {
    final src = _source;
    setState(() => _error = null);
    if (src == null) {
      setState(() => _error = '请先选择素材');
      return;
    }
    if (!src.analyzed) {
      setState(() => _error = '该素材还没有分析结果，请先分析');
      return;
    }
    if (_picked.isEmpty) {
      setState(() => _error = '至少选中一个分段');
      return;
    }
    setState(() => _submitting = true);
    final duration = int.tryParse(_duration.text.trim()) ?? 45;
    final indexes = _picked.toList()..sort();
    try {
      await widget.state.submitJob(
        source: src.path,
        sourceId: src.id,
        segmentIndexes: indexes,
        instruction: _instruction.text.trim(),
        targetDuration: duration.clamp(10, 900),
        ratio: _ratio,
        mustInclude: _must.text
            .split(RegExp(r'[,，]'))
            .map((e) => e.trim())
            .where((e) => e.isNotEmpty)
            .toList(),
        noEdit: false,
        narration: false,
        template: _template,
      );
    } on ApiReject catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) setState(() => _error = '提交失败：$e');
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final narrow = c.maxWidth < 820;
      final sources = widget.state.sources;
      if (sources.isEmpty) {
        return CardBox(
          padding: const EdgeInsets.all(18),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const EmptyState('素材库还是空的，先接入一个源视频再做分析'),
            const SizedBox(height: 10),
            AppButton(
              label: '去素材库',
              icon: Icons.video_library_outlined,
              onTap: () => widget.state.nav('media'),
            ),
          ]),
        );
      }
      final src = _source;
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        CardBox(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            _title('选择素材', '出片复用该素材已有的分段与理解结果，不再重跑分析'),
            const SizedBox(height: 10),
            Row(children: [
              Expanded(child: _sourceSelect(sources)),
              const SizedBox(width: 10),
              if (src != null)
                src.analyzed
                    ? Pill(
                        text: '已分析 · ${src.segmentsTotal} 段',
                        fg: T.success,
                        bg: T.successSoft,
                        dot: T.success,
                      )
                    : Pill(text: '未分析', fg: T.muted, bg: T.fgSoft, dot: T.faint),
            ]),
            if (src != null) ...[
              const SizedBox(height: 6),
              Text(src.path, style: T.mono(size: 11, color: T.faint)),
              if (!src.analyzed) ...[
                const SizedBox(height: 10),
                _analyzePanel(src),
              ],
            ],
          ]),
        ),
        if (src != null && src.analyzed) ...[
          const SizedBox(height: 10),
          _segmentCard(),
        ],
        const SizedBox(height: 10),
        CardBox(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            _title('出片设置', null),
            const SizedBox(height: 10),
            if (narrow) ...[
              FieldLabel('成片形式', hint: _templateHint),
              const SizedBox(height: 6),
              _templateSelect(),
              const SizedBox(height: 12),
              const FieldLabel('目标时长（秒）'),
              const SizedBox(height: 6),
              TextField(controller: _duration, keyboardType: TextInputType.number),
              const SizedBox(height: 12),
              const FieldLabel('画幅比例'),
              const SizedBox(height: 6),
              _ratioSelect(),
            ] else
              // 标签下的说明行高不同，用底对齐保证三个控件在同一水平线
              Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Expanded(
                  flex: 3,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    FieldLabel('成片形式', hint: _templateHint),
                    const SizedBox(height: 6),
                    _templateSelect(),
                  ]),
                ),
                const SizedBox(width: 14),
                Expanded(
                  flex: 1,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('目标时长（秒）'),
                    const SizedBox(height: 6),
                    TextField(controller: _duration, keyboardType: TextInputType.number),
                  ]),
                ),
                const SizedBox(width: 14),
                Expanded(
                  flex: 2,
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('画幅比例'),
                    const SizedBox(height: 6),
                    _ratioSelect(),
                  ]),
                ),
              ]),
            const SizedBox(height: 12),
            if (narrow) ...[
              const FieldLabel('补充说明（可选）', hint: '在形式方向之外再加要求，不填也能出片'),
              const SizedBox(height: 6),
              _instructionField(),
              const SizedBox(height: 12),
              const FieldLabel('必含要点', hint: '主线与时间轴校验会强制覆盖这些要点'),
              const SizedBox(height: 6),
              _mustField(),
            ] else
              Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('补充说明（可选）', hint: '在形式方向之外再加要求，不填也能出片'),
                    const SizedBox(height: 6),
                    _instructionField(),
                  ]),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('必含要点', hint: '主线与时间轴校验会强制覆盖这些要点'),
                    const SizedBox(height: 6),
                    _mustField(),
                  ]),
                ),
              ]),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Icon(Icons.error_outline, size: 14, color: T.danger),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(_error!, style: const TextStyle(fontSize: 12, color: T.danger)),
                ),
              ]),
            ],
            const SizedBox(height: 14),
            Row(children: [
              AppButton(
                label: _submitting ? '生成中…' : '开始出片',
                icon: Icons.play_arrow_rounded,
                onTap: _submitting ? null : _submit,
              ),
              const SizedBox(width: 10),
              AppButton(
                label: '重置',
                kind: 'secondary',
                onTap: () => setState(() {
                  _instruction.clear();
                  _must.clear();
                  _duration.text = '45';
                  _ratio = '9:16';
                  _template = 'auto';
                  _picked
                    ..clear()
                    ..addAll(_segments.map((e) => e.idx));
                  _error = null;
                }),
              ),
            ]),
          ]),
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(
            color: T.bg,
            border: Border.all(color: T.border),
            borderRadius: BorderRadius.circular(6),
          ),
          child: const Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Icon(Icons.alt_route_rounded, size: 14, color: T.faint),
            SizedBox(width: 7),
            Expanded(
              child: Text(
                '复用素材分析产物：跳过 素材接入 / 视频探测 / 音频解析 / 镜头切分 / 语音识别 / 语义分段 / 分段理解，'
                '只跑 叙事主线 → 召回 → 时间轴 → 成片合成。',
                style: TextStyle(fontSize: 11.5, color: T.muted, height: 1.5),
              ),
            ),
          ]),
        ),
      ]);
    });
  }

  Widget _title(String text, String? sub) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(text, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
          if (sub != null) ...[
            const SizedBox(height: 2),
            Text(sub, style: const TextStyle(fontSize: 11.5, color: T.faint, height: 1.45)),
          ],
        ],
      );

  Widget _sourceSelect(List<SourceItem> sources) => DropdownButtonFormField<String>(
        key: ValueKey('source-${_source?.id ?? ''}'),
        initialValue: _source?.id,
        isExpanded: true,
        decoration: const InputDecoration(hintText: '选择已接入的素材'),
        items: [
          for (final s in sources)
            DropdownMenuItem(
              value: s.id,
              child: Text(
                '${s.name}${s.analyzed ? '' : '（未分析）'}',
                overflow: TextOverflow.ellipsis,
              ),
            ),
        ],
        onChanged: (id) => _pickSource(widget.state.sourceById(id)),
      );

  /// 未分析时的就地入口：不跳页，直接提交一次「只分析」作业。
  Widget _analyzePanel(SourceItem src) => Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: T.bg,
          border: Border.all(color: T.border),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(children: [
          const Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('该素材还没有分析结果',
                  style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
              SizedBox(height: 2),
              Text(
                '出片需要先跑「探测 → 语音识别 → 语义分段 → 分段理解」',
                style: TextStyle(fontSize: 11.5, color: T.muted),
              ),
            ]),
          ),
          const SizedBox(width: 10),
          AppButton(
            label: '先分析',
            icon: Icons.auto_awesome_outlined,
            dense: true,
            onTap: () => widget.state.analyzeSource(src),
          ),
        ]),
      );

  /// 分段多选：高度随内容收缩（少量分段不留空白），超过上限再内部滚动。
  Widget _segmentCard() {
    if (_loading) {
      return const CardBox(
        padding: EdgeInsets.symmetric(vertical: 26),
        child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
      );
    }
    if (_segments.isEmpty) {
      return const CardBox(
        padding: EdgeInsets.all(16),
        child: Text('该素材没有分段记录，可在素材详情重新分析',
            style: TextStyle(fontSize: 12, color: T.muted)),
      );
    }
    return CardBox(
      padding: const EdgeInsets.all(16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              const Text('参与出片的分段',
                  style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
              const SizedBox(height: 2),
              Text(
                '已选 ${_picked.length}/${_segments.length} 段 · 约 ${fmtNum(_pickedDuration)}s',
                style: const TextStyle(fontSize: 11.5, color: T.faint),
              ),
            ]),
          ),
          AppButton(
            label: '全选',
            kind: 'ghost',
            dense: true,
            onTap: () => setState(() => _picked.addAll(_segments.map((e) => e.idx))),
          ),
          AppButton(
            label: '清空',
            kind: 'ghost',
            dense: true,
            onTap: () => setState(_picked.clear),
          ),
        ]),
        const SizedBox(height: 8),
        Container(
          decoration: BoxDecoration(
            border: Border.all(color: T.border),
            borderRadius: BorderRadius.circular(8),
          ),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 232),
            child: ListView.separated(
              shrinkWrap: true,
              padding: EdgeInsets.zero,
              itemCount: _segments.length,
              separatorBuilder: (_, __) =>
                  Divider(height: 1, color: T.border.withValues(alpha: 0.7)),
              itemBuilder: (_, i) => _segmentRow(_segments[i]),
            ),
          ),
        ),
      ]),
    );
  }

  Widget _instructionField() => TextField(
        controller: _instruction,
        minLines: 1,
        maxLines: 2,
        decoration: const InputDecoration(hintText: '例如：突出价格与续航，结尾留一句号召'),
      );

  Widget _mustField() => TextField(
        controller: _must,
        decoration: const InputDecoration(hintText: '逗号分隔，例如：价格, 续航'),
      );

  Widget _segmentRow(SegmentItem seg) {
    final on = _picked.contains(seg.idx);
    return InkWell(
      onTap: () => setState(() {
        if (on) {
          _picked.remove(seg.idx);
        } else {
          _picked.add(seg.idx);
        }
      }),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(
            width: 20,
            height: 20,
            child: Checkbox(
              value: on,
              onChanged: (_) => setState(() {
                if (on) {
                  _picked.remove(seg.idx);
                } else {
                  _picked.add(seg.idx);
                }
              }),
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
              visualDensity: VisualDensity.compact,
            ),
          ),
          const SizedBox(width: 8),
          SizedBox(
            width: 84,
            child: Text(seg.time, style: T.mono(size: 11, color: T.muted)),
          ),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(
                seg.title.isEmpty ? '片段 ${seg.idx.toString().padLeft(2, '0')}' : seg.title,
                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
              if (seg.summary.isNotEmpty) ...[
                const SizedBox(height: 2),
                Text(
                  seg.summary,
                  style: const TextStyle(fontSize: 11, color: T.muted, height: 1.4),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
              ],
            ]),
          ),
          const SizedBox(width: 10),
          Text('${fmtNum(seg.dur)}s', style: T.mono(size: 11)),
          const SizedBox(width: 8),
          Text(
            '覆盖 ${seg.coverage.toStringAsFixed(2)}',
            style: T.mono(size: 10.5, color: seg.coverage >= 0.7 ? T.success : T.faint),
          ),
          if (seg.rating > 0) ...[
            const SizedBox(width: 8),
            Text('★${seg.rating}', style: T.mono(size: 11, color: T.accent)),
          ],
        ]),
      ),
    );
  }

  String get _templateHint =>
      kTemplates.firstWhere((t) => t.key == _template, orElse: () => kTemplates.first).hint;

  Widget _templateSelect() => DropdownButtonFormField<String>(
        key: ValueKey('template-$_template'),
        initialValue: _template,
        items: [
          for (final t in kTemplates)
            DropdownMenuItem(value: t.key, child: Text(t.label)),
        ],
        onChanged: (v) => setState(() => _template = v ?? 'auto'),
      );

  Widget _ratioSelect() => DropdownButtonFormField<String>(
        key: ValueKey('ratio-$_ratio'),
        initialValue: _ratio,
        items: const [
          DropdownMenuItem(value: '9:16', child: Text('9:16 · 竖屏')),
          DropdownMenuItem(value: '16:9', child: Text('16:9 · 横屏')),
          DropdownMenuItem(value: '1:1', child: Text('1:1 · 方形')),
          DropdownMenuItem(value: '4:3', child: Text('4:3 · 传统')),
        ],
        onChanged: (v) => setState(() => _ratio = v ?? '9:16'),
      );
}
