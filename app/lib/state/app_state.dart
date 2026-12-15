import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;

import '../data/api_client.dart';
import '../data/database.dart';
import '../data/models.dart';

class RouteState {
  const RouteState(this.view, [this.id]);

  final String view;
  final String? id;

  bool get isJob => view == 'job';
  bool get isSource => view == 'media' && id != null;

  String get path => id == null ? view : '$view/$id';
}

class ToastMessage {
  ToastMessage(this.text);

  final String text;
}

class AppState extends ChangeNotifier {
  AppState();

  bool loading = true;
  String? fatal;
  String? prefillPath;
  String? prefillSourceId;

  RouteState route = const RouteState('overview');
  List<SourceItem> sources = [];
  List<JobItem> jobs = [];
  List<ConfigField> config = [];
  List<StatRow> stats = [];

  final Map<String, List<SegmentItem>> _segments = {};
  final AicutApi api = AicutApi();

  bool apiOnline = false;
  bool llmOnline = false;
  bool asrOnline = false;
  String apiBase = 'http://127.0.0.1:8000';

  ToastMessage? toast;
  Timer? _toastTimer;
  Timer? _healthTimer;
  Timer? _syncTimer;
  bool _syncing = false;
  bool _disposed = false;

  JobItem? get activeJob {
    for (final j in jobs) {
      if (j.status == 'running') return j;
    }
    return null;
  }

  JobItem? jobById(String? id) {
    if (id == null) return null;
    for (final j in jobs) {
      if (j.id == id) return j;
    }
    return null;
  }

  SourceItem? sourceById(String? id) {
    if (id == null) return null;
    for (final s in sources) {
      if (s.id == id) return s;
    }
    return null;
  }

  List<SegmentItem> segmentsOf(String sourceId) => _segments[sourceId] ?? const [];

  int get runningCount => jobs.where((j) => j.status == 'running').length;
  int get completedWithOutput => jobs.where((j) => j.status == 'completed' && j.output != null).length;
  double get standardE2E {
    for (final j in jobs) {
      if (j.noEdit) return j.endToEnd ?? 0;
    }
    return 0;
  }

  int get totalDegradations => jobs.fold(0, (sum, j) => sum + j.degradations);

  Future<void> init() async {
    try {
      await AppDb.seedIfEmpty();
      apiBase = await AppDb.setting('api_base') ?? 'http://127.0.0.1:8000';
      api.base = apiBase;
      await reload();
      loading = false;
      notifyListeners();
      unawaited(checkHealth());
      _healthTimer = Timer.periodic(const Duration(seconds: 12), (_) => checkHealth());
      // 对进行中的作业轮询 /jobs/{id}，把后端进度合并回内存与本地库
      // 2s 一次：阶段切换与识别进度跟得上，客户端本地再按 200ms 补跳动
      _syncTimer = Timer.periodic(const Duration(seconds: 2), (_) => _syncInflight());
    } catch (e) {
      loading = false;
      fatal = '$e';
      notifyListeners();
    }
  }

  Future<void> reload() async {
    sources = await AppDb.sources();
    jobs = await AppDb.jobs();
    config = await AppDb.config();
    stats = await AppDb.stats();
    _segments.clear();
    notifyListeners();
  }

  Future<List<SegmentItem>> loadSegments(String sourceId) async {
    if (_segments.containsKey(sourceId)) return _segments[sourceId]!;
    final list = await AppDb.segments(sourceId);
    _segments[sourceId] = list;
    return list;
  }

  /// 打分 / 改标题摘要：写回后端并失效缓存，界面重新拉取。
  Future<bool> patchSegment(String sourceId, int idx, Map<String, Object?> fields) async {
    final ok = await api.patchSegment(sourceId, idx, fields) != null;
    if (!ok) {
      showToast('改动未保存：后端不可达或分段不存在');
      return false;
    }
    _segments.remove(sourceId);
    notifyListeners();
    return true;
  }

  Future<bool> deleteSegment(String sourceId, int idx) async {
    final ok = await api.deleteSegment(sourceId, idx);
    if (!ok) {
      showToast('删除失败：后端不可达或分段不存在');
      return false;
    }
    _segments.remove(sourceId);
    notifyListeners();
    return true;
  }

