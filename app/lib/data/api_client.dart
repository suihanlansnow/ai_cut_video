import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

/// FastAPI 作业服务客户端。后端不可达时全部返回 null，由 UI 走本地库。
class AicutApi {
  AicutApi({this.base = 'http://127.0.0.1:8000'});

  String base;

  Uri _u(String path) => Uri.parse('$base$path');

  Future<Map<String, dynamic>?> health() async {
    try {
      final r = await http.get(_u('/health')).timeout(const Duration(seconds: 3));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  Future<Map<String, dynamic>?> submitJob({
    required String url,
    required String instruction,
    required int targetDuration,
    required String ratio,
    List<String> mustInclude = const [],
    bool noEdit = false,
    bool narration = false,
  }) async {
    try {
      final r = await http
          .post(
            _u('/jobs'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              'url': url,
              'instruction': instruction,
              'target_duration': targetDuration,
              'ratio': ratio,
              'must_include': mustInclude,
              'no_edit': noEdit,
              'narration': narration,
            }),
          )
          .timeout(const Duration(seconds: 8));
      if (r.statusCode != 200 && r.statusCode != 201) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  /// 在线修复低覆盖率描述；后端缺少产物或未连接时返回 null。
  Future<Map<String, dynamic>?> repair(
    String id, {
    double threshold = 0.7,
    List<int>? indices,
  }) async {
    try {
      final r = await http
          .post(
            _u('/jobs/$id/repair'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              'threshold': threshold,
              if (indices != null) 'indices': indices,
            }),
          )
          .timeout(const Duration(minutes: 5));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  /// 把成片流式写入 [path]（避免大文件占满内存）；成功返回 true。
  Future<bool> downloadOutputTo(String id, String path) async {
    final client = http.Client();
    IOSink? sink;
    try {
      final resp = await client
          .send(http.Request('GET', _u('/jobs/$id/output')))
          .timeout(const Duration(seconds: 30));
      if (resp.statusCode != 200) return false;
      sink = File(path).openWrite();
      await resp.stream.pipe(sink);
      sink = null; // pipe 已关闭
      return true;
    } catch (_) {
      return false;
    } finally {
      await sink?.close();
      client.close();
    }
  }

  Future<Map<String, dynamic>?> job(String id) async {
    try {
      final r = await http.get(_u('/jobs/$id')).timeout(const Duration(seconds: 4));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  Future<List<dynamic>?> trace(String id) async {
    try {
      final r = await http.get(_u('/jobs/$id/trace')).timeout(const Duration(seconds: 4));
      if (r.statusCode != 200) return null;
      return jsonDecode(r.body) as List;
    } catch (_) {
      return null;
    }
  }

  Future<Map<String, dynamic>?> stats({int last = 50}) async {
    try {
      final r = await http.get(_u('/stats?last=$last')).timeout(const Duration(seconds: 4));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }
}
