import 'dart:async';

import 'package:flutter/services.dart';

/// 播放器状态（秒）：当前位置、总时长、是否在播。
class PlayerStatus {
  const PlayerStatus({required this.position, required this.duration, required this.playing});

  final double position;
  final double duration;
  final bool playing;
}

/// 内嵌播放器：画面由 Windows 端（Media Foundation / MFPlay）画在指定矩形里，
/// 这里只负责开播、定位、暂停进度这些指令。
class NativeVideoPlayer {
  static const MethodChannel _channel = MethodChannel('mixcut/player');

  static Future<PlayerStatus?> open(String path, Rect bounds) async {
    final result = await _channel.invokeMethod<dynamic>('open', {
      'path': path,
      'x': bounds.left.round(),
      'y': bounds.top.round(),
      'w': bounds.width.round(),
      'h': bounds.height.round(),
    });
    if (result is! Map) return null;
    return PlayerStatus(
      position: _num(result['pos']),
      duration: _num(result['dur']),
      playing: result['playing'] == true,
    );
  }

  static Future<void> setBounds(Rect bounds) => _channel.invokeMethod<void>('bounds', {
        'x': bounds.left.round(),
        'y': bounds.top.round(),
        'w': bounds.width.round(),
        'h': bounds.height.round(),
      });

  static Future<void> play() => _channel.invokeMethod<void>('play');

  static Future<void> pause() => _channel.invokeMethod<void>('pause');

  static Future<void> seek(double seconds) =>
      _channel.invokeMethod<void>('seek', {'pos': seconds});

  static Future<PlayerStatus?> status() async {
    final result = await _channel.invokeMethod<dynamic>('status');
    if (result is! Map) return null;
    return PlayerStatus(
      position: _num(result['pos']),
      duration: _num(result['dur']),
      playing: result['playing'] == true,
    );
  }

  static Future<void> close() => _channel.invokeMethod<void>('close');

  static double _num(Object? value) => value is num ? value.toDouble() : 0;
}
