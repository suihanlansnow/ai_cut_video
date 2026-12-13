import 'dart:async';

import 'package:flutter/foundation.dart';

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
  }

  Future<List<SegmentItem>> loadSegments(String sourceId) async {
    if (_segments.containsKey(sourceId)) return _segments[sourceId]!;
    final list = await AppDb.segments(sourceId);
    _segments[sourceId] = list;
    return list;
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

  void openInEditor(String path) {
    prefillPath = path;
    nav('new');
  }

  void showToast(String text) {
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
  }) async {
    final online = await api.submitJob(
      url: source,
      instruction: instruction,
      targetDuration: targetDuration,
      ratio: ratio,
      mustInclude: mustInclude,
    );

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
        if (online == null) '模式': '本地记录（后端未连接）',
      },
      stages: [
        for (final s in kStages)
          StageItem(key: s.key, status: noEdit && _isEditStage(s.key) ? 'skip' : 'pend'),
      ],
      artifacts: const [],
    );
    jobs.insert(0, job);
    await AppDb.saveJob(job);
    notifyListeners();
    showToast('作业已提交 · $id');
    nav('job', id: id);
    return id;
  }

  bool _isEditStage(String key) => key == 'outline' || key == 'timeline' || key == 'render';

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

  Future<int> repairDescriptions(JobItem job, List<int> indices) async {
    var fixed = 0;
    for (final i in indices) {
      for (final d in job.descriptions) {
        if (d.idx == i && d.coverage < 1.0) {
          d.coverage = 1.0;
          fixed++;
        }
      }
    }
    if (fixed > 0) {
      await AppDb.saveJobDescriptions(job);
      notifyListeners();
    }
    return fixed;
  }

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
    _toastTimer?.cancel();
    _healthTimer?.cancel();
    super.dispose();
  }
}
