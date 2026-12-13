import 'package:material_ui/material_ui.dart';

import '../theme/tokens.dart';
import '../widgets/primitives.dart';

class ApiDocsScreen extends StatelessWidget {
  const ApiDocsScreen({super.key});

  static const _endpoints = <(String, String, String, String)>[
    (
      'GET',
      '/health',
      '服务状态、runs 目录、LLM / ASR 配置摘要',
      '{"status":"ok","runs_dir":"H:/project/ai_cut_video/runs","llm":{"model":"qwen2.5:3b"},"asr":{"model":"small"}}'
    ),
    (
      'POST',
      '/jobs',
      '提交作业：url、instruction、target_duration、ratio、must_include',
      '{"url":"http://example.com/a.mp4","instruction":"三个卖点","target_duration":45,"ratio":"9:16"}'
    ),
    (
      'GET',
      '/jobs/{job_id}',
      '查询状态与进度事件，成功时附 latency',
      '{"job_id":"run_20261213_ab12","status":"running","progress":[{"stage":"asr"}]}'
    ),
    (
      'GET',
      '/jobs/{job_id}/trace',
      '该作业的完整 span 列表（含预算与超预算标记）',
      '[{"name":"asr","duration_ms":101980,"budget_ms":2400000,"over_budget":false}]'
    ),
    (
      'GET',
      '/jobs/{job_id}/output',
      '下载成片 mp4（application/octet-stream）',
      '二进制流 · runs/<job_id>/output.mp4'
    ),
    (
      'GET',
      '/stats?last=50',
      '跨运行性能统计：分阶段 p50 / p95 / max',
      '{"runs":50,"stages":{"asr":{"p50_ms":7700,"p95_ms":112800}}}'
    ),
  ];

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: T.surface,
          border: Border.all(color: T.border),
          borderRadius: BorderRadius.circular(T.radius),
        ),
        child: const Row(children: [
          Icon(Icons.link, size: 15, color: T.faint),
          SizedBox(width: 8),
          Text('Base URL  ', style: TextStyle(fontSize: 12, color: T.faint)),
          Text('http://127.0.0.1:8000', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600)),
          SizedBox(width: 12),
          Expanded(
            child: Text('启动：python main.py serve --port 8000',
                style: TextStyle(fontSize: 11.5, color: T.faint)),
          ),
        ]),
      ),
      const SizedBox(height: 14),
      for (final e in _endpoints) ...[
        CardBox(
          padding: const EdgeInsets.all(14),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Row(children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                decoration: BoxDecoration(
                  color: e.$1 == 'GET' ? T.infoSoft : T.accentSoft,
                  borderRadius: BorderRadius.circular(5),
                ),
                child: Text(e.$1,
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w700,
                      color: e.$1 == 'GET' ? T.info : T.accentStrong,
                    )),
              ),
              const SizedBox(width: 8),
              Mono(e.$2, size: 13, weight: FontWeight.w600),
              const Spacer(),
              Text(e.$3, style: const TextStyle(fontSize: 11.5, color: T.faint)),
            ]),
            const SizedBox(height: 10),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(11),
              decoration: BoxDecoration(
                color: T.dark,
                borderRadius: BorderRadius.circular(T.radius),
              ),
              child: Text(
                e.$4,
                style: T.mono(size: 11.5, color: T.codeText).copyWith(height: 1.55),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 10),
      ],
      const SizedBox(height: 6),
      const Text(
        '作业为串行执行：一次 run 会占满 GPU（whisper + 7B），服务端已限制同时只跑一个作业。',
        style: TextStyle(fontSize: 11.5, color: T.faint),
      ),
    ]);
  }
}
