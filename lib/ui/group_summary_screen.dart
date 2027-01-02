import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import '../data/student_stats.dart';
import '../models/student.dart';
import '../util/export.dart';
import '../util/format.dart';
import 'student_screen.dart';
import 'theme.dart';

class GroupSummaryScreen extends StatefulWidget {
  const GroupSummaryScreen({
    super.key,
    required this.repository,
    required this.group,
  });

  final Repository repository;
  final StudyGroup group;

  @override
  State<GroupSummaryScreen> createState() => _GroupSummaryScreenState();
}

class _GroupSummaryScreenState extends State<GroupSummaryScreen> {
  List<StudentStats> _rows = const [];
  bool _loading = true;
  StudentSort _sort = StudentSort.name;
  bool _exporting = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final rows = await loadStudentStats(
      widget.repository,
      groupId: widget.group.id!,
    );
    if (!mounted) return;
    setState(() {
      _rows = rows;
      _loading = false;
    });
  }

  Future<void> _exportCsv() async {
    setState(() => _exporting = true);
    try {
      await shareGroupSummaryCsv(widget.group, sortStudentStats(_rows, _sort));
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  Future<void> _openStudent(int studentId) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            StudentScreen(repository: widget.repository, studentId: studentId),
      ),
    );
    await _load();
  }

  Widget _buildGroupHeader(BuildContext context) {
    final theme = Theme.of(context);
    final group = widget.group;
    final nbCount = _rows.where((row) => row.hasNb).length;
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 8, 4, 0),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  group.title,
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                Text(
                  group.subtitle,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  'Студентов: ${_rows.length}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.primary,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
          if (nbCount > 0)
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(
                  Icons.warning_amber_rounded,
                  size: 16,
                  color: theme.colorScheme.error,
                ),
                const SizedBox(width: 4),
                Text(
                  'Нб: $nbCount',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.error,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
        ],
      ),
    );
  }

  Widget _buildRowCard(BuildContext context, StudentStats row) {
    final theme = Theme.of(context);
    final finalH = row.rating?.final100H;
    final hasNb = row.hasNb;
    final journal = row.student.journalNumber.trim();
    final showJournal =
        journal.isNotEmpty && row.student.name.trim().isNotEmpty;
    return Card(
      shape: hasNb
          ? RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
              side: BorderSide(color: theme.colorScheme.error, width: 1.5),
            )
          : null,
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: () => _openStudent(row.student.id!),
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      row.student.displayName,
                      style: theme.textTheme.titleMedium,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      [
                        if (showJournal) '№ $journal',
                        if (row.student.group.trim().isNotEmpty)
                          row.student.group.trim(),
                        if (row.rating?.base5H != null)
                          'среднее ${formatHundredths(row.rating!.base5H!)}',
                        if (row.rating?.rating100H != null)
                          'рейтинг ${formatHundredths(row.rating!.rating100H!)}',
                        if (row.updatedAt != null)
                          'заполнено ${formatDateTime(row.updatedAt!)}',
                      ].join(' · '),
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                      maxLines: 2,
                    ),
                    if (hasNb) ...[
                      const SizedBox(height: 4),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            Icons.warning_amber_rounded,
                            size: 16,
                            color: theme.colorScheme.error,
                          ),
                          const SizedBox(width: 4),
                          Text(
                            'Есть Нб',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.error,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(width: 12),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    finalH == null ? '—' : formatHundredths(finalH),
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                  Text(
                    row.averageH == null
                        ? 'итог'
                        : 'средний ${formatHundredths(row.averageH!)}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text('Сводка · ${widget.group.title}'),
        actions: [
          PopupMenuButton<StudentSort>(
            icon: const Icon(Icons.sort),
            tooltip: 'Сортировка',
            onSelected: (value) => setState(() => _sort = value),
            itemBuilder: (context) => [
              CheckedPopupMenuItem(
                value: StudentSort.name,
                checked: _sort == StudentSort.name,
                child: const Text('По ФИО'),
              ),
              CheckedPopupMenuItem(
                value: StudentSort.finalScore,
                checked: _sort == StudentSort.finalScore,
                child: const Text('По итогу'),
              ),
            ],
          ),
          PopupMenuButton<String>(
            enabled: !_loading && !_exporting,
            icon: _exporting
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.ios_share),
            tooltip: 'Экспорт',
            onSelected: (_) => _exportCsv(),
            itemBuilder: (context) => const [
              PopupMenuItem(value: 'csv', child: Text('Экспорт CSV группы')),
            ],
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _rows.isEmpty
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(32),
                child: Text(
                  'Нет данных для сводки.\nДобавьте студентов и оценки.',
                  textAlign: TextAlign.center,
                  style: Theme.of(context).textTheme.bodyLarge?.copyWith(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
              ),
            )
          : ListView(
              padding: const EdgeInsets.fromLTRB(
                screenPadding,
                cardGap,
                screenPadding,
                32,
              ),
              children: [
                _buildGroupHeader(context),
                const SizedBox(height: cardGap),
                for (final row in sortStudentStats(_rows, _sort)) ...[
                  _buildRowCard(context, row),
                  const SizedBox(height: cardGap),
                ],
              ],
            ),
    );
  }
}
