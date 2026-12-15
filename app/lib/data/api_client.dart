import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

/// 后端明确拒绝（4xx/5xx），带服务端 detail 文案，供界面直接展示。
class ApiReject implements Exception {
  ApiReject(this.status, this.message);

  final int status;
  final String message;

  @override
  String toString() => message;
}

/// FastAPI 作业服务客户端。后端不可达时全部返回 null，由 UI 走本地库。
class AicutApi {
  AicutApi({this.base = 'http://127.0.0.1:8000'});

  String base;

  Uri _u(String path) => Uri.parse('$base$path');

  /// 分段缩略图的直链（index 为空时是素材封面帧）。
  String thumbUrl(String sourceId, {int? index}) =>
      '$base/sources/$sourceId/thumb${index == null ? '' : '?index=$index'}';

  /// 取预览文件路径：整片给原文件，分段由后端切出该段小视频。
  Future<Map<String, dynamic>?> previewSource(String id, {int? index}) async {
    try {
      final r = await http
          .get(_u('/sources/$id/preview${index == null ? '' : '?index=$index'}'))
          // 首次预览要么切片、要么把非常规编码转成 H.264，给足时间
          .timeout(const Duration(minutes: 10));
      if (r.statusCode == 200) {
        return (jsonDecode(r.body) as Map).cast<String, dynamic>();
      }
      String detail = '预览失败（HTTP ${r.statusCode}）';
      try {
        final body = jsonDecode(r.body);
        if (body is Map && body['detail'] != null) detail = '${body['detail']}';
      } catch (_) {}
      throw ApiReject(r.statusCode, detail);
    } on ApiReject {
      rethrow;
    } catch (_) {
      return null;
    }
  }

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
    String template = 'auto',
    String segmentMode = 'auto',
    String? sourceId,
    List<int>? segmentIndexes,
  }) async {
    try {
      final r = await http
          .post(
            _u('/jobs'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              if (url.isNotEmpty) 'url': url,
              if (sourceId != null) 'source_id': sourceId,
              if (segmentIndexes != null) 'segment_indexes': segmentIndexes,
              'instruction': instruction,
              'target_duration': targetDuration,
              'ratio': ratio,
              'must_include': mustInclude,
              'no_edit': noEdit,
              'narration': narration,
              'template': template,
              'segment_mode': segmentMode,
            }),
          )
          .timeout(const Duration(seconds: 8));
      if (r.statusCode == 200 || r.statusCode == 201) {
        return (jsonDecode(r.body) as Map).cast<String, dynamic>();
      }
      // 服务端校验失败要如实告诉用户，不能退回本地记录装作成功
      String detail = '提交被拒绝（HTTP ${r.statusCode}）';
      try {
        final body = jsonDecode(r.body);
        if (body is Map && body['detail'] != null) detail = '${body['detail']}';
      } catch (_) {}
      throw ApiReject(r.statusCode, detail);
    } on ApiReject {
      rethrow;
    } catch (_) {
      return null;
    }
  }

  /// 登记素材（上传时客户端已把文件复制进 `work/uploads/`，这里只入库）。
  /// 返回落库后的素材行；服务端明确拒绝时抛 [ApiReject]。
  Future<Map<String, dynamic>?> createSource({
    required String name,
    required String path,
    String type = 'local',
    String? id,
  }) async {
    try {
      final r = await http
          .post(
            _u('/sources'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              'name': name,
              'path': path,
              'type': type,
              if (id != null) 'id': id,
            }),
          )
          .timeout(const Duration(seconds: 15));
      if (r.statusCode == 200 || r.statusCode == 201) {
        return (jsonDecode(r.body) as Map).cast<String, dynamic>();
      }
      String detail = '登记素材失败（HTTP ${r.statusCode}）';
      try {
        final body = jsonDecode(r.body);
        if (body is Map && body['detail'] != null) detail = '${body['detail']}';
      } catch (_) {}
      throw ApiReject(r.statusCode, detail);
    } on ApiReject {
      rethrow;
    } catch (_) {
      return null;
    }
  }

  /// 重新解析素材基础信息（时长 / 分辨率 / 帧率 / 音轨 / 体积）。
  Future<Map<String, dynamic>?> probeSource(String id) async {
    try {
      final r = await http
          .post(_u('/sources/$id/probe'))
          .timeout(const Duration(seconds: 30));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  /// 更新单个分段（评分 / 标题 / 摘要等）；失败或无产物时返回 null。
  Future<Map<String, dynamic>?> patchSegment(
    String sourceId,
    int idx,
    Map<String, Object?> fields,
  ) async {
    try {
      final r = await http
          .patch(
            _u('/sources/$sourceId/segments/$idx'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode(fields),
          )
          .timeout(const Duration(seconds: 6));
      if (r.statusCode != 200) return null;
      return (jsonDecode(r.body) as Map).cast<String, dynamic>();
    } catch (_) {
      return null;
    }
  }

  /// 整表替换分段：合段、拆段、重排用它一次提交。
  Future<List<dynamic>?> replaceSegments(
    String sourceId,
    List<Map<String, Object?>> items,
  ) async {
    try {
      final r = await http
          .put(
            _u('/sources/$sourceId/segments'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode(items),
          )
          .timeout(const Duration(seconds: 8));
      if (r.statusCode != 200) return null;
      return jsonDecode(r.body) as List<dynamic>;
    } catch (_) {
      return null;
    }
  }

  /// 删除单个分段；成功返回 true。
  Future<bool> deleteSegment(String sourceId, int idx) async {
    try {
      final r = await http
          .delete(_u('/sources/$sourceId/segments/$idx'))
          .timeout(const Duration(seconds: 6));
      return r.statusCode == 204;
    } catch (_) {
      return false;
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
