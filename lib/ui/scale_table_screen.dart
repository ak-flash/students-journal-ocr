import 'package:material_ui/material_ui.dart';

import '../calc/scale.dart';
import '../util/format.dart';
import 'theme.dart';

class ScaleTableScreen extends StatefulWidget {
  const ScaleTableScreen({super.key});

  @override
  State<ScaleTableScreen> createState() => _ScaleTableScreenState();
}

class _ScaleTableScreenState extends State<ScaleTableScreen> {
  // Граница сворачивания в сотых, независимо от порога зачёта.
  static const _cutoff = 300;
  static final _entries = scaleTable.entries.toList()
    ..sort((a, b) => b.key.compareTo(a.key));
  static final _mainCount = _entries.takeWhile((e) => e.key >= _cutoff).length;

  final _controller = ScrollController();
  bool _expanded = false;

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  void _toggle(BuildContext buttonContext) {
    setState(() => _expanded = !_expanded);
    if (!_expanded) return;

    // После добавления строк покажем обе соседние пары: 3,00 и 2,98.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!buttonContext.mounted || !_expanded) return;
      Scrollable.ensureVisible(
        buttonContext,
        alignment: 0.5,
        duration: MediaQuery.disableAnimationsOf(buttonContext)
            ? Duration.zero
            : const Duration(milliseconds: 180),
        curve: Curves.easeOutCubic,
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    final rows = CustomScrollView(
      controller: _controller,
      semanticChildCount: _expanded ? _entries.length : _mainCount,
      slivers: [
        _rows(0, _mainCount),
        PinnedHeaderSliver(child: Builder(builder: _buildToggle)),
        if (_expanded) _rows(_mainCount, _entries.length),
      ],
    );

    return Scaffold(
      appBar: AppBar(title: const Text('Перевод 5 → 100')),
      body: SafeArea(
        minimum: const EdgeInsets.symmetric(
          horizontal: screenPadding,
          vertical: cardGap,
        ),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 560),
            child: Card(
              clipBehavior: Clip.antiAlias,
              child: Column(
                children: [
                  const _ScaleRow.header(),
                  Expanded(
                    child: Scrollbar(
                      controller: _controller,
                      thumbVisibility: true,
                      child: rows,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _rows(int start, int end) => SliverList.builder(
    itemCount: end - start,
    semanticIndexOffset: start,
    itemBuilder: (context, index) => _ScaleRow(_entries[start + index]),
  );

  Widget _buildToggle(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return TextButton.icon(
      onPressed: () => _toggle(context),
      style: TextButton.styleFrom(
        minimumSize: const Size.fromHeight(48),
        shape: const RoundedRectangleBorder(),
        backgroundColor: colors.secondaryContainer,
        foregroundColor: colors.onSecondaryContainer,
      ),
      label: Semantics(
        expanded: _expanded,
        child: Text('Ниже ${formatHundredths(_cutoff)}'),
      ),
      icon: Icon(_expanded ? Icons.expand_less : Icons.expand_more),
      iconAlignment: IconAlignment.end,
    );
  }
}

class _ScaleRow extends StatelessWidget {
  const _ScaleRow(this.entry);
  const _ScaleRow.header() : entry = null;

  final MapEntry<int, int>? entry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final row = entry;
    final header = row == null;
    final left = header ? 'Среднее из 5' : formatHundredths(row.key);
    final right = header ? 'Баллы из 100' : '${row.value}';
    final style = header
        ? theme.textTheme.labelLarge!.copyWith(color: colors.onPrimaryContainer)
        : theme.textTheme.bodyLarge!.copyWith(
            fontSize: 20,
            height: 1.2,
            fontFeatures: const [FontFeature.tabularFigures()],
          );
    final resultStyle = header
        ? style
        : style.copyWith(color: colors.primary, fontWeight: FontWeight.w700);
    final divider = BorderSide(
      color: colors.outlineVariant.withValues(alpha: 0.55),
    );

    return Semantics(
      header: header,
      excludeSemantics: true,
      label: header ? '$left, $right' : '$left из 5, $right из 100',
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: header ? colors.primaryContainer : null,
          border: header ? null : Border(bottom: divider),
        ),
        child: Padding(
          padding: EdgeInsets.symmetric(vertical: header ? 12 : 8),
          child: Row(
            children: [
              Expanded(
                child: Text(left, textAlign: TextAlign.center, style: style),
              ),
              SizedBox(
                width: 20,
                child: header
                    ? Icon(
                        Icons.arrow_forward_rounded,
                        color: colors.onPrimaryContainer,
                        size: 18,
                      )
                    : null,
              ),
              Expanded(
                child: Text(
                  right,
                  textAlign: TextAlign.center,
                  style: resultStyle,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
