import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

import 'package:mixcut_studio/app.dart';
import 'package:mixcut_studio/data/database.dart';
import 'package:mixcut_studio/data/models.dart';
import 'package:mixcut_studio/state/app_state.dart';
import 'package:mixcut_studio/widgets/shell.dart';
import 'package:mixcut_studio/widgets/table.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('阶段定义', () {
    test('共 11 个阶段且预算为正', () {
      expect(kStages.length, 11);
      for (final s in kStages) {
        expect(s.budget, greaterThan(0), reason: s.key);
        expect(s.name, isNotEmpty);
      }
      expect(kStages.first.key, 'llm_probe');
      expect(kStages.last.key, 'render');
    });
  });

  group('SQLite 数据层', () {
    test('建表 + 种子数据 + 查询', () async {
      await AppDb.openForTest(inMemoryDatabasePath);
      await AppDb.seedIfEmpty();

      final sources = await AppDb.sources();
      expect(sources.length, 3);
      expect(sources.map((s) => s.id), contains('src_ted_talk'));

      final jobs = await AppDb.jobs();
      expect(jobs.length, 6);
      final ted = jobs.firstWhere((j) => j.id == 'run_20261212_ted_asr');
      expect(ted.status, 'completed');
      expect(ted.noEdit, isTrue);
      expect(ted.stages.length, 11);
      expect(ted.descriptions, isNotEmpty);
      expect(ted.trace, isNotEmpty);
      expect(ted.artifacts, isNotEmpty);

      final wed = jobs.firstWhere((j) => j.id == 'run_20261212_wedding_10min');
      expect(wed.output?.duration, '10:00.3');
      expect(wed.timelineTotal, closeTo(600.3, 0.01));
      expect(wed.timeline.length, 8);

      final segs = await AppDb.segments('src_ted_talk');
      expect(segs.length, 10);
      expect(segs.first.roles, isNotEmpty);
      expect(segs.first.signals['停顿'], greaterThan(0));

      final cfg = await AppDb.config();
      expect(cfg.length, greaterThan(30));
      expect(cfg.map((c) => c.group).toSet(), contains('大模型 · LLMConfig'));

      final stats = await AppDb.stats();
      expect(stats.length, 9);

      // 再次 seed 不应重复插入
      await AppDb.seedIfEmpty();
      expect((await AppDb.jobs()).length, 6);
    });

    test('写入作业与配置回写', () async {
      await AppDb.openForTest(inMemoryDatabasePath);
      await AppDb.seedIfEmpty();
      final job = (await AppDb.jobs())
          .firstWhere((j) => j.id == 'run_20261212_ted_asr');
      job.status = 'failed';
      job.descriptions.first.coverage = 1.0;
      await AppDb.saveJob(job);
      await AppDb.saveJobDescriptions(job);
      final again = (await AppDb.jobs()).firstWhere((j) => j.id == job.id);
      expect(again.status, 'failed');

      await AppDb.saveConfigValue('LLM_MODEL', 'qwen2.5:7b');
      final cfg = await AppDb.config();
      expect(cfg.firstWhere((c) => c.key == 'LLM_MODEL').value, 'qwen2.5:7b');
    });
  });

  group('页面渲染', () {
    testWidgets('12 个路由在桌面宽度下渲染无异常', (tester) async {
      final state = AppState();
      // 建库与读取必须在 fake-async 之外执行，否则 ffi 数据库的消息永远等不到。
      await tester.runAsync(() async {
        await AppDb.openForTest(inMemoryDatabasePath);
        await AppDb.seedIfEmpty();
        await state.reload();
        for (final s in await AppDb.sources()) {
          await state.loadSegments(s.id);
        }
      });

      tester.view.physicalSize = const Size(1440, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      const routes = <RouteState>[
        RouteState('overview'),
        RouteState('new'),
        RouteState('job', 'run_20261212_ted_asr'),
        RouteState('media'),
        RouteState('media', 'src_ted_talk'),
        RouteState('runs'),
        RouteState('stats'),
        RouteState('config'),
        RouteState('repair'),
        RouteState('api'),
        RouteState('cli'),
        RouteState('system'),
      ];
      for (final r in routes) {
        state.nav(r.view, id: r.id);
        await tester.pumpWidget(MaterialApp(
          home: AppShell(state: state, body: buildRouteScreen(state)),
        ));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(tester.takeException(), isNull, reason: r.path);
      }
    });
  });

  group('Shell', () {
    testWidgets('桌面宽度下渲染侧边栏与标题', (tester) async {
      tester.view.physicalSize = const Size(1440, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);

      final state = AppState();
      await tester.pumpWidget(MaterialApp(
        home: AppShell(
          state: state,
          body: const CardBoxForTest(
            child: DsTable(
              cols: [DsCol('运行 ID'), DsCol('状态')],
              rows: [
                [Text('run_demo'), Text('已完成')],
              ],
            ),
          ),
        ),
      ));
      await tester.pump();

      expect(find.text('混剪台'), findsOneWidget);
      expect(find.text('总览'), findsWidgets);
      expect(find.text('新建作业'), findsWidgets);
      expect(find.text('run_demo'), findsOneWidget);
    });
  });
}

/// 测试中避免依赖 primitives 的实现细节，仅包一层背景色。
class CardBoxForTest extends StatelessWidget {
  const CardBoxForTest({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => ColoredBox(color: Colors.white, child: child);
}
