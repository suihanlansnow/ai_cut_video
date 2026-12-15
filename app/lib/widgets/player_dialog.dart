import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../data/models.dart';
import '../data/native_player.dart';
import '../state/app_state.dart';
import '../theme/tokens.dart';

/// 应用内播放素材：整片看源文件，分段看后端切好的该段小片。
/// 首次遇到系统解不了的编码时后端会先转码，进度直接体现在弹窗里。
Future<void> previewSourceInApp(
  BuildContext context,
  AppState state,
  SourceItem source, {
  int? index,
  String? subtitle,
}) {
  return showVideoPreview(
    context,
    title: source.name,
    subtitle: subtitle ?? (index == null ? null : '第 ${index + 1} 段'),
    load: () => state.resolvePreview(source, index: index),
  );
}

/// 弹出内嵌播放器：画面由原生层（Media Foundation）画在视频占位区域上。
Future<void> showVideoPreview(
  BuildContext context, {
  required String title,
  required Future<PreviewClip?> Function() load,
  String? subtitle,
}) {
  return showDialog<void>(
    context: context,
    barrierColor: T.dark.withValues(alpha: 0.45),
    builder: (_) => _VideoPreviewDialog(title: title, load: load, subtitle: subtitle),
  );
}

class _VideoPreviewDialog extends StatefulWidget {
  const _VideoPreviewDialog({required this.title, required this.load, this.subtitle});

  final String title;
  final Future<PreviewClip?> Function() load;
  final String? subtitle;

  @override
  State<_VideoPreviewDialog> createState() => _VideoPreviewDialogState();
}

