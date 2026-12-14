import 'package:material_ui/material_ui.dart';

import '../state/app_state.dart';
import '../theme/tokens.dart';
import 'primitives.dart';

class NavItemDef {
  const NavItemDef(this.view, this.label, this.icon, {this.badge});

  final String view;
  final String label;
  final IconData icon;
  final String? badge;
}

const navGroups = <(String, List<NavItemDef>)>[
  (
    '工作台',
    [
      NavItemDef('overview', '总览', Icons.grid_view_outlined),
      NavItemDef('media', '素材库', Icons.movie_outlined),
      NavItemDef('new', '生成成片', Icons.play_circle_outline),
      NavItemDef('runs', '运行记录', Icons.list_alt_outlined),
      NavItemDef('stats', '性能统计', Icons.bar_chart),
    ]
  ),
  (
    '系统',
    [
      NavItemDef('config', '配置', Icons.settings_outlined),
      NavItemDef('repair', '描述修复', Icons.refresh),
      NavItemDef('api', 'API 文档', Icons.code),
      NavItemDef('cli', 'CLI 参考', Icons.terminal),
      NavItemDef('system', '系统结构', Icons.folder_outlined),
    ]
  ),
];

const titles = <String, (String, String)>{
  'overview': ('总览', '工作台实时状态与作业动态'),
  'new': ('生成成片', '选素材、勾选参与分段后出片；分析结果可在素材详情查看与纠偏'),
  'media': ('素材库', '源视频管理与分段查看'),
  'runs': ('运行记录', '全部作业的历史与产物'),
  'stats': ('性能统计', '跨运行分阶段耗时 p50 / p95 / max'),
  'config': ('配置', '全局参数，可用 AICUT_* 环境变量覆盖'),
  'repair': ('描述修复', '定点重写低覆盖率的分段描述，不重跑 ASR'),
  'api': ('API 文档', 'FastAPI 作业服务接口'),
  'cli': ('CLI 参考', '命令行入口与快速开始'),
  'system': ('系统结构', '工程目录 / 产物结构 / 已验证场景 / 已知限制'),
  'job': ('作业详情', ''),
};

class AppShell extends StatelessWidget {
  const AppShell({super.key, required this.state, required this.body});

  final AppState state;
  final Widget body;

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < T.breakpoint;
    return Scaffold(
      backgroundColor: T.bg,
      drawer: narrow ? Drawer(width: T.sidebarW, child: _Sidebar(state: state, inDrawer: true)) : null,
      body: Row(children: [
        if (!narrow) _Sidebar(state: state),
        Expanded(
          child: Column(children: [
            _Topbar(state: state, narrow: narrow),
            Expanded(
              child: SingleChildScrollView(
                padding: EdgeInsets.fromLTRB(narrow ? 16 : 28, narrow ? 16 : 22, narrow ? 16 : 28, 40),
                child: Align(
                  alignment: Alignment.topCenter,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: T.contentMaxW),
                    child: body,
                  ),
                ),
              ),
            ),
          ]),
        ),
      ]),
    );
  }
}

class _Sidebar extends StatelessWidget {
  const _Sidebar({required this.state, this.inDrawer = false});

  final AppState state;
  final bool inDrawer;

  bool _active(String view) =>
      state.route.view == view || (state.route.view == 'job' && view == 'runs');

  @override
  Widget build(BuildContext context) {
    final running = state.runningCount;
    return Container(
      width: T.sidebarW,
      color: T.surface,
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 18, 16, 14),
          child: Row(children: [
            Container(
              width: 32,
              height: 32,
              decoration: BoxDecoration(
                gradient: const LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [T.accent, T.accentStrong],
                ),
                borderRadius: BorderRadius.circular(9),
              ),
              child: const Icon(Icons.movie_creation_outlined, size: 17, color: Colors.white),
            ),
            const SizedBox(width: 10),
            const Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('混剪台', style: T.brand),
                SizedBox(height: 2),
                Text('AI CUT VIDEO · v0.1.0',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 10, color: T.faint, letterSpacing: 0.2)),
              ]),
            ),
          ]),
        ),
        Expanded(
          child: ListView(
            padding: const EdgeInsets.symmetric(horizontal: 10),
            children: [
              for (final g in navGroups) ...[
                Padding(
                  padding: const EdgeInsets.fromLTRB(8, 14, 8, 6),
                  child: Text(g.$1,
                      style: const TextStyle(
                          fontSize: 10.5, fontWeight: FontWeight.w700, color: T.faint, letterSpacing: 0.8)),
                ),
                for (final it in g.$2) _navItem(context, it, running),
              ],
            ],
          ),
        ),
        Container(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 14),
          decoration: const BoxDecoration(border: Border(top: BorderSide(color: T.border))),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            _healthRow('Ollama', 'qwen2.5:7b', state.llmOnline),
            const SizedBox(height: 5),
            _healthRow('faster-whisper', 'CUDA', state.asrOnline),
            const SizedBox(height: 5),
            _healthRow('作业服务', state.apiOnline ? '在线' : '离线', state.apiOnline),
            const SizedBox(height: 8),
            const Text('全本地 · 零云端依赖', style: TextStyle(fontSize: 10.5, color: T.faint)),
          ]),
        ),
      ]),
    );
  }

  Widget _navItem(BuildContext context, NavItemDef it, int running) {
    final active = _active(it.view);
    final count = switch (it.view) {
      'media' => state.sources.length,
      'runs' => state.jobs.length,
      'api' => 6,
      'cli' => 5,
      _ => 0,
    };
    return Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: Material(
        color: active ? T.accentSoft : Colors.transparent,
        borderRadius: BorderRadius.circular(7),
        child: InkWell(
          borderRadius: BorderRadius.circular(7),
          onTap: () {
            state.nav(it.view);
            if (inDrawer) Navigator.of(context).maybePop();
          },
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
            child: Row(children: [
              Icon(it.icon, size: 16, color: active ? T.accentStrong : T.muted),
              const SizedBox(width: 9),
              Expanded(
                child: Text(
                  it.label,
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: active ? FontWeight.w600 : FontWeight.w500,
                    color: active ? T.accentStrong : T.muted,
                  ),
                ),
              ),
              if (it.view == 'runs' && running > 0)
                Container(
                  width: 6,
                  height: 6,
                  margin: const EdgeInsets.only(right: 5),
                  decoration: const BoxDecoration(color: T.info, shape: BoxShape.circle),
                ),
              if (count > 0)
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                  decoration: BoxDecoration(
                    color: active ? T.surface : T.fgSoft,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: T.monoText('$count', size: 10.5, color: active ? T.accentStrong : T.faint),
                ),
            ]),
          ),
        ),
      ),
    );
  }

  Widget _healthRow(String name, String value, bool ok) => Row(children: [
        Container(
          width: 6,
          height: 6,
          decoration: BoxDecoration(
            color: ok ? T.success : T.faint,
            shape: BoxShape.circle,
          ),
        ),
        const SizedBox(width: 7),
        Expanded(
          child: Text(name,
              style: const TextStyle(fontSize: 11.5, color: T.muted), overflow: TextOverflow.ellipsis),
        ),
        Text(value, style: T.mono(size: 10.5, color: T.faint)),
      ]);
}

