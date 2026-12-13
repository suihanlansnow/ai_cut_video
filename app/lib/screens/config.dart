import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class ConfigScreen extends StatefulWidget {
  const ConfigScreen({super.key, required this.state});

  final AppState state;

  @override
  State<ConfigScreen> createState() => _ConfigScreenState();
}

class _ConfigScreenState extends State<ConfigScreen> {
  final Map<String, String> _edits = {};

  @override
  Widget build(BuildContext context) {
    final groups = <String, List<int>>{};
    for (var i = 0; i < widget.state.config.length; i++) {
      final f = widget.state.config[i];
      groups.putIfAbsent(f.group, () => []).add(i);
    }

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: T.surface,
          border: Border.all(color: T.border),
          borderRadius: BorderRadius.circular(T.radius),
        ),
        child: Row(children: [
          const Icon(Icons.info_outline, size: 15, color: T.faint),
          const SizedBox(width: 8),
          const Expanded(
            child: Text(
              '修改写入本地 SQLite；如需让后端生效，请同步到 .env 或启动参数（环境变量 AICUT_* 优先生效）',
              style: TextStyle(fontSize: 12, color: T.muted),
            ),
          ),
          if (_edits.isNotEmpty) ...[
            const SizedBox(width: 10),
            BadgeText('${_edits.length} 处待保存', tone: 'accent'),
            const SizedBox(width: 8),
            AppButton(
              label: '保存修改',
              icon: Icons.save_outlined,
              dense: true,
              onTap: () async {
                await widget.state.saveConfigValues(Map.of(_edits));
                if (!mounted) return;
                setState(_edits.clear);
                widget.state.showToast('配置已保存到本地');
              },
            ),
          ],
        ]),
      ),
      const SizedBox(height: 14),
      for (final entry in groups.entries) ...[
        SectionHead(title: entry.key),
        CardBox(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
          child: Column(children: [
            for (var k = 0; k < entry.value.length; k++)
              _fieldRow(widget.state.config[entry.value[k]],
                  last: k == entry.value.length - 1),
          ]),
        ),
        const SizedBox(height: 16),
      ],
    ]);
  }

  Widget _fieldRow(ConfigField field, {required bool last}) {
    final key = field.key;
    final isBool = field.type == 'bool';
    final value = _edits[key] ?? field.value;
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 10),
      decoration: BoxDecoration(
        border: Border(
          bottom: BorderSide(color: last ? Colors.transparent : T.border.withValues(alpha: 0.7)),
        ),
      ),
      child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
        Expanded(
          flex: 3,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(field.label,
                style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
            const SizedBox(height: 2),
            Text(key, style: T.mono(size: 10.5, color: T.faint)),
          ]),
        ),
        const SizedBox(width: 12),
        SizedBox(
          width: 84,
          child: BadgeText(field.env, tone: 'default'),
        ),
        const SizedBox(width: 12),
        Expanded(
          flex: 4,
          child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
            if (isBool)
              Switch(
                value: value == 'true',
                activeThumbColor: T.accentStrong,
                onChanged: (v) => setState(() => _edits[key] = v ? 'true' : 'false'),
              )
            else
              SizedBox(
                height: 34,
                child: TextFormField(
                  key: ValueKey('${field.key}_$value'),
                  initialValue: value,
                  style: T.mono(size: 12.5),
                  textAlign: TextAlign.right,
                  onChanged: (v) => setState(() => _edits[key] = v),
                  decoration: const InputDecoration(
                    isDense: true,
                    contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                    fillColor: T.bg,
                    filled: true,
                  ),
                ),
              ),
            if (field.desc.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 3),
                child: Text(field.desc, style: const TextStyle(fontSize: 10.5, color: T.faint)),
              ),
          ]),
        ),
      ]),
    );
  }
}
