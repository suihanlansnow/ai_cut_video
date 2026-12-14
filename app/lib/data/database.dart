import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sqflite/sqflite.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import 'models.dart';
import 'seed.dart';

/// 本地数据层：SQLite（桌面走 sqflite_common_ffi，移动端走系统 SQLite）。
///
/// 桌面端优先把库放在**工程目录**的 `work/mixcut.db`，与后端 FastAPI 共用同一份数据；
/// 找不到工程根（例如把 exe 单独拷走运行）时退回系统应用支持目录。
class AppDb {
  AppDb._();

  static Database? _db;

  static Future<Database> get instance async {
    if (_db != null) return _db!;
    _db = await _open();
    return _db!;
  }

  /// 工程目录下的 work 路径；找不到工程根时返回 null。
  static String? projectWorkDir() => _projectWorkDir();

  /// 工程目录下的产物目录（`runs/{run_id}` 所在位置）。
  static String? projectRunsDir() {
    final work = _projectWorkDir();
    if (work == null) return null;
    return p.join(p.dirname(work), 'runs');
  }

  /// 下载成片的保存目录：优先 `<工程根>/work/exports`。
  static Future<String> exportsDir() async {
    final work = _projectWorkDir();
    if (work != null) return p.join(work, 'exports');
    return p.join((await getApplicationSupportDirectory()).path, 'exports');
  }

  /// 从当前目录 / 可执行文件目录向上找工程根（同时存在 main.py 与 aicut/）。
  static String? _projectWorkDir() {
    bool isProjectRoot(Directory d) =>
        File(p.join(d.path, 'main.py')).existsSync() &&
        Directory(p.join(d.path, 'aicut')).existsSync();
    for (final start in <Directory>[
      Directory.current,
      File(Platform.resolvedExecutable).parent,
    ]) {
      var dir = start;
      for (var i = 0; i < 8; i++) {
        if (isProjectRoot(dir)) return p.join(dir.path, 'work');
        final parent = dir.parent;
        if (parent.path == dir.path) break;
        dir = parent;
      }
    }
    return null;
  }

  static Future<Database> _open() async {
    if (kIsWeb) {
      throw UnsupportedError('Web 端暂未接入 sqlite3 wasm，请使用 Windows / Android 构建');
    }
    String dir;
    if (Platform.isWindows || Platform.isLinux || Platform.isMacOS) {
      sqfliteFfiInit();
      databaseFactory = databaseFactoryFfi;
      final work = _projectWorkDir();
      if (work != null) {
        Directory(work).createSync(recursive: true);
        dir = work;
      } else {
        dir = (await getApplicationSupportDirectory()).path;
      }
    } else {
      dir = await getDatabasesPath();
    }
    final path = p.join(dir, 'mixcut.db');
    return databaseFactory.openDatabase(
      path,
      options: OpenDatabaseOptions(
        version: 2,
        onCreate: _create,
        onUpgrade: _upgrade,
        // 后端与客户端可能同时读写同一个库文件，WAL 降低互锁概率
        onConfigure: (db) => db.execute('PRAGMA journal_mode=WAL'),
      ),
    );
  }

  /// 老库补列：素材的分析产物指针（出片复用分析结果用）。
  static Future<void> _upgrade(Database db, int oldVersion, int newVersion) async {
    if (oldVersion >= 2) return;
    final cols = await db.rawQuery('PRAGMA table_info(sources)');
    if (cols.any((c) => c['name'] == 'analysis_run_id')) return;
    await db.execute('ALTER TABLE sources ADD COLUMN analysis_run_id TEXT');
  }