class _Topbar extends StatelessWidget {
  const _Topbar({required this.state, required this.narrow});

  final AppState state;
  final bool narrow;

  @override
  Widget build(BuildContext context) {
    final t = titles[state.route.view] ?? const ('', '');
    final isJob = state.route.view == 'job';
    final title = state.route.view == 'media' && state.route.id != null
        ? ('素材详情', state.sourceById(state.route.id)?.name ?? '')
        : t;
    return Container(
      padding: EdgeInsets.symmetric(horizontal: narrow ? 14 : 28, vertical: 12),
      decoration: const BoxDecoration(
        color: T.surface,
        border: Border(bottom: BorderSide(color: T.border)),
      ),
      child: Row(children: [
        if (narrow)
          Builder(
            builder: (ctx) => IconButton(
              icon: const Icon(Icons.menu, size: 20, color: T.muted),
              onPressed: () => Scaffold.of(ctx).openDrawer(),
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 34, minHeight: 34),
            ),
          ),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(
              isJob ? '作业 / ${title.$2}' : '混剪台 / ${title.$1}',
              style: const TextStyle(fontSize: 11, color: T.faint),
            ),
            const SizedBox(height: 2),
            Row(children: [
              Text(title.$1, style: T.h1),
              if (!isJob && !narrow) ...[
                const SizedBox(width: 10),
                Flexible(
                  child: Text(title.$2,
                      style: const TextStyle(fontSize: 12, color: T.faint),
                      overflow: TextOverflow.ellipsis),
                ),
              ],
            ]),
          ]),
        ),
        if (!narrow) ...[
          Pill(
            text: state.apiOnline ? '服务在线' : '本地模式',
            fg: state.apiOnline ? T.success : T.muted,
            bg: state.apiOnline ? T.successSoft : T.fgSoft,
            dot: state.apiOnline ? T.success : T.faint,
          ),
          const SizedBox(width: 8),
        ],
        IconButton(
          tooltip: '刷新',
          icon: const Icon(Icons.refresh, size: 18, color: T.muted),
          onPressed: () => state.reload().then((_) => state.checkHealth()),
        ),
        const SizedBox(width: 4),
        AppButton(
          label: narrow ? '' : '生成成片',
          icon: Icons.play_circle_outline,
          onTap: () => state.nav('new'),
        ),
      ]),
    );
  }
}

class ToastHost extends StatelessWidget {
  const ToastHost({super.key, required this.child, required this.message});

  final Widget child;
  final String? message;

  @override
  Widget build(BuildContext context) => Stack(children: [
        child,
        if (message != null)
          Positioned(
            left: 0,
            right: 0,
            bottom: 26,
            child: Center(
              child: AnimatedOpacity(
                opacity: 1,
                duration: const Duration(milliseconds: 160),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 9),
                  decoration: BoxDecoration(
                    color: T.dark,
                    borderRadius: BorderRadius.circular(T.radius),
                    boxShadow: [
                      BoxShadow(
                        color: T.dark.withValues(alpha: 0.25),
                        blurRadius: 18,
                        offset: const Offset(0, 6),
                      ),
                    ],
                  ),
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    const Icon(Icons.check_circle_outline, size: 15, color: Color(0xFF7ED08A)),
                    const SizedBox(width: 8),
                    Text(message!,
                        style: const TextStyle(fontSize: 12.5, color: Color(0xFFF2F5F7))),
                  ]),
                ),
              ),
            ),
          ),
      ]);
}
