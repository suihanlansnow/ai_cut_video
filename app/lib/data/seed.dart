import 'models.dart';

/// 首次启动时写入的演示数据：与设计稿 res/mixcut-studio.html 保持同一批素材与作业。
class SeedData {
  SeedData({
    required this.sources,
    required this.segments,
    required this.jobs,
    required this.config,
    required this.stats,
  });

  final List<SourceItem> sources;
  final List<SegmentItem> segments;
  final List<JobItem> jobs;
  final List<ConfigField> config;
  final List<StatRow> stats;
}

const _sig = <String, double>{
  '停顿': 0.94,
  '标点': 1.0,
  '话题': 0.31,
  '镜头': 0.0,
  '能量': 0.28,
  '承接': 0.0,
};

StageItem _st(String key, String status, double? dur) =>
    StageItem(key: key, status: status, dur: dur);

List<StageItem> _stages({required int done, required int skip}) => [
      for (var i = 0; i < kStages.length; i++)
        _st(kStages[i].key, i < done ? 'done' : (i < done + skip ? 'skip' : 'pend'),
            i < done ? [0.6, 0.5, 0.7, 1.9, 0.7, 101.98, 1.2, 151.6, 31.8, 7.2, 39.7][i] : null),
    ];

SeedData buildSeedData() {
  final sources = <SourceItem>[
    SourceItem(
      id: 'src_ted_talk',
      name: 'ted_talk.mp4',
      path: 'downloads/ted_talk.mp4',
      type: 'local',
      durationS: 857,
      durLabel: '14:17',
      res: '1920×1080',
      fps: '30',
      sizeLabel: '1.24GB',
      audio: '48kHz 立体声',
      lang: 'en',
      status: 'parsed',
      shots: 54,
      segmentsTotal: 54,
      avgSeg: 15.9,
      asrWords: 2401,
      asrBlocks: 202,
      asrRtf: 0.119,
      note: '展示代表性 10 / 54 段',
      createdAt: '2026-12-12 14:22',
    ),
    SourceItem(
      id: 'src_wedding_dvd',
      name: 'wedding_dvd',
      path: 'data/VIDEO_TS/*.VOB（3 分片）',
      type: 'dvd',
      durationS: 3614,
      durLabel: '60:14',
      res: '720×576',
      fps: '25',
      sizeLabel: '4.31GB',
      audio: '48kHz（96% 音乐）',
      lang: '—',
      status: 'parsed',
      shots: 253,
      segmentsTotal: 30,
      avgSeg: 120,
      asrWords: null,
      asrBlocks: 3,
      asrRtf: null,
      note: '展示代表性 8 / 30 章',
      createdAt: '2026-12-12 18:05',
    ),
    SourceItem(
      id: 'src_music_mv',
      name: 'music_mv.mp4',
      path: 'downloads/music_mv.mp4',
      type: 'local',
      durationS: 216,
      durLabel: '03:36',
      res: '1920×1080',
      fps: '30',
      sizeLabel: '412MB',
      audio: '44.1kHz 音乐',
      lang: '—',
      status: 'parsed',
      shots: 24,
      segmentsTotal: 6,
      avgSeg: 36,
      asrWords: null,
      asrBlocks: 0,
      asrRtf: null,
      note: '无语音 · 按镜头切分',
      createdAt: '2026-12-11 20:40',
    ),
  ];

  final tedSegments = <(String, String, double, String, String, List<String>)>[
    ('00:01–00:27', '00:01–00:27', 25.7, '离家上大学', '作者第一次离家上大学时的心情与期待', ['观点']),
    ('00:28–00:39', '00:28–00:39', 11.3, '表面之下的真实', '表面现象之下的真实感受', ['hook', '解释']),
    ('00:58–01:09', '00:58–01:09', 11.3, '幻想的完美状态', '幻想的完美状态，以及随之而来的意外', ['hook']),
    ('01:10–01:20', '01:10–01:20', 9.5, '第一个声音', '离开研讨会时听到一个平静的声音预言将发生的事', ['观点']),
    ('01:32–01:48', '01:32–01:48', 15.5, '第三人称旁白', '描述持续存在的第三人称叙述', ['hook']),
    ('02:22–02:30', '02:22–02:30', 8.2, '朋友的惊恐', '把听到声音的事告诉朋友，朋友惊恐，证明这是个错误', ['观点']),
    ('04:11–05:57', '04:11–05:57', 106.1, '对抗升级', '用攻击性姿态回应声音，声音因此更敌意', ['冲突']),
    ('05:58–06:19', '05:58–06:19', 20.4, '自我救赎', '明白最终要靠自我救赎，雪再晚也会到五月', ['总结']),
    ('07:50–08:14', '07:50–08:14', 24.2, '声音的含义', '声音不是敌人，是对创伤的有意义回应', ['解释']),
    ('13:47–13:57', '13:47–13:57', 9.6, '致谢收束', '感谢医生：别只听别人说你是谁', ['观点']),
  ];

  final weddingSegments = <(String, double, String, String, List<String>)>[
    ('00:48–01:28', 40, '片头字卡', '片头 My Wedding 字卡与婚纱写真', ['hook']),
    ('10:00–11:30', 90, '大双喜', '大双喜、门贴心形喜字、门牌 23 号', ['案例']),
    ('14:00–16:40', 160, '厨房备菜', '厨房备菜：洗、切、炒', ['案例']),
    ('20:00–21:00', 60, '新娘化妆', '新娘化妆（画面字幕）', ['案例']),
    ('28:20–31:20', 180, '接亲队伍上街', '锣鼓、红绸、过马路', ['冲突']),
    ('33:50–39:00', 310, '婚礼仪式', '主持人开场、新人台上、致谢', ['观点']),
    ('44:20–49:55', 335, '敬酒开始', '逐桌敬酒，长辈为主', ['案例']),
    ('58:00–58:40', 40, '大合影', '新人 + 长辈大合影', ['总结']),
  ];

  final mvSegments = <(String, double, String, String, List<String>)>[
    ('00:00–00:36', 36, '前奏', '城市夜景空镜，音乐前奏', ['hook']),
    ('00:36–01:12', 36, '主歌一', '歌手在街角独唱', ['观点']),
    ('01:12–01:48', 36, '主歌二', '雨中奔跑的慢镜头', ['观点']),
    ('01:48–02:24', 36, '副歌', '灯光切换，群舞段落', ['冲突']),
    ('02:24–03:00', 36, '桥段', '空镜与特写交替', ['解释']),
    ('03:00–03:36', 36, '尾声', '画面渐暗，署名出现', ['总结']),
  ];

  final segments = <SegmentItem>[
    for (var i = 0; i < tedSegments.length; i++)
      SegmentItem(
        sourceId: 'src_ted_talk',
        idx: i,
        time: tedSegments[i].$1,
        dur: tedSegments[i].$3,
        title: tedSegments[i].$4,
        summary: tedSegments[i].$5,
        coverage: 1.0,
        roles: tedSegments[i].$6,
        signals: _sig,
      ),
    for (var i = 0; i < weddingSegments.length; i++)
      SegmentItem(
        sourceId: 'src_wedding_dvd',
        idx: i,
        time: weddingSegments[i].$1,
        dur: weddingSegments[i].$2,
        title: weddingSegments[i].$3,
        summary: weddingSegments[i].$4,
        coverage: 0.92,
        roles: weddingSegments[i].$5,
        signals: const {'停顿': 0.2, '标点': 0.15, '话题': 0.42, '镜头': 0.86, '能量': 0.35, '承接': 0.0},
      ),
    for (var i = 0; i < mvSegments.length; i++)
      SegmentItem(
        sourceId: 'src_music_mv',
        idx: i,
        time: mvSegments[i].$1,
        dur: mvSegments[i].$2,
        title: mvSegments[i].$3,
        summary: mvSegments[i].$4,
        coverage: 0.78,
        roles: mvSegments[i].$5,
        signals: const {'停顿': 0.1, '标点': 0.15, '话题': 0.55, '镜头': 0.92, '能量': 0.48, '承接': 0.0},
      ),
  ];

  final descriptions = <DescriptionRow>[
    for (var i = 0; i < tedSegments.length; i++)
      DescriptionRow(
        idx: i,
        time: tedSegments[i].$1,
        summary: tedSegments[i].$5,
        coverage: i == 3 ? 0.62 : (i == 6 ? 0.68 : 1.0),
        roles: tedSegments[i].$6,
      ),
  ];

  final timeline = <TimelineBlock>[
    TimelineBlock(label: '片头', start: 0, dur: 22, tone: 'accent'),
    TimelineBlock(label: '备婚', start: 22, dur: 56, tone: 'info'),
    TimelineBlock(label: '梳妆', start: 78, dur: 74, tone: 'accent'),
    TimelineBlock(label: '迎亲', start: 152, dur: 62, tone: 'warn'),
    TimelineBlock(label: '仪式', start: 214, dur: 118, tone: 'info'),
    TimelineBlock(label: '喜宴', start: 332, dur: 96, tone: 'warn'),
    TimelineBlock(label: '合影', start: 428, dur: 110, tone: 'success'),
    TimelineBlock(label: '尾声', start: 538, dur: 62, tone: 'accent'),
  ];

  final trace = <TraceSpanItem>[
    TraceSpanItem(name: 'pipeline.run', dur: 215.33, budget: null, over: false, depth: 0),
    TraceSpanItem(name: 'asr', dur: 101.98, budget: 2400, over: false),
    TraceSpanItem(name: 'describe', dur: 151.6, budget: 1800, over: false),
    TraceSpanItem(name: 'scene', dur: 6.12, budget: 300, over: false),
    TraceSpanItem(name: 'segment', dur: 1.2, budget: 120, over: false),
    TraceSpanItem(name: 'probe', dur: 0.08, budget: 60, over: false),
  ];

  final noEditArtifacts = [
    ArtifactItem(name: 'input.json', desc: '运行输入与配置快照', isOutput: false),
    ArtifactItem(name: 'probe.json', desc: '视频规格', isOutput: false),
    ArtifactItem(name: 'audio.json', desc: '停顿数、停顿总时长、BPM、能量帧数', isOutput: false),
    ArtifactItem(name: 'shots.json', desc: '镜头切点', isOutput: false),
    ArtifactItem(name: 'asr.json', desc: '语种、词块（词级时间戳）', isOutput: false),
    ArtifactItem(name: 'segments.json', desc: '分段 + 边界分数', isOutput: false),
    ArtifactItem(name: 'descriptions.json', desc: '分段理解（含 coverage）', isOutput: false),
    ArtifactItem(name: 'latency.json', desc: '分阶段耗时 / 预算 / 吞吐 / 降级', isOutput: false),
    ArtifactItem(name: 'trace.jsonl', desc: '全链路 span', isOutput: false),
  ];

  final fullArtifacts = [
    ...noEditArtifacts,
    ArtifactItem(name: 'outline.json', desc: '叙事主线', isOutput: false),
    ArtifactItem(name: 'timeline.json', desc: '最终时间轴', isOutput: false),
    ArtifactItem(name: 'output.mp4', desc: '成片', isOutput: true),
  ];

  final jobs = <JobItem>[
    JobItem(
      id: 'run_20261213_product_demo',
      source: 'https://example.com/product-launch.mp4',
      sourceType: 'url',
      instruction: '讲清楚这个产品的卖点',
      status: 'running',
      target: '45s · 9:16',
      targetDurationS: 45,
      ratio: '9:16',
      createdAt: '2026-12-13 16:41',
      currentStage: 5,
      stages: [
        _st('llm_probe', 'done', 0.6),
        _st('download', 'done', 45.2),
        _st('probe', 'done', 0.7),
        _st('audio', 'done', 1.9),
        _st('scene', 'done', 6.0),
        _st('asr', 'run', null),
        _st('segment', 'pend', null),
        _st('describe', 'pend', null),
        _st('outline', 'pend', null),
        _st('timeline', 'pend', null),
        _st('render', 'pend', null),
      ],
      meta: {'probe': '1080p · 30fps · 3:52', 'asr': '识别中…'},
      artifacts: const [],
    ),
    JobItem(
      id: 'run_20261212_ted_asr',
      source: '本地 · ted_talk.mp4',
      sourceType: 'local',
      instruction: '提取核心观点，剪出 5 分钟精华',
      status: 'completed',
      target: '仅分段+理解 · 16:9',
      targetDurationS: 45,
      ratio: '16:9',
      createdAt: '2026-12-12 14:22',
      endToEnd: 215.33,
      currentStage: 7,
      noEdit: true,
      stages: _stages(done: 8, skip: 3),
      meta: const {
        'RTF': '0.119',
        '词数': '2401',
        '句块': '202',
        '分段': '54',
        'LLM 调用': '69',
        '吞吐': '46.9 tok/s',
        '覆盖率': '1.00',
      },
      descriptions: descriptions,
      artifacts: noEditArtifacts,
      trace: trace,
    ),
    JobItem(
      id: 'run_20261212_wedding_10min',
      source: '本地 · wedding_dvd（3 分片）',
      sourceType: 'dvd',
      instruction: '剪一条 10 分钟婚庆片，保留全部仪式环节',
      status: 'completed',
      target: '600s · 16:9',
      targetDurationS: 600,
      ratio: '16:9',
      createdAt: '2026-12-12 18:30',
      endToEnd: 372.4,
      currentStage: 10,
      stages: [
        for (var i = 0; i < kStages.length; i++)
          _st(kStages[i].key, 'done', [0.5, 58.0, 0.6, 12.4, 19.6, 96.2, 2.4, 12.1, 21.7, 14.8, 133.9][i]),
      ],
      meta: const {'成片': '600.32s', '体积': '634MB', '响度': '-17.1 LUFS', '旁白': '8 段'},
      output: OutputInfo(duration: '10:00.3', res: '1920×1080', size: '634MB', lufs: '-17.1'),
      timelineTotal: 600.3,
      timeline: timeline,
      artifacts: fullArtifacts,
      trace: [
        TraceSpanItem(name: 'pipeline.run', dur: 372.4, budget: null, over: false, depth: 0),
        TraceSpanItem(name: 'asr', dur: 96.2, budget: 2400, over: false),
        TraceSpanItem(name: 'render', dur: 133.9, budget: 2400, over: false),
        TraceSpanItem(name: 'download', dur: 58.0, budget: 900, over: false),
      ],
    ),
    JobItem(
      id: 'run_20261212_music_mv',
      source: '本地 · music_mv.mp4',
      sourceType: 'local',
      instruction: '按音乐节奏剪一条 3 分钟 MV',
      status: 'completed',
      target: '216s · 9:16',
      targetDurationS: 216,
      ratio: '9:16',
      createdAt: '2026-12-12 11:08',
      endToEnd: 63.7,
      currentStage: 10,
      stages: [
        for (final k in kStages) _st(k.key, 'done', 1.2),
      ],
      meta: const {'分段': '6', '切点': '24', '人声': '无'},
      output: OutputInfo(duration: '12:33', res: '1080×1920', size: '412MB', lufs: '-16.0'),
      timelineTotal: 753,
      timeline: const [],
      artifacts: noEditArtifacts,
      trace: [
        TraceSpanItem(name: 'pipeline.run', dur: 63.7, budget: null, over: false, depth: 0),
      ],
    ),
    JobItem(
      id: 'run_20261211_failed',
      source: 'https://www.douyin.com/jingxuan?modal_id=7717963',
      sourceType: 'url',
      instruction: '把这条视频拆成分段并理解',
      status: 'failed',
      target: '仅分段+理解 · 9:16',
      targetDurationS: 45,
      ratio: '9:16',
      createdAt: '2026-12-11 22:14',
      endToEnd: 58.6,
      degradations: 3,
      currentStage: 1,
      stages: [
        _st('llm_probe', 'done', 0.6),
        _st('download', 'fail', 58.0),
        for (final k in kStages.skip(2)) _st(k.key, 'skip', null),
      ],
      meta: const {'原因': '直链被反爬拦截，需浏览器取流'},
    ),
    JobItem(
      id: 'run_20261211_story_5m',
      source: '本地 · wedding_dvd（3 分片）',
      sourceType: 'dvd',
      instruction: '出一条有故事性的 6 分钟版，单一背景乐，无人声',
      status: 'completed',
      target: '358s · 16:9',
      targetDurationS: 358,
      ratio: '16:9',
      createdAt: '2026-12-11 09:52',
      endToEnd: 288.1,
      currentStage: 10,
      stages: [
        for (final k in kStages) _st(k.key, 'done', 18.0),
      ],
      meta: const {'段落': '26', '转场': '25', '响度': '-16.0 LUFS'},
      output: OutputInfo(duration: '05:58', res: '1920×1080', size: '394MB', lufs: '-16.0'),
      timelineTotal: 358,
      artifacts: fullArtifacts,
    ),
  ];

  final config = <ConfigField>[
    _cfg('LLM_ENABLED', '大模型 · LLMConfig', '启用大模型', 'LLM_*', 'bool', 'true', '关闭后全链路走规则兜底', 1),
    _cfg('LLM_HOST', '大模型 · LLMConfig', 'Ollama 地址', 'LLM_*', 'text', 'http://127.0.0.1:11434', '', 2),
    _cfg('LLM_MODEL', '大模型 · LLMConfig', '描述模型', 'LLM_*', 'text', 'qwen2.5:3b', '分段理解用快模型', 3),
    _cfg('LLM_MODEL_OUTLINE', '大模型 · LLMConfig', '主线模型', 'LLM_*', 'text', 'qwen2.5:7b', '叙事主线用强模型', 4),
    _cfg('LLM_DESCRIBE_WORKERS', '大模型 · LLMConfig', '描述并发', 'LLM_*', 'text', '2', '与 Ollama 槽位对齐', 5),
    _cfg('LLM_NUM_CTX', '大模型 · LLMConfig', '上下文长度', 'LLM_*', 'text', '4096', '显存预算关键', 6),
    _cfg('LLM_NUM_PREDICT', '大模型 · LLMConfig', '最大输出 token', 'LLM_*', 'text', '1200', '', 7),
    _cfg('LLM_TEMPERATURE', '大模型 · LLMConfig', '采样温度', 'LLM_*', 'text', '0.2', '', 8),
    _cfg('LLM_KEEP_ALIVE', '大模型 · LLMConfig', '驻留时间', 'LLM_*', 'text', '30m', '', 9),
    _cfg('LLM_TRUST_ENV_PROXY', '大模型 · LLMConfig', '走系统代理', 'LLM_*', 'bool', 'false', '本机必须 false', 10),
    _cfg('LLM_MAX_RETRIES', '大模型 · LLMConfig', '重试次数', 'LLM_*', 'text', '1', '', 11),
    _cfg('LLM_TIMEOUT', '大模型 · LLMConfig', '单次超时 (s)', 'LLM_*', 'text', '180', '', 12),
    _cfg('ASR_MODEL_SIZE', '语音识别 · ASRConfig', '模型规格', 'ASR_*', 'text', 'small', '', 20),
    _cfg('ASR_DEVICE', '语音识别 · ASRConfig', '设备', 'ASR_*', 'text', 'auto', '', 21),
    _cfg('ASR_COMPUTE_TYPE', '语音识别 · ASRConfig', '计算精度', 'ASR_*', 'text', 'auto', '', 22),
    _cfg('ASR_LANGUAGE', '语音识别 · ASRConfig', '语种', 'ASR_*', 'text', 'auto', '三窗口投票', 23),
    _cfg('ASR_BEAM_SIZE', '语音识别 · ASRConfig', 'Beam 宽度', 'ASR_*', 'text', '5', '', 24),
    _cfg('ASR_VAD_FILTER', '语音识别 · ASRConfig', 'VAD 过滤', 'ASR_*', 'bool', 'true', '', 25),
    _cfg('SEGMENT_MIN_SEGMENT_S', '语义分段 · SegmentConfig', '最小段长 (s)', 'SEGMENT_*', 'text', '8', '', 30),
    _cfg('SEGMENT_MAX_SEGMENT_S', '语义分段 · SegmentConfig', '最大段长 (s)', 'SEGMENT_*', 'text', '90', '', 31),
    _cfg('SEGMENT_MIN_SENTENCES', '语义分段 · SegmentConfig', '最少句数', 'SEGMENT_*', 'text', '3', '', 32),
    _cfg('SEGMENT_LAM_DISPERSION', '语义分段 · SegmentConfig', '发散惩罚 λ', 'SEGMENT_*', 'text', '0.55', '', 33),
    _cfg('SEGMENT_FORCE_BOUNDARY', '语义分段 · SegmentConfig', '强制边界分', 'SEGMENT_*', 'text', '0.82', '', 34),
    _cfg('RENDER_TARGET_DURATION_S', '剪辑 / 渲染', '默认目标时长 (s)', 'RENDER_*', 'text', '45', '', 40),
    _cfg('RENDER_CANDIDATES_PER_BEAT', '剪辑 / 渲染', '每 beat 召回数', 'RENDER_*', 'text', '8', '', 41),
    _cfg('RENDER_MAX_BLOCKS_TOTAL', '剪辑 / 渲染', '时间轴最大片段', 'RENDER_*', 'text', '40', '', 42),
    _cfg('RENDER_SAME_SOURCE_STREAK_S', '剪辑 / 渲染', '同源连续上限 (s)', 'RENDER_*', 'text', '12', '', 43),
    _cfg('RENDER_FPS', '剪辑 / 渲染', '帧率', 'RENDER_*', 'text', '30', '', 44),
    _cfg('RENDER_CRF', '剪辑 / 渲染', 'CRF', 'RENDER_*', 'text', '20', '', 45),
    _cfg('RENDER_PRESET', '剪辑 / 渲染', '预设', 'RENDER_*', 'text', 'veryfast', '', 46),
    _cfg('RENDER_LOUDNESS_LUFS', '剪辑 / 渲染', '响度 (LUFS)', 'RENDER_*', 'text', '-14', '', 47),
    _cfg('RENDER_HANDLE_MS', '剪辑 / 渲染', '片段余量 (ms)', 'RENDER_*', 'text', '150', '', 48),
    _cfg('RENDER_SIZE', '剪辑 / 渲染', '分辨率', 'RENDER_*', 'text', '1080×1920', '竖屏默认', 49),
  ];

  final stats = <StatRow>[
    StatRow(stage: 'describe', label: '分段理解', p50: 11.9, p95: 174.8, max: 175.9),
    StatRow(stage: 'asr', label: '语音识别', p50: 7.7, p95: 112.8, max: 459.1),
    StatRow(stage: 'describe_batch', label: '理解批处理', p50: 100.8, p95: 105.4, max: 105.4),
    StatRow(stage: 'render_clip', label: '单段裁切', p50: 22.0, p95: 48.4, max: 48.5),
    StatRow(stage: 'download', label: '素材接入', p50: 0.498, p95: 45.2, max: 58.0),
    StatRow(stage: 'timeline', label: '时间轴', p50: 14.8, p95: 29.4, max: 36.1),
    StatRow(stage: 'outline', label: '叙事主线', p50: 2.3, p95: 20.9, max: 31.8),
    StatRow(stage: 'render_assemble', label: '成片装配', p50: 12.2, p95: 13.5, max: 14.8),
    StatRow(stage: 'scene', label: '镜头切分', p50: 0.733, p95: 6.0, max: 19.6),
  ];

  return SeedData(
    sources: sources,
    segments: segments,
    jobs: jobs,
    config: config,
    stats: stats,
  );
}

ConfigField _cfg(String key, String group, String label, String env, String type, String value,
        String desc, int sort) =>
    ConfigField(
      key: key,
      group: group,
      label: label,
      env: env,
      type: type,
      value: value,
      desc: desc,
      sort: sort,
    );
