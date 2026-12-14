import 'package:material_ui/material_ui.dart';

import '../data/api_client.dart';
import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class NewJobScreen extends StatefulWidget {
  const NewJobScreen({super.key, required this.state});

  final AppState state;

  @override
  State<NewJobScreen> createState() => _NewJobScreenState();
}

class _NewJobScreenState extends State<NewJobScreen> {
  late final TextEditingController _url =
      TextEditingController(text: widget.state.prefillPath ?? '');
  final _instruction = TextEditingController();
  final _duration = TextEditingController(text: '45');
  final _must = TextEditingController();
  String _ratio = '9:16';
  bool _noEdit = false;
  bool _narration = false;
  bool _touched = false;
  bool _submitting = false;
  String? _error;

  @override
  void dispose() {
    _url.dispose();
    _instruction.dispose();
    _duration.dispose();
    _must.dispose();
    super.dispose();
  }

  bool get _errUrl => _touched && _url.text.trim().isEmpty;
  bool get _errInst => _touched && _instruction.text.trim().isEmpty;

  Future<void> _submit() async {
    setState(() {
      _touched = true;
      _error = null;
    });
    if (_url.text.trim().isEmpty || _instruction.text.trim().isEmpty) return;
    setState(() => _submitting = true);
    final duration = int.tryParse(_duration.text.trim()) ?? 45;
    try {
      await widget.state.submitJob(
        source: _url.text.trim(),
        instruction: _instruction.text.trim(),
        targetDuration: duration.clamp(10, 900),
        ratio: _ratio,
        mustInclude: _must.text
            .split(RegExp(r'[,，]'))
            .map((e) => e.trim())
            .where((e) => e.isNotEmpty)
            .toList(),
        noEdit: _noEdit,
        narration: _narration,
      );
    } on ApiReject catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (e) {
      if (mounted) setState(() => _error = '提交失败：$e');
    } finally {
      // 无论成败都要结束「提交中」，否则按钮永久禁用
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final prefill = widget.state.prefillPath;
    return LayoutBuilder(builder: (context, c) {
      final narrow = c.maxWidth < 820;
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        CardBox(
          padding: const EdgeInsets.all(18),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (prefill != null) ...[
              Align(
                alignment: Alignment.centerLeft,
                child: Pill(
                  text: '已从素材库带入：$prefill',
                  fg: T.accentStrong,
                  bg: T.accentSoft,
                  dot: T.accent,
                ),
              ),
              const SizedBox(height: 14),
            ],
            const FieldLabel('素材地址',
                hint: '支持远程直链、本地路径、file:// 与 DVD 分片；回环地址自动绕过系统代理'),
            const SizedBox(height: 6),
            TextField(
              controller: _url,
              decoration: InputDecoration(
                hintText: 'http(s)://… 或本地路径 / file:///…',
                errorText: _errUrl ? '请输入素材地址' : null,
              ),
            ),
            const SizedBox(height: 14),
            const FieldLabel('剪辑指令', hint: '驱动叙事主线的剪辑意图'),
            const SizedBox(height: 6),
            TextField(
              controller: _instruction,
              minLines: 3,
              maxLines: 5,
              decoration: InputDecoration(
                hintText: '例如：讲清楚这个产品的卖点',
                errorText: _errInst ? '请输入剪辑指令' : null,
              ),
            ),
            const SizedBox(height: 14),
            if (narrow) ...[
              const FieldLabel('目标时长（秒）'),
              const SizedBox(height: 6),
              TextField(
                controller: _duration,
                keyboardType: TextInputType.number,
              ),
              const SizedBox(height: 14),
              const FieldLabel('画幅比例'),
              const SizedBox(height: 6),
              _ratioSelect(),
            ] else
              Row(children: [
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('目标时长（秒）'),
                    const SizedBox(height: 6),
                    TextField(controller: _duration, keyboardType: TextInputType.number),
                  ]),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    const FieldLabel('画幅比例'),
                    const SizedBox(height: 6),
                    _ratioSelect(),
                  ]),
                ),
              ]),
            const SizedBox(height: 14),
            const FieldLabel('必含要点', hint: '主线与时间轴校验会强制覆盖这些要点'),
            const SizedBox(height: 6),
            TextField(
              controller: _must,
              decoration: const InputDecoration(hintText: '逗号分隔的关键要点，例如：价格, 续航'),
            ),
            const SizedBox(height: 12),
            _CheckRow(
              value: _noEdit,
              label: '仅「拉取 + 分段 + 理解」，不出成片（--no-edit）',
              onChanged: (v) => setState(() {
                _noEdit = v;
                if (v) _narration = false;
              }),
            ),
            _CheckRow(
              value: _narration,
              enabled: !_noEdit,
              label: '生成旁白配音（edge-tts，可选）· 后端暂未启用，仅记录标记',
              onChanged: (v) => setState(() => _narration = v),
            ),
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
                label: _submitting ? '提交中…' : '提交作业',
                icon: Icons.play_arrow_rounded,
                onTap: _submitting ? null : _submit,
              ),
              const SizedBox(width: 10),
              AppButton(
                label: '清空',
                kind: 'secondary',
                onTap: () => setState(() {
                  _url.clear();
                  _instruction.clear();
                  _must.clear();
                  _touched = false;
                }),
              ),
            ]),
          ]),
        ),
        const SizedBox(height: 26),
        const SectionHead(title: '流水线预览', sub: '提交后按此顺序执行'),
        CardBox(
          child: Column(children: [
            for (var i = 0; i < kStages.length; i++)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 11),
                decoration: BoxDecoration(
                  border: Border(
                    bottom: BorderSide(
                      color: i == kStages.length - 1 ? Colors.transparent : T.border.withValues(alpha: 0.7),
                    ),
                  ),
                ),
                child: Row(children: [
                  SizedBox(
                    width: 30,
                    child: Text(i.toString().padLeft(2, '0'),
                        style: T.mono(size: 11.5, color: T.faint)),
                  ),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(kStages[i].name,
                          style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                      const SizedBox(height: 2),
                      Text(kStages[i].desc,
                          style: const TextStyle(fontSize: 11.5, color: T.faint, height: 1.45)),
                    ]),
                  ),
                  const SizedBox(width: 12),
                  Text('预算 ${kStages[i].budget}s',
                      style: T.mono(size: 11, color: T.faint)),
                  const SizedBox(width: 12),
                  const BudgetTrack(ratio: 0.02, width: 72),
                ]),
              ),
          ]),
        ),
      ]);
    });
  }

  Widget _ratioSelect() => DropdownButtonFormField<String>(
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

class _CheckRow extends StatelessWidget {
  const _CheckRow({
    required this.value,
    required this.label,
    required this.onChanged,
    this.enabled = true,
  });

  final bool value;
  final String label;
  final ValueChanged<bool> onChanged;
  final bool enabled;

  @override
  Widget build(BuildContext context) => Opacity(
        opacity: enabled ? 1 : 0.45,
        child: Row(children: [
          SizedBox(
            width: 18,
            height: 18,
            child: Checkbox(
              value: value,
              onChanged: enabled ? (v) => onChanged(v ?? false) : null,
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
              visualDensity: VisualDensity.compact,
            ),
          ),
          const SizedBox(width: 9),
          Flexible(
            child: Text(label, style: const TextStyle(fontSize: 13, color: T.fg)),
          ),
        ]),
      );
}