  /// 整表替换：合段、拆段、重排都走这里，一次提交保证 idx 连续。
  Future<bool> replaceSegments(String sourceId, List<SegmentItem> items) async {
    final payload = <Map<String, Object?>>[
      for (var i = 0; i < items.length; i++)
        {
          'idx': i,
          'time': items[i].time,
          'dur': items[i].dur,
          'title': items[i].title,
          'summary': items[i].summary,
          'coverage': items[i].coverage,
          'roles': items[i].roles,
          'signals': items[i].signals,
          'rating': items[i].rating,
        },
    ];
    final ok = await api.replaceSegments(sourceId, payload) != null;
    if (!ok) {
      showToast('保存失败：后端不可达');
      return false;
    }
    _segments.remove(sourceId);
    notifyListeners();
    return true;
  }

  Future<void> checkHealth() async {
    final h = await api.health();
    final wasOnline = apiOnline;
    apiOnline = h != null;
    if (h != null) {
      final llm = h['llm'];
      final asr = h['asr'];
      llmOnline = llm is Map && (llm['model'] ?? '').toString().isNotEmpty;
      asrOnline = asr is Map && (asr['model'] ?? '').toString().isNotEmpty;
    } else {
      llmOnline = false;
      asrOnline = false;
    }
    if (wasOnline != apiOnline) notifyListeners();
  }

  void nav(String view, {String? id}) {
    route = RouteState(view, id);
    notifyListeners();
  }

  /// 从素材进入「生成成片」：带上素材 ID，出片时复用它的分析结果与分段。
  void openInEditor(SourceItem source) {
    prefillPath = source.path;
    prefillSourceId = source.id;
    nav('new');
  }

  void showToast(String text) {
    if (_disposed) return;
    toast = ToastMessage(text);
    notifyListeners();
    _toastTimer?.cancel();
    _toastTimer = Timer(const Duration(milliseconds: 2600), () {
      toast = null;
      notifyListeners();
    });
  }

  Future<String> submitJob({
    required String source,
    required String instruction,
    required int targetDuration,
    required String ratio,
    required List<String> mustInclude,
    required bool noEdit,
    required bool narration,
    String template = 'auto',
    String segmentMode = 'auto',
    String? sourceId,
    List<int>? segmentIndexes,
  }) async {
    Map<String, dynamic>? online;
    try {
      online = await api.submitJob(
        url: source,
        instruction: instruction,
        targetDuration: targetDuration,
        ratio: ratio,
        mustInclude: mustInclude,
        noEdit: noEdit,
        narration: narration,
        template: template,
        segmentMode: segmentMode,
        sourceId: sourceId,
        segmentIndexes: segmentIndexes,
      );
    } on ApiReject {
      // 服务端明确拒绝：抛给页面提示，不再生成幽灵作业
      rethrow;
    } catch (_) {
      online = null;
    }

    final id = (online?['job_id'] as String?) ??
        'run_${DateTime.now().millisecondsSinceEpoch}'.substring(0, 18);
    final now = DateTime.now();
    final stamp =
        '${now.year}-${_two(now.month)}-${_two(now.day)} ${_two(now.hour)}:${_two(now.minute)}';
    final job = JobItem(
      id: id,
      source: source,
      sourceType: source.startsWith('http') ? 'url' : (source.toLowerCase().contains('.vob') ? 'dvd' : 'local'),
      instruction: instruction,
      status: 'queued',
      target: '${targetDuration}s · $ratio',
      targetDurationS: targetDuration,
      ratio: ratio,
      createdAt: stamp,
      noEdit: noEdit,
      narration: narration,
      meta: {
        if (mustInclude.isNotEmpty) '必含': mustInclude.join(' / '),
        if (narration) '旁白': 'edge-tts · 启用',
        if (template != 'auto') '形式': _templateLabel(template),
        if (segmentMode != 'auto') '分段策略': _segmentModeLabel(segmentMode),
        if (online == null) '模式': '本地记录（后端未连接）',
      },
      stages: [
        for (final s in kStages)
          StageItem(key: s.key, status: noEdit && _isEditStage(s.key) ? 'skip' : 'pend'),
      ],
      // 必须可增长：轮询合并后端产物时会原地 clear/addAll
      artifacts: <ArtifactItem>[],
    );
    jobs.insert(0, job);
    if (online == null) {
      // 后端不可达：只落本地记录，等待恢复后人工处理
      await AppDb.saveJob(job);
    } else {
      // 后端已写库（共享 work/mixcut.db），这里不再整行写回，避免覆盖后端进度
      Timer(const Duration(seconds: 2), () => _syncInflight());
    }
    notifyListeners();
    showToast(online == null ? '后端未连接，已记录为本地作业' : '作业已提交 · $id');
    nav('job', id: id);
    return id;
  }

