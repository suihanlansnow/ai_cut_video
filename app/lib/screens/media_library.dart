import 'dart:io';

import 'package:material_ui/material_ui.dart';

import '../data/file_dialog.dart';
import '../data/models.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';
import '../widgets/player_dialog.dart';
import '../widgets/primitives.dart';

class MediaLibraryScreen extends StatelessWidget {
  const MediaLibraryScreen({super.key, required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      SectionHead(
        title: '源视频',
        sub: '共 ${state.sources.length} 个素材',
        action: '上传素材',
        onAction: () => _showUpload(context),
      ),
      LayoutBuilder(builder: (context, c) {
        final cols = c.maxWidth >= 940 ? 2 : 1;
        final w = (c.maxWidth - (cols - 1) * 12) / cols;
        return Wrap(
          spacing: 12,
          runSpacing: 12,
          children: [
            for (final s in state.sources) SizedBox(width: w, child: _card(context, s)),
          ],
        );
      }),
      const SizedBox(height: 18),
      const Text(
        '素材接入后会跑「探测 → 音频解析 → 镜头切分 → ASR → 语义分段 → 分段理解」，产物落在 runs/<run_id>/。',
        style: TextStyle(fontSize: 11.5, color: T.faint),
      ),
    ]);
  }

  /// 素材封面：能取到首帧就显示画面，取不到（直链 / DVD）退回类型图标。
  Widget _cover(BuildContext context, SourceItem s) => InkWell(
        onTap: () => previewSourceInApp(context, state, s),
        borderRadius: BorderRadius.circular(6),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(6),
          child: SizedBox(
            width: 56,
            height: 32,
            child: Stack(fit: StackFit.expand, children: [
              Image.network(
                state.api.thumbUrl(s.id),
                fit: BoxFit.cover,
                errorBuilder: (_, __, ___) => Container(
                  color: s.type == 'dvd' ? T.warnSoft : T.accentSoft,
                  child: Icon(
                    s.type == 'dvd' ? Icons.album_outlined : Icons.movie_outlined,
                    size: 16,
                    color: s.type == 'dvd' ? T.warn : T.accentStrong,
                  ),
                ),
              ),
              Container(
                color: Colors.black12,
                alignment: Alignment.center,
                child: const Icon(Icons.play_arrow_rounded, size: 16, color: Colors.white),
              ),
            ]),
          ),
        ),
      );

  Widget _card(BuildContext context, SourceItem s) => CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            _cover(context, s),
            const SizedBox(width: 10),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(s.name,
                    style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                    overflow: TextOverflow.ellipsis),
                const SizedBox(height: 2),
                Text(s.path,
                    style: T.mono(size: 10.5, color: T.faint),
                    overflow: TextOverflow.ellipsis),
              ]),
            ),
            BadgeText(s.typeLabel, tone: s.type == 'dvd' ? 'rule' : 'accent'),
          ]),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 6, children: [
            _stat('时长', s.durLabel),
            _stat('分辨率', s.res),
            _stat('帧率', '${s.fps}fps'),
            _stat('体积', s.sizeLabel),
            _stat('镜头', s.shots?.toString() ?? '—'),
            _stat('分段', '${s.segmentsTotal}'),
            if (s.asrRtf != null) _stat('RTF', s.asrRtf!.toStringAsFixed(3)),
            _stat('语种', s.lang),
          ]),
          const SizedBox(height: 10),
          Text(s.note, style: const TextStyle(fontSize: 11.5, color: T.muted)),
          const SizedBox(height: 12),
          Row(children: [
            AppButton(
              label: '一键分析',
              icon: Icons.auto_awesome_outlined,
              dense: true,
              onTap: () => state.analyzeSource(s),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '预览',
              kind: 'secondary',
              icon: Icons.play_circle_outline,
              dense: true,
              onTap: () => previewSourceInApp(context, state, s),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '查看分段',
              kind: 'secondary',
              icon: Icons.list_alt_outlined,
              dense: true,
              onTap: () => state.nav('media', id: s.id),
            ),
            const SizedBox(width: 8),
            AppButton(
              label: '生成成片',
              kind: 'secondary',
              icon: Icons.movie_creation_outlined,
              dense: true,
              onTap: () => state.openInEditor(s),
            ),
            const Spacer(),
            Text(s.createdAt, style: T.tiny),
          ]),
        ]),
      );

  Widget _stat(String k, String v) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: T.bg,
          border: Border.all(color: T.border),
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text('$k ', style: const TextStyle(fontSize: 10.5, color: T.faint)),
          Text(v, style: T.mono(size: 11, color: T.fg)),
        ]),
      );

  Future<void> _showUpload(BuildContext context) => showDialog<void>(
        context: context,
        barrierColor: T.dark.withValues(alpha: 0.35),
        builder: (_) => _UploadDialog(state: state),
      );
}

