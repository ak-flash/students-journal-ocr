import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import '../data/student_stats.dart';
import '../models/student.dart';
import '../util/export.dart';
import '../util/format.dart';
import 'student_screen.dart';
import 'theme.dart';

class SummaryScreen extends StatefulWidget {
  const SummaryScreen({super.key, required this.repository, this.groupId});

  final Repository repository;

  /// Если задан — сводка и CSV только по одной группе.
  final int? groupId;

  @override
  State<SummaryScreen> createState() => _SummaryScreenState();
}

class _SummarySection {
  const _SummarySection({required this.group, required this.rows});

  final StudyGroup? group;
  final List<StudentStats> rows;
}

class _SummaryScreenState extends State<SummaryScreen> {
  List<StudentStats> _rows = const [];
  List<StudyGroup> _groups = const [];
  StudyGroup? _group;
  bool _loading = true;
  StudentSort _sort = StudentSort.name;
  bool _exporting = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final groups = await widget.repository.listGroups();
    final groupId = widget.groupId;
    final group = groupId == null
        ? null
        : await widget.repository.getGroup(groupId);
    final rows = await loadStudentStats(widget.repository, groupId: groupId);
    if (!mounted) return;
    setState(() {
      _groups = groups;
      _group = group;
      _rows = rows;
      _loading = false;
    });
  }

  List<_SummarySection> get _sections {
    if (widget.groupId != null) {
      return [
        _SummarySection(group: _group, rows: sortStudentStats(_rows, _sort)),
      ];
    }
    final byGroup = <int, List<StudentStats>>{};
    final loose = <StudentStats>[];
    final groupIds = _groups.map((group) => group.id).toSet();
    for (final row in _rows) {
      final groupId = row.student.groupId;
      if (groupId != null && groupIds.contains(groupId)) {
        byGroup.putIfAbsent(groupId, () => []).add(row);
      } else {
        loose.add(row);
      }
    }
    final sections = <_SummarySection>[];
    for (final group in _groups) {
      final rows = byGroup[group.id] ?? const <StudentStats>[];
      if (rows.isEmpty) continue;
      sections.add(
        _SummarySection(group: group, rows: sortStudentStats(rows, _sort)),
      );
    }
    if (loose.isNotEmpty) {
      sections.add(
        _SummarySection(group: null, rows: sortStudentStats(loose, _sort)),
      );
    }
    return sections;
  }

  Future<void> _exportCsv() async {
    final rows = [for (final section in _sections) ...section.rows];
    final fileName = widget.groupId == null
        ? 'student_rating.csv'
        : 'group_${safeFileName(_group?.title ?? '${widget.groupId}')}'
              '_summary.csv';
    final subject = _group == null
        ? 'Рейтинг студентов'
        : 'Сводка группы ${_group!.title}';
    await _shareText('\uFEFF${buildSummaryCsv(rows)}', fileName, subject);
  }

  Future<void> _exportJson() async {
    final data = await widget.repository.exportData();
    await _shareText(
      const JsonEncoder.withIndent('  ').convert(data),
      'student_rating_backup.json',
      'Рейтинг студентов',
    );
  }

  Future<void> _shareText(String text, String fileName, String subject) async {
    setState(() => _exporting = true);
    try {
      await shareTextFile(text: text, fileName: fileName, subject: subject);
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

  Widget _buildSectionHeader(BuildContext context, _SummarySection section) {
    final theme = Theme.of(context);
    final group = section.group;
    final nbCount = section.rows.where((row) => row.hasNb).length;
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
                  group?.title ?? 'Без группы',
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if (group != null)
                  Text(
                    group.subtitle,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                const SizedBox(height: 2),
                Text(
                  'Студентов: ${section.rows.length}',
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
                            'Есть Нб · в зачётку нельзя',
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
                    row.overallH == null
                        ? 'итог'
                        : 'общий ${formatHundredths(row.overallH!)}',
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
    final sections = _sections;
    final showHeaders = _groups.isNotEmpty || _group != null;
    final title = _group == null ? 'Сводка' : 'Сводка · ${_group!.title}';
    final groupOnly = widget.groupId != null;

    return Scaffold(
      appBar: AppBar(
        title: Text(title),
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
            enabled: !_exporting,
            icon: _exporting
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.ios_share),
            tooltip: 'Экспорт',
            onSelected: (value) {
              if (value == 'csv') _exportCsv();
              if (value == 'json') _exportJson();
            },
            itemBuilder: (context) => [
              PopupMenuItem(
                value: 'csv',
                child: Text(groupOnly ? 'Экспорт CSV группы' : 'Экспорт CSV'),
              ),
              if (!groupOnly)
                const PopupMenuItem(value: 'json', child: Text('Экспорт JSON')),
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
                for (final section in sections) ...[
                  if (showHeaders) ...[
                    _buildSectionHeader(context, section),
                    const SizedBox(height: cardGap),
                  ],
                  for (final row in section.rows) ...[
                    _buildRowCard(context, row),
                    const SizedBox(height: cardGap),
                  ],
                  if (showHeaders) const SizedBox(height: 8),
                ],
              ],
            ),
    );
  }
}
