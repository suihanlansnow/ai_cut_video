import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class CliReferenceScreen extends StatelessWidget {
  const CliReferenceScreen({super.key});

  static const _commands = <(String, String, String)>[
    (
      'run',
      'python main.py run --url <URL> [--instruction ...] [--duration 45] [--ratio 9:16] [--must ...] [--no-edit]',
      '跑一次完整混剪：下载 → 探测 → ASR → 分段 → 理解 → 主线 → 时间轴 → 合成'
    ),
    (
      'serve',
      'python main.py serve --host 127.0.0.1 --port 8000',
      '启动 FastAPI 作业服务，供本客户端或浏览器调用'
    ),
    (
      'stats',
      'python main.py stats --last 50',
      '跨运行分阶段耗时统计（p50 / p95 / max）'
    ),
    (
      'trace',
      'python main.py trace --run-id <run_id>',
      '打印某次运行的完整 span 树，含超预算标记'
    ),
    (
      'repair',
      'python main.py repair --run-id <run_id> --threshold 0.7',
      '只重写覆盖率不达标的分段描述，不重跑 ASR；覆盖前自动备份'
    ),
  ];

  static const _quickStart = '''# 1. 安装依赖
pip install -r requirements.txt

# 2. 启动本地大模型
ollama serve
ollama pull qwen2.5:3b && ollama pull qwen2.5:7b

# 3. 跑一次混剪
python main.py run --url "http://example.com/video.mp4" \\
  --instruction "讲清楚这个产品的三个卖点" --duration 45

# 4. 只做拉取 + 分段 + 理解
python main.py run --url "file:///data/movie.mp4" --no-edit''';

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      for (final c in _commands) ...[
        CardBox(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: T.fgSoft,
                  borderRadius: BorderRadius.circular(5),
                ),
                child: Text(c.$1,
                    style: T.mono(size: 11, weight: FontWeight.w700, color: T.fg)),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(c.$3, style: const TextStyle(fontSize: 12, color: T.muted)),
              ),
              IconButton(
                tooltip: '复制命令',
                icon: const Icon(Icons.copy_all_outlined, size: 15, color: T.faint),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: c.$2));
                },
              ),
            ]),
            const SizedBox(height: 6),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(11),
              decoration: BoxDecoration(
                color: T.dark,
                borderRadius: BorderRadius.circular(T.radius),
              ),
              child: Text(c.$2,
                  style: T.mono(size: 11.5, color: T.codeText).copyWith(height: 1.55)),
            ),
          ]),
        ),
        const SizedBox(height: 10),
      ],
      const SizedBox(height: 6),
      const SectionHead(title: '快速开始'),
      Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: T.dark,
          borderRadius: BorderRadius.circular(T.radiusLg),
        ),
        child: Stack(children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Text(_quickStart,
                style: T.mono(size: 11.5, color: T.codeText).copyWith(height: 1.7)),
          ),
          Positioned(
            right: 0,
            top: 0,
            child: IconButton(
              icon: const Icon(Icons.copy_all_outlined, size: 14, color: T.previewMuted),
              onPressed: () => Clipboard.setData(const ClipboardData(text: _quickStart)),
            ),
          ),
        ]),
      ),
    ]);
  }
}
