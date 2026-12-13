import 'package:material_ui/material_ui.dart';

import '../theme/tokens.dart';

class DsCol {
  const DsCol(this.label, {this.flex = 2, this.right = false});

  final String label;
  final int flex;
  final bool right;
}

/// 数据表：样式对齐设计稿的 .ds（表头 11.5px faint，行高 40，分隔线 border）
class DsTable extends StatelessWidget {
  const DsTable({super.key, required this.cols, required this.rows, this.emptyText = '暂无数据'});

  final List<DsCol> cols;
  final List<List<Widget>> rows;
  final String emptyText;

  @override
  Widget build(BuildContext context) {
    if (rows.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 40),
        child: Center(child: Text(emptyText, style: const TextStyle(fontSize: 13, color: T.faint))),
      );
    }
    return LayoutBuilder(builder: (context, constraints) {
      final table = SizedBox(
        width: constraints.maxWidth < 860 ? 860 : constraints.maxWidth,
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
            decoration: const BoxDecoration(
              border: Border(bottom: BorderSide(color: T.border)),
            ),
            child: Row(children: [
              for (final c in cols)
                Expanded(
                  flex: c.flex,
                  child: Text(
                    c.label,
                    textAlign: c.right ? TextAlign.right : TextAlign.left,
                    style: const TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                      color: T.faint,
                      letterSpacing: 0.2,
                    ),
                  ),
                ),
            ]),
          ),
          for (var i = 0; i < rows.length; i++)
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: Colors.transparent,
                border: Border(
                  bottom: BorderSide(
                    color: i == rows.length - 1 ? Colors.transparent : T.border.withValues(alpha: 0.7),
                  ),
                ),
              ),
              child: Row(
                children: [
                  for (var c = 0; c < cols.length; c++)
                    Expanded(
                      flex: cols[c].flex,
                      child: Align(
                        alignment: cols[c].right ? Alignment.centerRight : Alignment.centerLeft,
                        child: c < rows[i].length
                            ? rows[i][c]
                            : const SizedBox.shrink(),
                      ),
                    ),
                ],
              ),
            ),
        ]),
      );
      if (constraints.maxWidth >= 860) return table;
      return SingleChildScrollView(scrollDirection: Axis.horizontal, child: table);
    });
  }
}

class Cell extends StatelessWidget {
  const Cell(this.text, {super.key, this.mono = false, this.muted = false, this.faint = false, this.maxWidth});

  final String text;
  final bool mono;
  final bool muted;
  final bool faint;
  final double? maxWidth;

  @override
  Widget build(BuildContext context) {
    final style = mono
        ? T.mono(size: 12, color: muted ? T.muted : T.fg)
        : TextStyle(
            fontSize: 12.5,
            color: faint ? T.faint : (muted ? T.muted : T.fg),
          );
    final child = Text(
      text,
      style: style,
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
    );
    if (maxWidth == null) return child;
    return ConstrainedBox(constraints: BoxConstraints(maxWidth: maxWidth!), child: child);
  }
}
