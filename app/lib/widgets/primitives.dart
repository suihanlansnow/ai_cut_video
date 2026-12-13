import 'package:material_ui/material_ui.dart';

import '../theme/tokens.dart';

class StatusMeta {
  const StatusMeta(this.label, this.fg, this.bg);

  final String label;
  final Color fg;
  final Color bg;
}

const statusMeta = <String, StatusMeta>{
  'queued': StatusMeta('排队中', T.muted, Color(0x0F121C23)),
  'running': StatusMeta('运行中', T.info, Color(0x1F2266A4)),
  'completed': StatusMeta('已完成', T.success, Color(0x21006C15)),
  'failed': StatusMeta('失败', T.danger, Color(0x1FB71824)),
};

class Pill extends StatelessWidget {
  const Pill({super.key, required this.text, required this.fg, required this.bg, this.dot});

  factory Pill.status(String status) {
    final m = statusMeta[status] ?? statusMeta['queued']!;
    return Pill(text: m.label, fg: m.fg, bg: m.bg, dot: m.fg);
  }

  final String text;
  final Color fg;
  final Color bg;
  final Color? dot;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(999)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          if (dot != null) ...[
            Container(width: 6, height: 6, decoration: BoxDecoration(color: dot, shape: BoxShape.circle)),
            const SizedBox(width: 6),
          ],
          Text(text,
              style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600, color: fg, height: 1.4)),
        ]),
      );
}

class BadgeText extends StatelessWidget {
  const BadgeText(this.text, {super.key, this.tone = 'default'});

  final String text;
  final String tone;

  @override
  Widget build(BuildContext context) {
    final (fg, bg) = switch (tone) {
      'rule' => (T.warn, T.warnSoft),
      'accent' => (T.accentStrong, T.accentSoft),
      'info' => (T.info, T.infoSoft),
      _ => (T.muted, T.fgSoft),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(5)),
      child: Text(text, style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: fg)),
    );
  }
}

class CardBox extends StatelessWidget {
  const CardBox({super.key, required this.child, this.padding = EdgeInsets.zero, this.margin});

  final Widget child;
  final EdgeInsetsGeometry padding;
  final EdgeInsetsGeometry? margin;

  @override
  Widget build(BuildContext context) => Container(
        margin: margin,
        padding: padding,
        decoration: BoxDecoration(
          color: T.surface,
          border: Border.all(color: T.border),
          borderRadius: BorderRadius.circular(T.radiusLg),
          boxShadow: [
            BoxShadow(
              color: T.fg.withValues(alpha: 0.035),
              blurRadius: 2,
              offset: const Offset(0, 1),
            ),
          ],
        ),
        child: child,
      );
}

class SectionHead extends StatelessWidget {
  const SectionHead({
    super.key,
    required this.title,
    this.action,
    this.onAction,
    this.sub,
  });

  final String title;
  final String? action;
  final VoidCallback? onAction;
  final String? sub;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 10),
        child: Row(children: [
          Text(title, style: T.cardTitle.copyWith(fontSize: 13.5)),
          if (sub != null) ...[
            const SizedBox(width: 8),
            Text(sub!, style: T.tiny),
          ],
          const Spacer(),
          if (action != null)
            InkWell(
              onTap: onAction,
              borderRadius: BorderRadius.circular(6),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
                child: Row(children: [
                  Text(action!,
                      style: const TextStyle(fontSize: 12, color: T.accentStrong, fontWeight: FontWeight.w600)),
                  const Icon(Icons.chevron_right, size: 14, color: T.accentStrong),
                ]),
              ),
            ),
        ]),
      );
}

class KpiCard extends StatelessWidget {
  const KpiCard({
    super.key,
    required this.label,
    required this.value,
    this.unit,
    required this.foot,
    this.dot = T.success,
  });

  final String label;
  final String value;
  final String? unit;
  final String foot;
  final Color dot;

  @override
  Widget build(BuildContext context) => CardBox(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Container(width: 7, height: 7, decoration: BoxDecoration(color: dot, shape: BoxShape.circle)),
            const SizedBox(width: 7),
            Text(label, style: const TextStyle(fontSize: 12, color: T.muted, fontWeight: FontWeight.w500)),
          ]),
          const SizedBox(height: 10),
          Row(crossAxisAlignment: CrossAxisAlignment.baseline, textBaseline: TextBaseline.alphabetic, children: [
            Text(value,
                style: T.mono(size: 26, weight: FontWeight.w600).copyWith(letterSpacing: -0.6)),
            if (unit != null) ...[
              const SizedBox(width: 3),
              Text(unit!, style: const TextStyle(fontSize: 12, color: T.faint)),
            ],
          ]),
          const SizedBox(height: 6),
          Text(foot, style: T.tiny),
        ]),
      );
}