class _VideoPreviewDialogState extends State<_VideoPreviewDialog> {
  final GlobalKey _surfaceKey = GlobalKey();
  Timer? _ticker;
  PreviewClip? _clip;
  bool _preparing = true;
  String? _error;
  double _position = 0;
  double _duration = 0;
  bool _playing = false;
  Rect _lastBounds = Rect.zero;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _prepare());
  }

  @override
  void dispose() {
    _ticker?.cancel();
    NativeVideoPlayer.close();
    super.dispose();
  }

  /// 把视频占位区域的屏幕矩形换算成物理像素交给原生层。
  Rect? _surfaceBounds() {
    final ctx = _surfaceKey.currentContext;
    if (ctx == null) return null;
    final box = ctx.findRenderObject();
    if (box is! RenderBox || !box.hasSize) return null;
    final dpr = MediaQuery.of(ctx).devicePixelRatio;
    final origin = box.localToGlobal(Offset.zero);
    return Rect.fromLTWH(
      origin.dx * dpr,
      origin.dy * dpr,
      box.size.width * dpr,
      box.size.height * dpr,
    );
  }

  Future<void> _prepare() async {
    final clip = await widget.load();
    if (!mounted) return;
    if (clip == null) {
      // 具体原因已经通过 toast 说明，这里直接收起弹窗
      Navigator.of(context).pop();
      return;
    }
    setState(() {
      _clip = clip;
      _preparing = false;
    });
    final bounds = _surfaceBounds();
    if (bounds == null) return;
    _lastBounds = bounds;
    try {
      final status = await NativeVideoPlayer.open(clip.path, bounds);
      if (!mounted) return;
      if (status == null) {
        setState(() => _error = '无法播放该文件（编码可能不受系统支持）');
        return;
      }
      setState(() {
        _position = status.position;
        _duration = status.duration > 0 ? status.duration : clip.duration;
        _playing = status.playing;
      });
      _ticker = Timer.periodic(const Duration(milliseconds: 250), (_) => _poll());
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = '无法播放该文件：$e');
    }
  }

  Future<void> _poll() async {
    // 窗口大小变化后区域会变，跟着重新贴一次，避免画面和占位对不上
    final bounds = _surfaceBounds();
    if (bounds != null && bounds != _lastBounds) {
      _lastBounds = bounds;
      NativeVideoPlayer.setBounds(bounds);
    }
    final status = await NativeVideoPlayer.status();
    if (!mounted || status == null) return;
    setState(() {
      _position = status.position;
      if (status.duration > 0) _duration = status.duration;
      _playing = status.playing;
    });
  }

  Future<void> _toggle() async {
    if (_playing) {
      await NativeVideoPlayer.pause();
    } else {
      await NativeVideoPlayer.play();
    }
    if (!mounted) return;
    setState(() => _playing = !_playing);
  }

  Future<void> _seek(double seconds) async {
    await NativeVideoPlayer.seek(seconds);
    if (!mounted) return;
    setState(() => _position = seconds);
  }

  static String _clock(double seconds) {
    final total = seconds.isFinite && seconds > 0 ? seconds.round() : 0;
    final m = (total ~/ 60).toString().padLeft(2, '0');
    final s = (total % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  Widget _placeholder() {
    if (_error != null) {
      return Padding(
        padding: const EdgeInsets.all(20),
        child: Text(_error!,
            textAlign: TextAlign.center,
            style: const TextStyle(fontSize: 12.5, color: Colors.white70)),
      );
    }
    if (!_preparing) return const SizedBox.shrink();
    return const Column(mainAxisSize: MainAxisSize.min, children: [
      SizedBox(
        width: 22,
        height: 22,
        child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white70),
      ),
      SizedBox(height: 10),
      Text('正在准备预览，首次遇到非常规编码会自动转码，稍等一下',
          style: TextStyle(fontSize: 11.5, color: Colors.white70)),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final maxWidth = MediaQuery.sizeOf(context).width * 0.82;
    return Dialog(
      backgroundColor: T.surface,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(T.radiusLg)),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: maxWidth.clamp(480, 960)),
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              const Icon(Icons.play_circle_outline, size: 16, color: T.accentStrong),
              const SizedBox(width: 8),
              Expanded(
                child: Text(widget.title,
                    style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
                    overflow: TextOverflow.ellipsis),
              ),
              if (widget.subtitle != null) ...[
                const SizedBox(width: 10),
                Text(widget.subtitle!, style: const TextStyle(fontSize: 11.5, color: T.muted)),
              ],
              const SizedBox(width: 8),
              IconButton(
                icon: const Icon(Icons.close, size: 18, color: T.faint),
                onPressed: () => Navigator.of(context).pop(),
              ),
            ]),
            const SizedBox(height: 8),
            AspectRatio(
              aspectRatio: 16 / 9,
              child: Container(
                key: _surfaceKey,
                decoration: BoxDecoration(
                  color: Colors.black,
                  borderRadius: BorderRadius.circular(8),
                ),
                alignment: Alignment.center,
                child: _placeholder(),
              ),
            ),
            const SizedBox(height: 10),
            Row(children: [
              IconButton(
                onPressed: _error == null && !_preparing ? _toggle : null,
                icon: Icon(_playing ? Icons.pause_circle_filled : Icons.play_circle_fill,
                    size: 26, color: T.accentStrong),
              ),
              Text('${_clock(_position)} / ${_clock(_duration)}',
                  style: T.mono(size: 11.5, color: T.muted)),
              const SizedBox(width: 8),
              Expanded(
                child: SliderTheme(
                  data: SliderTheme.of(context).copyWith(
                    trackHeight: 2.5,
                    thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 6),
                    overlayShape: const RoundSliderOverlayShape(overlayRadius: 12),
                  ),
                  child: Slider(
                    value: _duration > 0 ? _position.clamp(0, _duration) : 0,
                    max: _duration > 0 ? _duration : 1,
                    onChanged: _error == null && _duration > 0
                        ? (v) => setState(() => _position = v)
                        : null,
                    onChangeEnd: _error == null ? _seek : null,
                  ),
                ),
              ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: const Text('关闭', style: TextStyle(fontSize: 12)),
              ),
            ]),
            Text(_clip?.path ?? '',
                style: T.mono(size: 10, color: T.faint), overflow: TextOverflow.ellipsis),
          ]),
        ),
      ),
    );
  }
}
