import 'package:material_ui/material_ui.dart';

import 'data/models.dart';
import 'screens/api_docs.dart';
import 'screens/cli_reference.dart';
import 'screens/config.dart';
import 'screens/job_detail.dart';
import 'screens/media_library.dart';
import 'screens/new_job.dart';
import 'screens/overview.dart';
import 'screens/repair.dart';
import 'screens/runs.dart';
import 'screens/source_detail.dart';
import 'screens/stats.dart';
import 'screens/system_structure.dart';
import 'state/app_state.dart';
import 'theme/tokens.dart';
import 'widgets/primitives.dart';
import 'widgets/shell.dart';

/// 按路由构建页面主体，供 App 与测试共用。
Widget buildRouteScreen(AppState s) {
  switch (s.route.view) {
    case 'new':
      return NewJobScreen(
        key: ValueKey('new-${s.prefillSourceId ?? s.prefillPath ?? ''}'),
        state: s,
      );
    case 'media':
      final src = s.sourceById(s.route.id);
      if (src != null) return SourceDetailScreen(key: ValueKey(src.id), state: s, source: src);
      return MediaLibraryScreen(state: s);
    case 'runs':
      return RunsScreen(state: s);
    case 'stats':
      return StatsScreen(state: s);
    case 'config':
      return ConfigScreen(state: s);
    case 'repair':
      return RepairScreen(state: s);
    case 'api':
      return const ApiDocsScreen();
    case 'cli':
      return const CliReferenceScreen();
    case 'system':
      return const SystemStructureScreen();
    case 'job':
      final job = s.jobById(s.route.id);
      if (job == null) {
        return const CardBox(
          padding: EdgeInsets.all(16),
          child: EmptyState('未找到该作业'),
        );
      }
      return JobDetailScreen(key: ValueKey(job.id), state: s, job: job);
    default:
      return OverviewScreen(state: s);
  }
}

class MixcutApp extends StatefulWidget {
  const MixcutApp({super.key});

  @override
  State<MixcutApp> createState() => _MixcutAppState();
}

class _MixcutAppState extends State<MixcutApp> {
  final AppState _state = AppState();

  @override
  void initState() {
    super.initState();
    _state.init();
  }

  @override
  void dispose() {
    _state.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: '混剪台 · AI CUT VIDEO',
      debugShowCheckedModeBanner: false,
      theme: _theme(),
      home: AnimatedBuilder(
        animation: _state,
        builder: (context, _) {
          if (_state.loading) {
            return const Scaffold(
              backgroundColor: T.bg,
              body: Center(child: CircularProgressIndicator(strokeWidth: 2)),
            );
          }
          if (_state.fatal != null) {
            return Scaffold(
              backgroundColor: T.bg,
              body: Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.storage_outlined, size: 28, color: T.danger),
                    const SizedBox(height: 10),
                    const Text('本地数据库初始化失败', style: T.h1),
                    const SizedBox(height: 6),
                    Text(_state.fatal!,
                        textAlign: TextAlign.center,
                        style: const TextStyle(fontSize: 12, color: T.muted)),
                  ]),
                ),
              ),
            );
          }
          return ToastHost(
            message: _state.toast?.text,
            child: AppShell(state: _state, body: buildRouteScreen(_state)),
          );
        },
      ),
    );
  }

  ThemeData _theme() {
    final base = ThemeData(
      useMaterial3: true,
      colorScheme: ColorScheme.fromSeed(
        seedColor: T.accent,
        surface: T.surface,
        brightness: Brightness.light,
      ),
      scaffoldBackgroundColor: T.bg,
      fontFamily: T.fontBody,
      fontFamilyFallback: T.fontFallback,
      splashFactory: InkSparkle.splashFactory,
      visualDensity: VisualDensity.standard,
    );
    return base.copyWith(
      dividerColor: T.border,
      textSelectionTheme: TextSelectionThemeData(
        cursorColor: T.accentStrong,
        selectionColor: T.accent.withValues(alpha: 0.2),
        selectionHandleColor: T.accentStrong,
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: T.surface,
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 11, vertical: 11),
        hintStyle: const TextStyle(fontSize: 13, color: T.faint),
        labelStyle: const TextStyle(fontSize: 13, color: T.muted),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(T.radius),
          borderSide: const BorderSide(color: T.border),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(T.radius),
          borderSide: const BorderSide(color: T.border),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(T.radius),
          borderSide: const BorderSide(color: T.accentStrong, width: 1.4),
        ),
        errorBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(T.radius),
          borderSide: const BorderSide(color: T.danger),
        ),
        focusedErrorBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(T.radius),
          borderSide: const BorderSide(color: T.danger, width: 1.4),
        ),
      ),
      checkboxTheme: CheckboxThemeData(
        fillColor: WidgetStateProperty.resolveWith(
          (states) => states.contains(WidgetState.selected) ? T.accentStrong : Colors.transparent,
        ),
        side: const BorderSide(color: T.borderStrong, width: 1.4),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(4)),
      ),
      dropdownMenuTheme: DropdownMenuThemeData(
        inputDecorationTheme: InputDecorationTheme(
          filled: true,
          fillColor: T.surface,
          isDense: true,
          contentPadding: const EdgeInsets.symmetric(horizontal: 11, vertical: 11),
          border: OutlineInputBorder(
            borderRadius: BorderRadius.circular(T.radius),
            borderSide: const BorderSide(color: T.border),
          ),
        ),
      ),
      scrollbarTheme: ScrollbarThemeData(
        thumbColor: WidgetStateProperty.all(T.faint.withValues(alpha: 0.45)),
        thickness: WidgetStateProperty.all(7),
        radius: const Radius.circular(999),
      ),
      textTheme: base.textTheme.apply(
        bodyColor: T.fg,
        displayColor: T.fg,
        fontFamily: T.fontBody,
        fontFamilyFallback: T.fontFallback,
      ),
    );
  }
}

/// 供测试与调试使用：读取阶段定义顺序
List<String> get stageKeys => kStages.map((e) => e.key).toList();
