import 'package:material_ui/material_ui.dart';

import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class SystemStructureScreen extends StatelessWidget {
  const SystemStructureScreen({super.key});

  static const _tree = '''ai_cut_video/
├── main.py                 CLI 入口
├── aicut/
│   ├── config.py           配置与耗时预算
│   ├── media.py            下载 / 探测 / PCM / 能量 / 镜头
│   ├── speech.py           ASR + 整句块 + 语种投票
│   ├── segment.py          六信号打分 + 约束 DP + 完整性修复
│   ├── understand.py       分段理解 + 覆盖率自检 / 修复
│   ├── edit.py             主线 → 召回 → 时间轴 → 三重校验
│   ├── render.py           裁切 / xfade / loudnorm
│   ├── pipeline.py         端到端编排
│   ├── api.py              FastAPI 作业服务
│   ├── llm.py              Ollama 客户端
│   └── tracing.py          span / 预算 / 聚合统计
├── app/                    Flutter 客户端（本项目）
├── docs/                   功能 / 实现 / 审查文档
├── res/                    设计稿
└── runs/                   运行产物''';

  static const _artifacts = '''runs/run_<ts>_<hash>/
├── input.json          输入与配置快照
├── probe.json          视频规格
├── audio.json          停顿 / BPM / 能量帧
├── shots.json          镜头切点
├── asr.json            语种 + 词级时间戳
├── segments.json       分段 + 边界分数
├── descriptions.json   分段理解（含 coverage）
├── outline.json        叙事主线
├── blocks.json         检索目录
├── candidates.json     每拍召回
├── timeline.json       最终时间轴
├── render.json         编码参数与实际时长
├── latency.json        分阶段耗时 / 预算 / 吞吐 / 降级
├── trace.jsonl         全链路 span
├── manifest.json       状态 / 版本 / 工件哈希
├── output.mp4          成片
└── media/source.mp4    素材副本''';

  static const _scenarios = <(String, String)>[
    ('抖音等反爬页面', '直链不可得时用浏览器取 DASH 流分别下载再合流'),
    ('无语音素材（婚礼 / MV）', 'ASR 判空不阻断，改用镜头切点 + 抽帧核对拆分'),
    ('DVD 多分片 VOB', 'PTS 全片连续，按「文件起止区间」映射切点'),
    ('单一背景乐铺设', '自动挑最平稳的 300s 音乐窗，淡入淡出接缝延展'),
    ('切片 + 字幕', '只在安全句界下刀，逐条生成 SRT'),
    ('故事版成片', '六幕结构 + 溶解/黑场转场，全程无旁白'),
  ];

  static const _limits = <String>[
    '只支持直链与本地文件，不内置各站点解析器（反爬页面需先自行取流）',
    '无视觉理解模型，画面内容依赖抽帧核对或画面内字幕',
    '转场为硬切 / 溶解 / 黑场，无 3D、遮罩类复杂转场',
    '默认竖屏 1080×1920，横屏素材会被裁切或加黑边',
    '时间轴切点未与音乐节拍对齐（无 beat detection）',
    '8GB 显存下 7B 全量驻留需要严格控制 num_ctx × parallel',
  ];

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final narrow = c.maxWidth < 900;
      final trees = Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Expanded(child: _codeCard('工程目录', _tree)),
        const SizedBox(width: 12),
        Expanded(child: _codeCard('产物结构', _artifacts)),
      ]);
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        const SectionHead(title: '目录与产物'),
        if (narrow)
          Column(children: [
            _codeCard('工程目录', _tree),
            const SizedBox(height: 12),
            _codeCard('产物结构', _artifacts),
          ])
        else
          trees,
        const SizedBox(height: 18),
        const SectionHead(title: '已验证场景'),
        CardBox(
          child: Column(children: [
            for (var i = 0; i < _scenarios.length; i++)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                decoration: BoxDecoration(
                  border: Border(
                    bottom: BorderSide(
                      color: i == _scenarios.length - 1
                          ? Colors.transparent
                          : T.border.withValues(alpha: 0.7),
                    ),
                  ),
                ),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Icon(Icons.check_circle_outline, size: 14, color: T.success),
                  const SizedBox(width: 9),
                  SizedBox(
                    width: narrow ? 120 : 190,
                    child: Text(_scenarios[i].$1,
                        style: const TextStyle(
                            fontSize: 12.5, fontWeight: FontWeight.w600, height: 1.4)),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(_scenarios[i].$2,
                        style: const TextStyle(fontSize: 12, color: T.muted, height: 1.45)),
                  ),
                ]),
              ),
          ]),
        ),
        const SizedBox(height: 18),
        const SectionHead(title: '已知限制'),
        CardBox(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
          child: Column(children: [
            for (final l in _limits)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 6),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  const Padding(
                    padding: EdgeInsets.only(top: 5),
                    child: Icon(Icons.circle, size: 5, color: T.faint),
                  ),
                  const SizedBox(width: 9),
                  Expanded(
                    child: Text(l,
                        style: const TextStyle(fontSize: 12.5, color: T.muted, height: 1.5)),
                  ),
                ]),
              ),
          ]),
        ),
      ]);
    });
  }

  Widget _codeCard(String title, String code) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SectionHead(title: title),
          Container(
            padding: const EdgeInsets.all(13),
            decoration: BoxDecoration(
              color: T.dark,
              borderRadius: BorderRadius.circular(T.radiusLg),
            ),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Text(code,
                  style: T.mono(size: 10.5, color: T.codeText).copyWith(height: 1.6)),
            ),
          ),
        ],
      );
}