  bool _isEditStage(String key) => key == 'outline' || key == 'timeline' || key == 'render';

  String _templateLabel(String key) =>
      kTemplates.firstWhere((t) => t.key == key, orElse: () => kTemplates.first).label;

  String _segmentModeLabel(String key) =>
      kSegmentModes.firstWhere((m) => m.$1 == key, orElse: () => kSegmentModes.first).$2;

  /// 素材级一键分析：只跑 探测 → ASR → 分段 → 理解，不需要任何剪辑意图。
  /// 完成后分段会回写到素材库，可在素材详情查看、打分与纠正。
  Future<String?> analyzeSource(SourceItem source, {String segmentMode = 'auto'}) async {
    // 重新分析会整体换掉分段，先失效缓存，作业完成后 reload 会带回新数据
    _segments.remove(source.id);
    try {
      return await submitJob(
        source: source.path,
        instruction: '',
        targetDuration: 45,
        ratio: '9:16',
        mustInclude: const [],
        noEdit: true,
        narration: false,
        segmentMode: segmentMode,
      );
    } on ApiReject catch (e) {
      showToast('分析失败：${e.message}');
      return null;
    } catch (e) {
      showToast('分析失败：$e');
      return null;
    }
  }

  /// 取预览文件：index 为空是整片，给了分段序号则取后端切好的该段小片。
  /// 失败时弹提示并返回 null，由界面决定是否打开应用内播放器。
  Future<PreviewClip?> resolvePreview(SourceItem s, {int? index}) async {
    // 首次预览某段要先切出该段小视频，给个提示免得看着没反应
    if (index != null) showToast('正在切出第 ${index + 1} 段…');
    Map<String, dynamic>? data;
    try {
      data = await api.previewSource(s.id, index: index);
    } on ApiReject catch (e) {
      showToast(e.message);
      return null;
    } catch (e) {
      showToast('预览失败：$e');
      return null;
    }
    if (data == null) {
      showToast('预览失败：后端未连接');
      return null;
    }
    final path = '${data['path'] ?? ''}';
    if (path.isEmpty) {
      showToast('预览失败：没有可播放的文件');
      return null;
    }
    return PreviewClip(
      path: path,
      start: (data['start'] as num?)?.toDouble() ?? 0,
      duration: (data['dur'] as num?)?.toDouble() ?? 0,
    );
  }

