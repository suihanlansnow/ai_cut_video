import 'package:material_ui/material_ui.dart';

/// 设计令牌：取自 res/mixcut-studio.html 的 oklch 变量并换算为 sRGB。
class T {
  T._();

  // 基础色
  static const bg = Color(0xFFF6F9FC);
  static const surface = Color(0xFFFFFFFF);
  static const fg = Color(0xFF121C23);
  static const muted = Color(0xFF5A656D);
  static const faint = Color(0xFF8A949B);
  static const border = Color(0xFFD9DFE3);
  static const borderStrong = Color(0xFFC5CBD0);

  // 品牌与语义色
  static const accent = Color(0xFF299236);
  static const accentStrong = Color(0xFF006911);
  static const onAccent = Color(0xFFFCFCFC);
  static const success = Color(0xFF006C15);
  static const warn = Color(0xFF9A5500);
  static const danger = Color(0xFFB71824);
  static const info = Color(0xFF2266A4);

  // 深色面
  static const dark = Color(0xFF11171D);
  static const dark2 = Color(0xFF1A2026);
  static const codeText = Color(0xFFE4E4E4);
  static const previewMuted = Color(0xFF82878C);

  // 半透明底色（对应 CSS color-mix）
  static Color get fgSoft => fg.withValues(alpha: 0.05);
  static Color get accentSoft => accent.withValues(alpha: 0.12);
  static Color get successSoft => success.withValues(alpha: 0.13);
  static Color get warnSoft => warn.withValues(alpha: 0.15);
  static Color get dangerSoft => danger.withValues(alpha: 0.12);
  static Color get infoSoft => info.withValues(alpha: 0.12);

  // 尺寸
  static const double radius = 8;
  static const double radiusLg = 12;
  static const double sidebarW = 236;
  static const double contentMaxW = 1240;
  static const double breakpoint = 960;

  // 字体
  static const fontBody = 'Inter';
  static const fontMono = 'Consolas';
  static const fontFallback = <String>[
    'Segoe UI',
    'Microsoft YaHei',
    'PingFang SC',
    'Noto Sans CJK SC',
  ];
  static const monoFallback = <String>[
    'JetBrains Mono',
    'IBM Plex Mono',
    'Menlo',
    'Courier New',
    'monospace',
  ];

  // 文本样式
  static const body = TextStyle(fontSize: 14, height: 1.5, color: fg);
  static const h1 = TextStyle(
    fontSize: 17,
    fontWeight: FontWeight.w600,
    letterSpacing: -0.17,
    color: fg,
  );
  static const brand = TextStyle(
    fontSize: 15,
    fontWeight: FontWeight.w700,
    height: 1.2,
    color: fg,
  );
  static const cardTitle = TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: fg);
  static const nav = TextStyle(fontSize: 13.5, fontWeight: FontWeight.w500, color: muted);
  static const small = TextStyle(fontSize: 12.5, color: muted);
  static const tiny = TextStyle(fontSize: 11, color: faint);

  static TextStyle mono({
    double size = 12.5,
    FontWeight weight = FontWeight.w400,
    Color color = fg,
  }) =>
      TextStyle(
        fontFamily: fontMono,
        fontFamilyFallback: monoFallback,
        fontSize: size,
        fontWeight: weight,
        color: color,
        fontFeatures: const [FontFeature.tabularFigures()],
      );

  static Widget monoText(
    String text, {
    double size = 12.5,
    FontWeight weight = FontWeight.w400,
    Color color = fg,
  }) =>
      Text(text, style: mono(size: size, weight: weight, color: color));
}