class _UploadDialog extends StatefulWidget {
  const _UploadDialog({required this.state});

  final AppState state;

  @override
  State<_UploadDialog> createState() => _UploadDialogState();
}

class _UploadDialogState extends State<_UploadDialog> {
  int _tab = 0;
  final _name = TextEditingController();
  final _url = TextEditingController();
  final _path = TextEditingController(text: 'data/');
  String? _pickedFile;
  int _pickedBytes = 0;
  bool _busy = false;

  /// 复制进度（0~1）；到 1 表示文件已落盘，进入基础信息解析。
  double _progress = 0;
  bool _locked = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _url.dispose();
    _path.dispose();
    super.dispose();
  }

  /// 选文件后把文件名填进素材名，用户不用再手打一遍。
  Future<void> _chooseFile() async {
    final picked = await pickVideoFile();
    if (picked == null || !mounted) return;
    final file = File(picked);
    setState(() {
      _pickedFile = picked;
      _pickedBytes = file.existsSync() ? file.lengthSync() : 0;
      if (_name.text.trim().isEmpty) {
        final base = picked.split(RegExp(r'[\\/]')).last;
        _name.text = base.replaceAll(RegExp(r'\.[^.]+$'), '');
      }
      _error = null;
    });
  }

  Future<void> _submit() async {
    if (_busy) return;
    final name = _name.text.trim();
    if (_tab == 0) {
      if (_pickedFile == null) {
        setState(() => _error = '请先选择要上传的视频文件');
        return;
      }
      if (name.isEmpty) {
        setState(() => _error = '请填写素材名');
        return;
      }
      setState(() {
        _busy = true;
        _locked = false;
        _progress = 0;
        _error = null;
      });
      // 复制阶段有真实进度；复制完成后转为解析基础信息
      final src = await widget.state.uploadSource(
        _pickedFile!,
        name: name,
        onProgress: (v) {
          if (!mounted) return;
          setState(() {
            _progress = v;
            if (v >= 1) _locked = true;
          });
        },
      );
      if (!mounted) return;
      setState(() => _busy = false);
      if (src != null) Navigator.of(context).pop();
      return;
    }
    final value = _tab == 1 ? _url.text.trim() : _path.text.trim();
    if (name.isEmpty || value.isEmpty) {
      setState(() => _error = _tab == 1 ? '请填写素材名与直链地址' : '请填写素材名与本地路径');
      return;
    }
    widget.state.addSource(
      name: name,
      path: value,
      type: _tab == 1 ? 'url' : 'dvd',
    );
    Navigator.of(context).pop();
  }

  String get _pickedLabel {
    final picked = _pickedFile;
    if (picked == null) return '未选择文件';
    final base = picked.split(RegExp(r'[\\/]')).last;
    return _pickedBytes > 0 ? '$base · ${_fmtSize(_pickedBytes)}' : base;
  }

  static String _fmtSize(int bytes) {
    if (bytes >= 1024 * 1024 * 1024) return '${(bytes / 1073741824).toStringAsFixed(2)}GB';
    if (bytes >= 1024 * 1024) return '${(bytes / 1048576).toStringAsFixed(0)}MB';
    if (bytes >= 1024) return '${(bytes / 1024).toStringAsFixed(0)}KB';
    return '${bytes}B';
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 620;
    return Dialog(
      backgroundColor: T.surface,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(T.radiusLg)),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: narrow ? 420 : 520),
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              const Text('上传素材', style: T.h1),
              const Spacer(),
              IconButton(
                icon: const Icon(Icons.close, size: 18, color: T.faint),
                onPressed: () => Navigator.of(context).pop(),
              ),
            ]),
            const SizedBox(height: 4),
            const Text('本机视频会复制到 work/uploads 并按基础信息入库；直链与 DVD 分片在分析时接入',
                style: TextStyle(fontSize: 12, color: T.muted)),
            const SizedBox(height: 14),
            Row(children: [
              for (final (i, label) in const [(0, '本地文件'), (1, '直链'), (2, 'DVD 分片')])
                Padding(
                  padding: const EdgeInsets.only(right: 8),
                  child: InkWell(
                    onTap: _busy ? null : () => setState(() => _tab = i),
                    borderRadius: BorderRadius.circular(999),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                      decoration: BoxDecoration(
                        color: _tab == i ? T.fg : T.surface,
                        border: Border.all(color: _tab == i ? T.fg : T.border),
                        borderRadius: BorderRadius.circular(999),
                      ),
                      child: Text(label,
                          style: TextStyle(
                            fontSize: 12,
                            color: _tab == i ? T.onAccent : T.muted,
                            fontWeight: FontWeight.w500,
                          )),
                    ),
                  ),
                ),
            ]),
            const SizedBox(height: 14),
            const FieldLabel('素材名'),
            const SizedBox(height: 6),
            TextField(controller: _name, decoration: const InputDecoration(hintText: '例如：wedding_dvd')),
            const SizedBox(height: 12),
            if (_tab == 0) ...[
              const FieldLabel('视频文件', hint: '从本机选择，上传后会复制到系统目录并自动解析时长 / 分辨率 / 帧率 / 音轨'),
              const SizedBox(height: 6),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                decoration: BoxDecoration(
                  color: T.bg,
                  border: Border.all(color: T.border),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: Row(children: [
                  Icon(
                    _pickedFile == null ? Icons.insert_drive_file_outlined : Icons.movie_outlined,
                    size: 15,
                    color: _pickedFile == null ? T.faint : T.accent,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      _pickedLabel,
                      style: TextStyle(
                        fontSize: 12,
                        color: _pickedFile == null ? T.faint : T.fg,
                      ),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  const SizedBox(width: 8),
                  AppButton(
                    label: _pickedFile == null ? '选择文件…' : '重新选择',
                    kind: 'secondary',
                    dense: true,
                    onTap: _busy ? null : _chooseFile,
                  ),
                ]),
              ),
            ] else if (_tab == 1) ...[
              const FieldLabel('视频直链'),
              const SizedBox(height: 6),
              TextField(
                controller: _url,
                decoration: const InputDecoration(hintText: 'https://example.com/video.mp4'),
              ),
            ] else ...[
              const FieldLabel('DVD 目录'),
              const SizedBox(height: 6),
              TextField(
                controller: _path,
                decoration: const InputDecoration(hintText: r'data/ 或 data\*.VOB'),
              ),
              const SizedBox(height: 6),
              const Text('按 PTS 连续区间映射三份 VOB，逐镜检查画面后生成章节',
                  style: TextStyle(fontSize: 11, color: T.faint)),
            ],
            if (_busy) ...[
              const SizedBox(height: 12),
              Row(children: [
                Text(_locked ? '已复制，正在解析基础信息…' : '正在复制到 work/uploads',
                    style: const TextStyle(fontSize: 11.5, color: T.muted)),
                const Spacer(),
                if (!_locked)
                  Text('${(_progress * 100).toStringAsFixed(0)}%',
                      style: T.mono(size: 11.5, color: T.accent)),
              ]),
              const SizedBox(height: 6),
              ClipRRect(
                borderRadius: BorderRadius.circular(999),
                child: LinearProgressIndicator(
                  value: _locked ? null : _progress,
                  minHeight: 6,
                  backgroundColor: T.fgSoft,
                  valueColor: const AlwaysStoppedAnimation(T.accent),
                ),
              ),
            ],
            if (_error != null) ...[
              const SizedBox(height: 10),
              Row(children: [
                const Icon(Icons.error_outline, size: 14, color: T.danger),
                const SizedBox(width: 6),
                Text(_error!, style: const TextStyle(fontSize: 12, color: T.danger)),
              ]),
            ],
            const SizedBox(height: 18),
            Row(children: [
              AppButton(
                label: _busy
                    ? (_locked ? '解析中…' : '复制中 ${(_progress * 100).toStringAsFixed(0)}%')
                    : (_tab == 0 ? '上传并解析' : '加入素材库'),
                icon: Icons.upload_outlined,
                onTap: _busy ? null : _submit,
              ),
              const SizedBox(width: 10),
              AppButton(
                label: '取消',
                kind: 'secondary',
                onTap: _busy ? null : () => Navigator.of(context).pop(),
              ),
            ]),
          ]),
        ),
      ),
    );
  }
}