  /// 上传本机文件：分块复制到 `work/uploads/`（可回报进度），再登记并解析基础信息。
  /// 返回入库后的素材；失败时提示原因并返回 null。
  Future<SourceItem?> uploadSource(
    String path, {
    String name = '',
    void Function(double progress)? onProgress,
  }) async {
    final picked = File(path);
    if (!picked.existsSync()) {
      showToast('上传失败：文件不存在');
      return null;
    }
    final work = AppDb.projectWorkDir();
    if (work == null) {
      showToast('上传失败：找不到工程目录');
      return null;
    }
    final sourceId = 'src_${DateTime.now().millisecondsSinceEpoch}';
    final dest = File(p.join(work, 'uploads', '${sourceId}_${p.basename(path)}'));
    try {
      dest.parent.createSync(recursive: true);
      // 分块读写而不是 File.copy：大文件也能持续回报进度
      final total = await picked.length();
      final sink = dest.openWrite();
      var done = 0;
      try {
        await for (final chunk in picked.openRead()) {
          sink.add(chunk);
          done += chunk.length;
          if (total > 0) onProgress?.call((done / total).clamp(0.0, 1.0));
        }
        await sink.flush();
      } finally {
        await sink.close();
      }
    } catch (e) {
      if (dest.existsSync()) dest.deleteSync();
      showToast('上传失败：$e');
      return null;
    }
    onProgress?.call(1);
    // 入库：客户端已把文件放好，服务端只登记并读基础信息
    Map<String, dynamic>? row;
    try {
      row = await api.createSource(
        id: sourceId,
        name: name.isEmpty ? p.basenameWithoutExtension(path) : name,
        path: 'work/uploads/${p.basename(dest.path)}',
      );
    } on ApiReject catch (e) {
      dest.deleteSync();
      showToast('上传失败：${e.message}');
      return null;
    } catch (e) {
      dest.deleteSync();
      showToast('上传失败：$e');
      return null;
    }
    if (row == null) {
      dest.deleteSync();
      showToast('上传失败：后端未连接');
      return null;
    }
    // 基础信息（时长/分辨率/帧率/音轨/体积）由后端 ffprobe 回填
    final probed = await api.probeSource(sourceId) ?? row;
    final src = SourceItem.fromMap(probed);
    sources.removeWhere((s) => s.id == src.id);
    sources.insert(0, src);
    _segments.remove(src.id);
    await AppDb.saveSource(src);
    notifyListeners();
    showToast(
      src.durLabel == '—'
          ? '已上传 · ${src.name}'
          : '已上传 · ${src.name} · ${src.durLabel} · ${src.res}',
    );
    return src;
  }

  Future<void> addSource({
    required String name,
    required String path,
    required String type,
  }) async {
    final src = SourceItem(
      id: 'src_${DateTime.now().millisecondsSinceEpoch}',
      name: name,
      path: path,
      type: type,
      durationS: null,
      durLabel: '待探测',
      res: '待探测',
      fps: '—',
      sizeLabel: '—',
      audio: '—',
      lang: '—',
      status: 'pending',
      shots: null,
      segmentsTotal: 0,
      avgSeg: null,
      asrWords: null,
      asrBlocks: null,
      asrRtf: null,
      note: '上传后待跑流水线',
      createdAt: _stamp(),
    );
    sources.insert(0, src);
    await AppDb.saveSource(src);
    notifyListeners();
    showToast('素材已加入库 · $name');
  }

  Future<void> removeSource(String id) async {
    await AppDb.deleteSource(id);
    sources.removeWhere((s) => s.id == id);
    _segments.remove(id);
    notifyListeners();
    showToast('素材已移除');
    nav('media');
  }

  Future<void> saveConfigValues(Map<String, String> values) async {
    for (final entry in values.entries) {
      await AppDb.saveConfigValue(entry.key, entry.value);
      for (final f in config) {
        if (f.key == entry.key) {
          final i = config.indexOf(f);
          config[i] = ConfigField(
            key: f.key,
            group: f.group,
            label: f.label,
            env: f.env,
            type: f.type,
            value: entry.value,
            desc: f.desc,
            sort: f.sort,
          );
        }
      }
    }
    notifyListeners();
  }

  /// 在线修复：调用 `POST /jobs/{id}/repair`，成功后只回写 descriptions 列。
  /// 返回修复条数；后端未连接或缺少产物返回 null（不做任何本地假修复）。
  Future<int?> repairDescriptions(
    JobItem job,
    List<int> indices, {
    double threshold = 0.7,
  }) async {
    final resp = await api.repair(job.id, threshold: threshold, indices: indices);
    if (resp == null) return null;
    final rows = resp['descriptions'];
    if (rows is List) {
      job.descriptions
        ..clear()
        ..addAll([
          for (final r in rows)
            DescriptionRow.fromJson((r as Map).cast<String, Object?>()),
        ]);
      await AppDb.saveJobDescriptions(job);
    }
    notifyListeners();
    return (resp['fixed'] as num?)?.toInt() ?? 0;
  }