class ProgressTrack extends StatelessWidget {
  const ProgressTrack({super.key, required this.value, this.color = T.info, this.height = 7});

  final double value;
  final Color color;
  final double height;

  @override
  Widget build(BuildContext context) => ClipRRect(
        borderRadius: BorderRadius.circular(999),
        child: Container(
          height: height,
          color: T.fgSoft,
          child: FractionallySizedBox(
            alignment: Alignment.centerLeft,
            widthFactor: value.clamp(0.0, 1.0),
            child: Container(decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(999))),
          ),
        ),
      );
}

class BudgetTrack extends StatelessWidget {
  const BudgetTrack({super.key, required this.ratio, this.over = false, this.width = 96});

  final double ratio;
  final bool over;
  final double width;

  @override
  Widget build(BuildContext context) => SizedBox(
        width: width,
        child: ProgressTrack(value: ratio, color: over ? T.danger : T.accent, height: 5),
      );
}

class AppButton extends StatelessWidget {
  const AppButton({
    super.key,
    required this.label,
    this.icon,
    this.onTap,
    this.kind = 'primary',
    this.dense = false,
  });

  final String label;
  final IconData? icon;
  final VoidCallback? onTap;
  final String kind; // primary / secondary / ghost
  final bool dense;

  @override
  Widget build(BuildContext context) {
    final (bg, fg, bd) = switch (kind) {
      'primary' => (T.accentStrong, T.onAccent, T.accentStrong),
      'secondary' => (T.surface, T.fg, T.borderStrong),
      _ => (Colors.transparent, T.muted, Colors.transparent),
    };
    final disabled = onTap == null;
    return Opacity(
      opacity: disabled ? 0.45 : 1,
      child: Material(
        color: bg,
        borderRadius: BorderRadius.circular(T.radius),
        child: InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(T.radius),
          child: Container(
            padding: EdgeInsets.symmetric(horizontal: dense ? 9 : 13, vertical: dense ? 5 : 8),
            decoration: BoxDecoration(
              border: Border.all(color: bd),
              borderRadius: BorderRadius.circular(T.radius),
            ),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              if (icon != null) ...[
                Icon(icon, size: dense ? 14 : 15, color: fg),
                const SizedBox(width: 6),
              ],
              Text(label,
                  style: TextStyle(fontSize: dense ? 12 : 13, fontWeight: FontWeight.w600, color: fg)),
            ]),
          ),
        ),
      ),
    );
  }
}

class FieldLabel extends StatelessWidget {
  const FieldLabel(this.text, {super.key, this.hint});

  final String text;
  final String? hint;

  @override
  Widget build(BuildContext context) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(text,
              style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: T.fg)),
          if (hint != null)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(hint!, style: T.tiny.copyWith(height: 1.4)),
            ),
        ],
      );
}

class Mono extends StatelessWidget {
  const Mono(this.text, {super.key, this.size = 12.5, this.color = T.fg, this.weight = FontWeight.w400});

  final String text;
  final double size;
  final Color color;
  final FontWeight weight;

  @override
  Widget build(BuildContext context) => Text(text, style: T.mono(size: size, color: color, weight: weight));
}

class IdCell extends StatelessWidget {
  const IdCell(this.text, {super.key, this.onTap});

  final String text;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) => InkWell(
        onTap: onTap,
        child: Text(
          text,
          style: T.mono(size: 12, color: T.accentStrong, weight: FontWeight.w600),
        ),
      );
}

class EmptyState extends StatelessWidget {
  const EmptyState(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 44),
        child: Center(child: Text(text, style: const TextStyle(fontSize: 13, color: T.faint))),
      );
}

class KvRow extends StatelessWidget {
  const KvRow(this.k, this.v, {super.key, this.mono = true});

  final String k;
  final String v;
  final bool mono;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(
            width: 132,
            child: Text(k, style: T.tiny.copyWith(color: T.muted, height: 1.5)),
          ),
          Expanded(
            child: Text(v,
                style: mono
                    ? T.mono(size: 12, weight: FontWeight.w500)
                    : const TextStyle(fontSize: 12.5, color: T.fg)),
          ),
        ]),
      );
}