  static Future<void> _create(Database db, int version) async {
    await db.execute('''
      CREATE TABLE sources(
        id TEXT PRIMARY KEY, name TEXT, path TEXT, type TEXT,
        duration_s REAL, dur_label TEXT, res TEXT, fps TEXT, size_label TEXT,
        audio TEXT, lang TEXT, status TEXT, shots INTEGER, segments_total INTEGER,
        avg_seg REAL, asr_words INTEGER, asr_blocks INTEGER, asr_rtf REAL,
        note TEXT, created_at TEXT, analysis_run_id TEXT
      )''');
    await db.execute('''
      CREATE TABLE segments(
        id INTEGER PRIMARY KEY AUTOINCREMENT, source_id TEXT, idx INTEGER,
        time_label TEXT, dur REAL, title TEXT, summary TEXT, coverage REAL,
        roles TEXT, signals TEXT, rating INTEGER DEFAULT 0
      )''');
    await db.execute('''
      CREATE TABLE jobs(
        id TEXT PRIMARY KEY, source TEXT, source_type TEXT, instruction TEXT,
        status TEXT, target TEXT, target_duration_s INTEGER, ratio TEXT,
        created_at TEXT, end_to_end REAL, degradations INTEGER, current_stage INTEGER,
        no_edit INTEGER, narration INTEGER, meta TEXT, output TEXT,
        timeline_total REAL, descriptions TEXT, timeline TEXT, trace TEXT
      )''');
    await db.execute('''
      CREATE TABLE stages(
        job_id TEXT, stage_key TEXT, status TEXT, dur REAL,
        PRIMARY KEY(job_id, stage_key)
      )''');
    await db.execute('''
      CREATE TABLE artifacts(
        job_id TEXT, name TEXT, descr TEXT, is_output INTEGER,
        PRIMARY KEY(job_id, name)
      )''');
    await db.execute('''
      CREATE TABLE config_entries(
        key TEXT PRIMARY KEY, group_name TEXT, label TEXT, env TEXT,
        type TEXT, value TEXT, descr TEXT, sort INTEGER
      )''');
    await db.execute('''
      CREATE TABLE stats(
        stage TEXT PRIMARY KEY, label TEXT, p50 REAL, p95 REAL, max REAL
      )''');
    await db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)');
  }

  /// 测试用：在指定路径（或内存库）上打开，跳过 path_provider。
  static Future<Database> openForTest(String path) async {
    sqfliteFfiInit();
    databaseFactory = databaseFactoryFfi;
    _db = await databaseFactory.openDatabase(
      path,
      options: OpenDatabaseOptions(version: 2, onCreate: _create, onUpgrade: _upgrade),
    );
    return _db!;
  }

  // ── 查询 ─────────────────────────────────────────────
  static Future<List<SourceItem>> sources() async {
    final db = await instance;
    final rows = await db.query('sources', orderBy: 'created_at DESC');
    return rows.map(SourceItem.fromMap).toList();
  }

  static Future<List<SegmentItem>> segments(String sourceId) async {
    final db = await instance;
    final rows =
        await db.query('segments', where: 'source_id = ?', whereArgs: [sourceId], orderBy: 'idx');
    return rows.map(SegmentItem.fromMap).toList();
  }

  static Future<List<JobItem>> jobs() async {
    final db = await instance;
    final rows = await db.query('jobs', orderBy: 'created_at DESC');
    final result = <JobItem>[];
    for (final row in rows) {
      final job = JobItem.fromMap(row);
      final stages = await db.query('stages', where: 'job_id = ?', whereArgs: [job.id]);
      final byKey = {for (final s in stages) s['stage_key'] as String: StageItem.fromMap(s)};
      job.stages
        ..clear()
        ..addAll(kStages.map((d) => byKey[d.key] ?? StageItem(key: d.key, status: 'pend')));
      final arts = await db.query('artifacts', where: 'job_id = ?', whereArgs: [job.id]);
      job.artifacts.addAll(arts.map(ArtifactItem.fromMap));
      result.add(job);
    }
    return result;
  }

  static Future<List<ConfigField>> config() async {
    final db = await instance;
    final rows = await db.query('config_entries', orderBy: 'sort');
    return rows
        .map((m) => ConfigField(
              key: m['key'] as String,
              group: m['group_name'] as String,
              label: m['label'] as String,
              env: m['env'] as String,
              type: m['type'] as String,
              value: m['value'] as String,
              desc: m['descr'] as String? ?? '',
              sort: (m['sort'] as num?)?.toInt() ?? 0,
            ))
        .toList();
  }

  static Future<List<StatRow>> stats() async {
    final db = await instance;
    final rows = await db.query('stats');
    return rows
        .map((m) => StatRow(
              stage: m['stage'] as String,
              label: m['label'] as String,
              p50: (m['p50'] as num).toDouble(),
              p95: (m['p95'] as num).toDouble(),
              max: (m['max'] as num).toDouble(),
            ))
        .toList();
  }

  // ── 写入 ─────────────────────────────────────────────
  static Future<void> saveJob(JobItem job) async {
    final db = await instance;
    await db.insert('jobs', job.toMap(), conflictAlgorithm: ConflictAlgorithm.replace);
    await db.delete('stages', where: 'job_id = ?', whereArgs: [job.id]);
    for (final s in job.stages) {
      await db.insert('stages', s.toMap(job.id), conflictAlgorithm: ConflictAlgorithm.replace);
    }
    await db.delete('artifacts', where: 'job_id = ?', whereArgs: [job.id]);
    for (final a in job.artifacts) {
      await db.insert('artifacts', a.toMap(job.id), conflictAlgorithm: ConflictAlgorithm.replace);
    }
  }

  static Future<void> saveJobDescriptions(JobItem job) async {
    final db = await instance;
    await db.update('jobs', {'descriptions': job.toMap()['descriptions']},
        where: 'id = ?', whereArgs: [job.id]);
  }

  static Future<void> saveSource(SourceItem source) async {
    final db = await instance;
    await db.insert('sources', source.toMap(), conflictAlgorithm: ConflictAlgorithm.replace);
  }

  static Future<void> deleteSource(String id) async {
    final db = await instance;
    await db.delete('sources', where: 'id = ?', whereArgs: [id]);
    await db.delete('segments', where: 'source_id = ?', whereArgs: [id]);
  }

  static Future<void> saveConfigValue(String key, String value) async {
    final db = await instance;
    await db.update('config_entries', {'value': value}, where: 'key = ?', whereArgs: [key]);
  }

  static Future<String?> setting(String key) async {
    final db = await instance;
    final rows = await db.query('settings', where: 'key = ?', whereArgs: [key]);
    return rows.isEmpty ? null : rows.first['value'] as String?;
  }

  static Future<void> setSetting(String key, String value) async {
    final db = await instance;
    await db.insert('settings', {'key': key, 'value': value},
        conflictAlgorithm: ConflictAlgorithm.replace);
  }

  static Future<void> seedIfEmpty() async {
    final db = await instance;
    final count = Sqflite.firstIntValue(await db.rawQuery('SELECT COUNT(*) FROM jobs')) ?? 0;
    if (count > 0) return;
    final data = buildSeedData();
    for (final s in data.sources) {
      await saveSource(s);
      for (final seg in data.segments) {
        if (seg.sourceId != s.id) continue;
        await db.insert('segments', seg.toMap());
      }
    }
    for (final j in data.jobs) {
      await saveJob(j);
    }
    for (final f in data.config) {
      await db.insert('config_entries', {
        'key': f.key,
        'group_name': f.group,
        'label': f.label,
        'env': f.env,
        'type': f.type,
        'value': f.value,
        'descr': f.desc,
        'sort': f.sort,
      }, conflictAlgorithm: ConflictAlgorithm.replace);
    }
    for (final s in data.stats) {
      await db.insert('stats', {
        'stage': s.stage,
        'label': s.label,
        'p50': s.p50,
        'p95': s.p95,
        'max': s.max,
      }, conflictAlgorithm: ConflictAlgorithm.replace);
    }
    await setSetting('api_base', 'http://127.0.0.1:8000');
  }
}