  /// 下载成片到 `<工程根>/work/exports/{run_id}.mp4`，并在资源管理器中定位。
  Future<void> downloadOutput(JobItem job) async {
    showToast('正在下载成片…');
    final dir = Directory(await AppDb.exportsDir());
    await dir.create(recursive: true);
    final file = File(p.join(dir.path, '${job.id}.mp4'));
    final ok = await api.downloadOutputTo(job.id, file.path);
    if (!ok) {
      if (file.existsSync()) file.deleteSync();
      showToast('下载失败：后端未连接或成片不存在');
      return;
    }
    showToast('已保存 · work/exports/${job.id}.mp4');
    if (Platform.isWindows) {
      await Process.run('explorer', ['/select,', file.path]);
    }
  }

  /// 打开该作业的产物目录；目录不存在时给出提示。
  Future<void> revealRunDir(JobItem job) async {
    final runs = AppDb.projectRunsDir();
    if (runs == null) {
      showToast('未找到工程目录，无法定位产物');
      return;
    }
    final dir = Directory(p.join(runs, job.id));
    if (!dir.existsSync()) {
      showToast('本机没有该作业的产物目录');
      return;
    }
    if (Platform.isWindows) {
      await Process.start('explorer', [dir.path]);
    } else if (Platform.isMacOS) {
      await Process.start('open', [dir.path]);
    } else {
      await Process.start('xdg-open', [dir.path]);
    }
  }

  /// 拉取进行中作业的后端状态，合并到内存；终态时同步写回本地库。
  Future<void> _syncInflight() async {
    if (_disposed || _syncing || !apiOnline) return;
    final pending = jobs
        .where((j) =>
            (j.status == 'queued' || j.status == 'running') &&
            j.meta['模式'] == null)
        .take(5)
        .toList();
    if (pending.isEmpty) return;
    _syncing = true;
    var refresh = false;
    try {
      var changed = false;
      for (final job in pending) {
        final remote = await api.job(job.id);
        if (remote == null) continue;
        if (!_applyRemote(job, remote)) continue;
        changed = true;
        if (job.status == 'completed' || job.status == 'failed') {
          await AppDb.saveJob(job);
          // 分析完成会改写素材的分段与分析指针，整体重载一次
          if (job.status == 'completed') refresh = true;
        }
      }
      if (changed && !_disposed) notifyListeners();
    } finally {
      _syncing = false;
    }
    if (refresh && !_disposed) await reload();
  }

  /// 把 `/jobs/{id}` 快照合并进内存对象，返回是否有变化。
  bool _applyRemote(JobItem job, Map<String, dynamic> m) {
    var changed = false;
    final raw = '${m['status'] ?? job.status}';
    final status = raw == 'success' ? 'completed' : raw;
    if (status != job.status) {
      job.status = status;
      changed = true;
    }

    final e2e = (m['end_to_end'] as num?)?.toDouble();
    if (e2e != null && e2e != job.endToEnd) {
      job.endToEnd = e2e;
      changed = true;
    }
    final degradations = (m['degradations'] as num?)?.toInt();
    if (degradations != null && degradations != job.degradations) {
      job.degradations = degradations;
      changed = true;
    }
    final current = (m['current_stage'] as num?)?.toInt();
    if (current != null && current != job.currentStage) {
      job.currentStage = current;
      changed = true;
    }
    final total = (m['timeline_total'] as num?)?.toDouble();
    if (total != null && total != job.timelineTotal) {
      job.timelineTotal = total;
      changed = true;
    }

    final meta = m['meta'];
    if (meta is Map) {
      final next = <String, String>{
        for (final e in meta.entries)
          if (e.value != null) '${e.key}': '${e.value}',
      };
      if (!mapEquals(next, job.meta)) {
        job.meta
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }

    final output = m['output'];
    if (output is Map) {
      job.output = OutputInfo.fromJson(output.cast<String, Object?>());
      changed = true;
    }

    final stages = m['stages'];
    if (stages is List && stages.isNotEmpty) {
      final next = [
        for (final s in stages)
          StageItem(
            key: '${(s as Map)['stage_key'] ?? s['key']}',
            status: '${s['status'] ?? 'pend'}',
            dur: (s['dur'] as num?)?.toDouble(),
          ),
      ];
      if (_stageSig(next) != _stageSig(job.stages)) {
        job.stages
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }

    // 阶段开始时间：界面用它本地计时，不必等下一次轮询才更新
    final started = m['stage_started'];
    if (started is Map) {
      final next = <String, DateTime>{
        for (final e in started.entries)
          if (e.value is num) '${e.key}': DateTime.fromMillisecondsSinceEpoch(
            ((e.value as num) * 1000).round(),
          ),
      };
      if (next.toString() != job.stageStarted.toString()) {
        job.stageStarted = next;
        changed = true;
      }
    }

    // 当前阶段的逐段进度（语音识别等长阶段）
    final running = m['running_stage'];
    if (running != job.runningStage) {
      job.runningStage = running is String ? running : null;
      changed = true;
    }
    final progressList = m['progress'];
    if (progressList is List) {
      double? pct;
      double? doneS;
      double? totalS;
      int? doneCount;
      int? totalCount;
      for (final item in progressList.reversed) {
        if (item is! Map || item['progress'] == null) continue;
        pct = (item['progress'] as num).toDouble();
        doneS = (item['done_s'] as num?)?.toDouble();
        totalS = (item['total_s'] as num?)?.toDouble();
        doneCount = (item['done'] as num?)?.toInt();
        totalCount = (item['total'] as num?)?.toInt();
        break;
      }
      if (pct != job.livePercent ||
          doneS != job.liveDoneS ||
          totalS != job.liveTotalS ||
          doneCount != job.liveDoneCount ||
          totalCount != job.liveTotalCount) {
        job.livePercent = pct;
        job.liveDoneS = doneS;
        job.liveTotalS = totalS;
        job.liveDoneCount = doneCount;
        job.liveTotalCount = totalCount;
        changed = true;
      }
    }

    final artifacts = m['artifacts'];
    if (artifacts is List) {
      final next = [
        for (final a in artifacts)
          ArtifactItem(
            name: '${(a as Map)['name']}',
            desc: '${a['desc'] ?? ''}',
            isOutput: a['is_output'] == true,
          ),
      ];
      final sig = next.map((a) => '${a.name}:${a.isOutput}').join('|');
      final old = job.artifacts.map((a) => '${a.name}:${a.isOutput}').join('|');
      if (sig != old) {
        job.artifacts
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }

    final descriptions = m['descriptions'];
    if (descriptions is List && descriptions.isNotEmpty) {
      final next = [
        for (final d in descriptions)
          DescriptionRow.fromJson((d as Map).cast<String, Object?>()),
      ];
      final sig =
          next.map((d) => '${d.idx}:${d.coverage}:${d.summary}').join('|');
      final old = job.descriptions
          .map((d) => '${d.idx}:${d.coverage}:${d.summary}')
          .join('|');
      if (sig != old) {
        job.descriptions
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }

    final timeline = m['timeline'];
    if (timeline is List && timeline.isNotEmpty) {
      final next = [
        for (final t in timeline)
          TimelineBlock.fromJson((t as Map).cast<String, Object?>()),
      ];
      if (next.length != job.timeline.length) {
        job.timeline
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }

    final trace = m['trace'];
    if (trace is List && trace.isNotEmpty) {
      final next = [
        for (final t in trace)
          TraceSpanItem.fromJson((t as Map).cast<String, Object?>()),
      ];
      if (next.length != job.trace.length) {
        job.trace
          ..clear()
          ..addAll(next);
        changed = true;
      }
    }
    return changed;
  }

  String _stageSig(List<StageItem> stages) =>
      stages.map((s) => '${s.key}:${s.status}:${s.dur}').join('|');

  Future<void> setApiBase(String value) async {
    apiBase = value.trim();
    api.base = apiBase;
    await AppDb.setSetting('api_base', apiBase);
    notifyListeners();
    await checkHealth();
  }

  static String _two(int v) => v.toString().padLeft(2, '0');

  static String _stamp() {
    final n = DateTime.now();
    return '${n.year}-${_two(n.month)}-${_two(n.day)} ${_two(n.hour)}:${_two(n.minute)}';
  }

  @override
  void dispose() {
    _disposed = true;
    _toastTimer?.cancel();
    _healthTimer?.cancel();
    _syncTimer?.cancel();
    super.dispose();
  }
}
