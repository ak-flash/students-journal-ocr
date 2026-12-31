import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import '../data/student_stats.dart';
import '../models/student.dart';
import '../util/export.dart';
import '../util/format.dart';
import 'student_screen.dart';
import 'summary_screen.dart';
import 'theme.dart';

class StudentsScreen extends StatefulWidget {
  const StudentsScreen({
    super.key,
    required this.repository,
    required this.onChanged,
    required this.refreshToken,
  });

  final Repository repository;
  final VoidCallback onChanged;
  final int refreshToken;

  @override
  State<StudentsScreen> createState() => _StudentsScreenState();
}

class _StudentsScreenState extends State<StudentsScreen> {
  /// При скольких группах и меньше список раскрывается сразу.
  static const _autoExpandLimit = 4;

  final _search = TextEditingController();
  List<StudentStats> _rows = const [];
  List<StudyGroup> _groups = const [];
  final Set<int> _expanded = {};
  bool _expansionInitialized = false;
  StudentSort _sort = StudentSort.name;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(covariant StudentsScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.refreshToken != widget.refreshToken) {
      _load();
    }
  }

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final groups = await widget.repository.listGroups();
    final rows = await loadStudentStats(widget.repository);
    if (!mounted) return;
    setState(() {
      _rows = rows;
      _groups = groups;
      _loading = false;
      if (!_expansionInitialized) {
        _expansionInitialized = true;
        // При большом числе групп все свёрнуты, при небольшом — раскрыты.
        if (groups.length <= _autoExpandLimit) {
          for (final group in groups) {
            final id = group.id;
            if (id != null) _expanded.add(id);
          }
        } else {
          _expanded.clear();
        }
      }
    });
  }

  bool _matchesStudent(StudentStats row, String query) {
    final student = row.student;
    return student.name.toLowerCase().contains(query) ||
        student.journalNumber.toLowerCase().contains(query) ||
        student.displayName.toLowerCase().contains(query) ||
        student.group.toLowerCase().contains(query) ||
        student.faculty.toLowerCase().contains(query);
  }

  bool _matchesGroup(StudyGroup group, String query) {
    return group.number.toLowerCase().contains(query) ||
        group.faculty.toLowerCase().contains(query) ||
        group.year.toLowerCase().contains(query) ||
        '${group.course}'.contains(query) ||
        '${group.course} курс'.contains(query);
  }

  /// Секции для отображения: группы с отфильтрованными студентами.
  List<_GroupSectionData> get _sections {
    final query = _search.text.trim().toLowerCase();
    final byGroup = <int, List<StudentStats>>{};
    final loose = <StudentStats>[];
    final groupIds = _groups.map((g) => g.id).toSet();
    for (final row in _rows) {
      final groupId = row.student.groupId;
      if (groupId != null && groupIds.contains(groupId)) {
        byGroup.putIfAbsent(groupId, () => []).add(row);
      } else {
        loose.add(row);
      }
    }

    final sections = <_GroupSectionData>[];
    for (final group in _groups) {
      final all = byGroup[group.id] ?? const <StudentStats>[];
      final groupMatches = query.isEmpty || _matchesGroup(group, query);
      final filtered = query.isEmpty || groupMatches
          ? all
          : all.where((row) => _matchesStudent(row, query)).toList();
      if (query.isNotEmpty && !groupMatches && filtered.isEmpty) continue;
      final expanded =
          _expanded.contains(group.id) ||
          (query.isNotEmpty && filtered.isNotEmpty);
      sections.add(
        _GroupSectionData(
          group: group,
          students: sortStudentStats(filtered, _sort),
          totalCount: all.length,
          nbCount: all.where((row) => row.hasNb).length,
          expanded: expanded,
        ),
      );
    }

    final visibleLoose = query.isEmpty
        ? loose
        : loose.where((row) => _matchesStudent(row, query)).toList();
    if (visibleLoose.isNotEmpty) {
      sections.add(
        _GroupSectionData(
          group: null,
          students: sortStudentStats(visibleLoose, _sort),
          totalCount: visibleLoose.length,
          nbCount: visibleLoose.where((row) => row.hasNb).length,
          expanded: true,
        ),
      );
    }
    return sections;
  }

  Future<void> _openSummary(StudyGroup group) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            SummaryScreen(repository: widget.repository, groupId: group.id),
      ),
    );
    widget.onChanged();
    await _load();
  }

  Future<void> _exportGroupSummary(StudyGroup group) async {
    final id = group.id;
    if (id == null) return;
    final rows = sortStudentStats(
      await loadStudentStats(widget.repository, groupId: id),
      _sort,
    );
    final name = safeFileName(group.title, fallback: 'group');
    await shareTextFile(
      text: '\uFEFF${buildSummaryCsv(rows)}',
      fileName: 'group_${name}_summary.csv',
      subject: 'Сводка группы ${group.title}',
    );
  }

  Future<void> _exportGroupStudents(StudyGroup group) async {
    final id = group.id;
    if (id == null) return;
    final students = await widget.repository.listStudentsByGroup(id);
    final name = safeFileName(group.title, fallback: 'group');
    await shareTextFile(
      text: '\uFEFF${buildStudentListCsv(students)}',
      fileName: 'group_${name}_students.csv',
      subject: 'Список студентов группы ${group.title}',
    );
  }

  Future<void> _openStudent(int studentId) async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            StudentScreen(repository: widget.repository, studentId: studentId),
      ),
    );
    widget.onChanged();
    await _load();
  }

  Future<void> _addGroup() async {
    final draft = await showDialog<StudyGroup>(
      context: context,
      builder: (_) =>
          _GroupDialog(year: currentAcademicYear(), faculties: _faculties()),
    );
    if (draft == null) return;
    final created = await widget.repository.createGroup(
      faculty: draft.faculty,
      course: draft.course,
      number: draft.number,
      year: draft.year,
    );
    if (created.id != null) _expanded.add(created.id!);
    widget.onChanged();
    await _load();
  }

  Future<void> _editGroup(StudyGroup group) async {
    final draft = await showDialog<StudyGroup>(
      context: context,
      builder: (_) =>
          _GroupDialog(group: group, year: group.year, faculties: _faculties()),
    );
    if (draft == null) return;
    await widget.repository.updateGroup(
      group.copyWith(
        faculty: draft.faculty,
        course: draft.course,
        number: draft.number,
        year: draft.year,
      ),
    );
    widget.onChanged();
    await _load();
  }

  Future<void> _deleteGroup(StudyGroup group) async {
    final id = group.id;
    if (id == null) return;
    final count = await widget.repository.countStudentsInGroup(id);
    if (!mounted) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Удалить группу?'),
        content: Text(
          count == 0
              ? 'Группа «${group.title}» будет удалена.'
              : 'Группа «${group.title}» будет удалена. Студенты ($count) '
                    'останутся, но без группы.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Отменить'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Удалить'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    await widget.repository.deleteGroup(id);
    _expanded.remove(id);
    widget.onChanged();
    await _load();
  }

  Future<void> _addStudent(StudyGroup? group) async {
    final groupId = group?.id;
    final students = groupId == null
        ? await widget.repository.listStudentsWithoutGroup()
        : await widget.repository.listStudentsByGroup(groupId);
    final nextJournalNumber = _nextJournalNumber(students);
    if (!mounted) return;
    final draft = await showDialog<({String name, String journalNumber})>(
      context: context,
      builder: (_) =>
          _StudentDialog(group: group, initialJournalNumber: nextJournalNumber),
    );
    if (draft == null) return;
    final created = await widget.repository.createStudent(
      name: draft.name,
      journalNumber: draft.journalNumber,
      groupId: group?.id,
    );
    widget.onChanged();
    await _load();
    final id = created.id;
    if (id != null && mounted) await _openStudent(id);
  }

  Future<void> _deleteStudent(StudentStats row) async {
    final id = row.student.id;
    if (id == null) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Удалить студента?'),
        content: Text(
          'Записи студента «${row.student.displayName}» и его семестры '
          'будут удалены.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Отменить'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Удалить'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    await widget.repository.deleteStudent(id);
    widget.onChanged();
    await _load();
  }

  /// Список факультетов: типовые + уже созданные пользователем.
  List<String> _faculties() {
    final values = <String>{
      ...defaultFaculties,
      for (final group in _groups)
        if (group.faculty.trim().isNotEmpty) group.faculty.trim(),
    }.toList()..sort();
    return values;
  }

  void _toggleGroup(int? groupId) {
    if (groupId == null) return;
    setState(() {
      if (!_expanded.remove(groupId)) _expanded.add(groupId);
    });
  }

  bool get _allGroupsExpanded {
    final ids = [
      for (final group in _groups)
        if (group.id != null) group.id!,
    ];
    if (ids.isEmpty) return false;
    return ids.every(_expanded.contains);
  }

  void _toggleAllGroups() {
    final ids = [
      for (final group in _groups)
        if (group.id != null) group.id!,
    ];
    setState(() {
      if (_allGroupsExpanded) {
        _expanded.removeAll(ids);
      } else {
        _expanded.addAll(ids);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final sections = _sections;
    final query = _search.text.trim();
    final allExpanded = _allGroupsExpanded;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Студенты'),
        actions: [
          if (_groups.isNotEmpty)
            IconButton(
              onPressed: _toggleAllGroups,
              icon: Icon(allExpanded ? Icons.unfold_less : Icons.unfold_more),
              tooltip: allExpanded
                  ? 'Свернуть все группы'
                  : 'Развернуть все группы',
            ),
          PopupMenuButton<StudentSort>(
            icon: const Icon(Icons.sort),
            tooltip: 'Сортировка студентов',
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
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: _addGroup,
        icon: const Icon(Icons.add),
        label: const Text('Добавить группу'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(
                    screenPadding,
                    cardGap,
                    screenPadding,
                    0,
                  ),
                  child: TextField(
                    controller: _search,
                    onChanged: (_) => setState(() {}),
                    decoration: const InputDecoration(
                      prefixIcon: Icon(Icons.search),
                      hintText: 'Поиск по ФИО или группе',
                    ),
                  ),
                ),
                Expanded(
                  child: _groups.isEmpty && _rows.isEmpty
                      ? _EmptyState(onAdd: _addGroup)
                      : sections.isEmpty
                      ? const Center(child: Text('Ничего не найдено'))
                      : ListView(
                          padding: const EdgeInsets.fromLTRB(
                            screenPadding,
                            cardGap,
                            screenPadding,
                            96,
                          ),
                          children: [
                            for (final section in sections) ...[
                              _GroupCard(
                                group: section.group,
                                students: section.students,
                                totalCount: section.totalCount,
                                nbCount: section.nbCount,
                                expanded: section.expanded,
                                onToggle: () => _toggleGroup(section.group?.id),
                                onAddStudent: () => _addStudent(section.group),
                                onOpenSummary: section.group == null
                                    ? null
                                    : () => _openSummary(section.group!),
                                onExportSummary: section.group == null
                                    ? null
                                    : () => _exportGroupSummary(section.group!),
                                onExportStudents: section.group == null
                                    ? null
                                    : () =>
                                          _exportGroupStudents(section.group!),
                                onEditGroup: section.group == null
                                    ? null
                                    : () => _editGroup(section.group!),
                                onDeleteGroup: section.group == null
                                    ? null
                                    : () => _deleteGroup(section.group!),
                                onOpenStudent: (row) =>
                                    _openStudent(row.student.id!),
                                onDeleteStudent: _deleteStudent,
                              ),
                              const SizedBox(height: cardGap),
                            ],
                            if (query.isNotEmpty && sections.isEmpty)
                              const Padding(
                                padding: EdgeInsets.all(24),
                                child: Center(child: Text('Ничего не найдено')),
                              ),
                          ],
                        ),
                ),
              ],
            ),
    );
  }
}

class _GroupSectionData {
  const _GroupSectionData({
    required this.group,
    required this.students,
    required this.totalCount,
    required this.nbCount,
    required this.expanded,
  });

  final StudyGroup? group;
  final List<StudentStats> students;
  final int totalCount;
  final int nbCount;
  final bool expanded;
}

class _GroupCard extends StatelessWidget {
  const _GroupCard({
    required this.group,
    required this.students,
    required this.totalCount,
    required this.nbCount,
    required this.expanded,
    required this.onToggle,
    required this.onAddStudent,
    required this.onOpenSummary,
    required this.onExportSummary,
    required this.onExportStudents,
    required this.onEditGroup,
    required this.onDeleteGroup,
    required this.onOpenStudent,
    required this.onDeleteStudent,
  });

  final StudyGroup? group;
  final List<StudentStats> students;
  final int totalCount;
  final int nbCount;
  final bool expanded;
  final VoidCallback onToggle;
  final VoidCallback onAddStudent;
  final VoidCallback? onOpenSummary;
  final VoidCallback? onExportSummary;
  final VoidCallback? onExportStudents;
  final VoidCallback? onEditGroup;
  final VoidCallback? onDeleteGroup;
  final ValueChanged<StudentStats> onOpenStudent;
  final ValueChanged<StudentStats> onDeleteStudent;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final title = group?.title ?? 'Без группы';
    final subtitle = group?.subtitle ?? 'Студенты не распределены по группам';
    final hasNb = nbCount > 0;

    return Card(
      shape: hasNb
          ? RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
              side: BorderSide(color: theme.colorScheme.error, width: 1.5),
            )
          : null,
      child: Column(
        children: [
          InkWell(
            borderRadius: BorderRadius.circular(16),
            onTap: onToggle,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 4, 12),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Expanded(
                              child: Text(
                                title,
                                style: theme.textTheme.titleMedium,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Tooltip(
                              message: 'Студентов: $totalCount',
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 4,
                                ),
                                decoration: BoxDecoration(
                                  color: theme.colorScheme.secondaryContainer,
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  '$totalCount',
                                  style: theme.textTheme.labelMedium?.copyWith(
                                    color:
                                        theme.colorScheme.onSecondaryContainer,
                                    fontWeight: FontWeight.w700,
                                    fontFeatures: const [
                                      FontFeature.tabularFigures(),
                                    ],
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 2),
                        Text(
                          subtitle,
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
                                'Нб: $nbCount',
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: theme.colorScheme.error,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ],
                          ),
                        ],
                      ],
                    ),
                  ),
                  IconButton(
                    onPressed: onToggle,
                    icon: Icon(
                      expanded ? Icons.expand_less : Icons.expand_more,
                    ),
                    tooltip: expanded ? 'Свернуть группу' : 'Развернуть группу',
                  ),
                  if (group != null)
                    PopupMenuButton<String>(
                      onSelected: (value) {
                        if (value == 'summary') onOpenSummary?.call();
                        if (value == 'export_summary') {
                          onExportSummary?.call();
                        }
                        if (value == 'export_students') {
                          onExportStudents?.call();
                        }
                        if (value == 'edit') onEditGroup?.call();
                        if (value == 'delete') onDeleteGroup?.call();
                      },
                      itemBuilder: (context) => const [
                        PopupMenuItem(
                          value: 'summary',
                          child: Text('Сводка группы'),
                        ),
                        PopupMenuItem(
                          value: 'export_summary',
                          child: Text('Экспорт сводки CSV'),
                        ),
                        PopupMenuItem(
                          value: 'export_students',
                          child: Text('Экспорт списка студентов'),
                        ),
                        PopupMenuDivider(),
                        PopupMenuItem(value: 'edit', child: Text('Изменить')),
                        PopupMenuItem(value: 'delete', child: Text('Удалить')),
                      ],
                    )
                  else
                    const SizedBox(width: 8),
                ],
              ),
            ),
          ),
          if (expanded)
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 0, 8, 8),
              child: Column(
                children: [
                  const Divider(height: 1),
                  if (students.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 12),
                      child: Text(
                        'В группе пока нет студентов.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                  for (final row in students)
                    _StudentCard(
                      row: row,
                      onTap: () => onOpenStudent(row),
                      onDelete: () => onDeleteStudent(row),
                    ),
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: TextButton.icon(
                      onPressed: onAddStudent,
                      icon: const Icon(Icons.person_add_alt_1),
                      label: const Text('Добавить студента'),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

class _StudentCard extends StatelessWidget {
  const _StudentCard({
    required this.row,
    required this.onTap,
    required this.onDelete,
  });

  final StudentStats row;
  final VoidCallback onTap;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final finalH = row.rating?.final100H;
    final hasNb = row.hasNb;

    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: onTap,
      child: Container(
        margin: const EdgeInsets.only(top: 4),
        padding: const EdgeInsets.fromLTRB(12, 10, 4, 10),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(12),
          color: theme.colorScheme.surface,
          border: hasNb
              ? Border.all(color: theme.colorScheme.error, width: 1.5)
              : null,
        ),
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
                  if (row.student.name.trim().isNotEmpty &&
                      row.student.journalNumber.trim().isNotEmpty) ...[
                    const SizedBox(height: 2),
                    Text(
                      '№ в журнале: ${row.student.journalNumber.trim()}',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                  if (row.updatedAt != null) ...[
                    const SizedBox(height: 2),
                    Text(
                      formatDateTime(row.updatedAt!),
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                  if (hasNb) ...[
                    const SizedBox(height: 6),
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
                    fontWeight: FontWeight.w600,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                Text(
                  row.overallH == null
                      ? (hasNb ? 'предварительный' : 'итог')
                      : 'общий ${formatHundredths(row.overallH!)}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: hasNb
                        ? theme.colorScheme.error
                        : theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
            PopupMenuButton<String>(
              onSelected: (value) {
                if (value == 'delete') onDelete();
              },
              itemBuilder: (context) => const [
                PopupMenuItem(value: 'delete', child: Text('Удалить')),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// Типовые факультеты для выпадающего списка; свой можно ввести вручную.
const List<String> defaultFaculties = [
  'Лечебное дело',
  'Педиатрия',
  'Стоматология',
  'Фармация',
  'Медико-профилактическое дело',
  'Сестринское дело',
];

class _EmptyState extends StatelessWidget {
  const _EmptyState({required this.onAdd});

  final VoidCallback onAdd;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.people_outline,
              size: 48,
              color: theme.colorScheme.onSurfaceVariant,
            ),
            const SizedBox(height: 12),
            Text('Пока нет групп', style: theme.textTheme.titleMedium),
            const SizedBox(height: 4),
            Text(
              'Создайте группу, а затем добавляйте в неё студентов.',
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            const SizedBox(height: 16),
            FilledButton.icon(
              onPressed: onAdd,
              icon: const Icon(Icons.add),
              label: const Text('Добавить группу'),
            ),
          ],
        ),
      ),
    );
  }
}

/// Следующий номер студента в группе: максимальный номер + 1, в пределах 1..20.
int _nextJournalNumber(List<Student> students) {
  var max = 0;
  for (final student in students) {
    final number = int.tryParse(student.journalNumber.trim());
    if (number != null && number > max) max = number;
  }
  return (max + 1).clamp(1, 20);
}

class _StudentDialog extends StatefulWidget {
  const _StudentDialog({required this.group, this.initialJournalNumber = 1});

  final StudyGroup? group;
  final int initialJournalNumber;

  @override
  State<_StudentDialog> createState() => _StudentDialogState();
}

class _StudentDialogState extends State<_StudentDialog> {
  static const _maxJournalNumber = 20;

  final _name = TextEditingController();
  bool _useName = true;
  late int _journalNumber = widget.initialJournalNumber;

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final group = widget.group;
    return AlertDialog(
      title: const Text('Новый студент'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (group != null) ...[
              Text(
                'Группа ${group.title}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: 8),
            ],
            SegmentedButton<bool>(
              showSelectedIcon: false,
              segments: const [
                ButtonSegment(value: false, label: Text('Номер')),
                ButtonSegment(value: true, label: Text('ФИО')),
              ],
              selected: {_useName},
              onSelectionChanged: (value) =>
                  setState(() => _useName = value.first),
            ),
            const SizedBox(height: 12),
            if (_useName)
              TextField(
                controller: _name,
                autofocus: true,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(labelText: 'ФИО'),
              )
            else
              DropdownButtonFormField<int>(
                initialValue: _journalNumber,
                decoration: const InputDecoration(
                  labelText: 'Номер студента',
                ),
                items: [
                  for (var number = 1; number <= _maxJournalNumber; number++)
                    DropdownMenuItem(value: number, child: Text('$number')),
                ],
                onChanged: (value) {
                  if (value != null) setState(() => _journalNumber = value);
                },
              ),
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Отменить'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, (
            name: _useName ? _name.text.trim() : '',
            journalNumber: _useName ? '' : '$_journalNumber',
          )),
          child: const Text('Сохранить'),
        ),
      ],
    );
  }
}

class _GroupDialog extends StatefulWidget {
  const _GroupDialog({this.group, required this.year, required this.faculties});

  final StudyGroup? group;
  final String year;
  final List<String> faculties;

  @override
  State<_GroupDialog> createState() => _GroupDialogState();
}

class _GroupDialogState extends State<_GroupDialog> {
  static const _custom = 'Свой вариант…';

  late final TextEditingController _number = TextEditingController(
    text: widget.group?.number ?? '',
  );
  late final TextEditingController _customFaculty = TextEditingController();
  late int _startYear;

  late int _course = widget.group?.course ?? 1;
  String? _faculty;
  String? _error;

  static int _parseStartYear(String value) {
    final match = RegExp(r'^(\d{4})').firstMatch(value.trim());
    return int.tryParse(match?.group(1) ?? '') ?? DateTime.now().year;
  }

  /// Годы начала учебного года: текущий, один следующий и четыре прошлых.
  /// Если у редактируемой группы сохранён другой год, он тоже остаётся.
  List<int> get _yearOptions {
    final base = _parseStartYear(widget.year);
    final years = <int>{
      for (var offset = -4; offset <= 1; offset++) base + offset,
      _startYear,
    };
    return years.toList()..sort();
  }

  List<String> get _facultyOptions {
    final base = <String>{...widget.faculties};
    final current = widget.group?.faculty.trim() ?? '';
    if (current.isNotEmpty) base.add(current);
    return [...base, _custom];
  }

  @override
  void initState() {
    super.initState();
    final groupYear = widget.group?.year.trim() ?? '';
    _startYear = _parseStartYear(groupYear.isEmpty ? widget.year : groupYear);
    final current = widget.group?.faculty.trim() ?? '';
    if (current.isEmpty) {
      _faculty = widget.faculties.isEmpty ? _custom : widget.faculties.first;
    } else if (widget.faculties.contains(current)) {
      _faculty = current;
    } else {
      _faculty = _custom;
      _customFaculty.text = current;
    }
  }

  @override
  void dispose() {
    _number.dispose();
    _customFaculty.dispose();
    super.dispose();
  }

  void _submit() {
    final number = _number.text.trim();
    if (number.isEmpty) {
      setState(() => _error = 'Введите номер группы');
      return;
    }
    final faculty = _faculty == _custom
        ? _customFaculty.text.trim()
        : (_faculty ?? '');
    Navigator.pop(
      context,
      StudyGroup(
        faculty: faculty,
        course: _course,
        number: number,
        year: '$_startYear/${_startYear + 1}',
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: Text(widget.group == null ? 'Новая группа' : 'Изменить группу'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: _number,
              autofocus: widget.group == null,
              decoration: const InputDecoration(labelText: 'Номер группы'),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<int>(
              initialValue: _course,
              decoration: const InputDecoration(labelText: 'Курс'),
              items: [
                for (var c = 1; c <= 6; c++)
                  DropdownMenuItem(value: c, child: Text('$c курс')),
              ],
              onChanged: (value) {
                if (value != null) setState(() => _course = value);
              },
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String>(
              initialValue: _faculty,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Факультет'),
              items: [
                for (final item in _facultyOptions)
                  DropdownMenuItem(value: item, child: Text(item)),
              ],
              onChanged: (value) => setState(() => _faculty = value),
            ),
            if (_faculty == _custom) ...[
              const SizedBox(height: 12),
              TextField(
                controller: _customFaculty,
                decoration: const InputDecoration(labelText: 'Свой факультет'),
              ),
            ],
            const SizedBox(height: 12),
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: DropdownButtonFormField<int>(
                    initialValue: _startYear,
                    decoration: const InputDecoration(labelText: 'Учебный год'),
                    items: [
                      for (final year in _yearOptions)
                        DropdownMenuItem(value: year, child: Text('$year')),
                    ],
                    onChanged: (value) {
                      if (value != null) setState(() => _startYear = value);
                    },
                  ),
                ),
                const SizedBox(width: 8),
                Padding(
                  padding: const EdgeInsets.only(bottom: 16),
                  child: Text(
                    '/ ${_startYear + 1}',
                    style: theme.textTheme.titleMedium,
                  ),
                ),
              ],
            ),
            if (_error != null) ...[
              const SizedBox(height: 8),
              Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Отменить'),
        ),
        FilledButton(onPressed: _submit, child: const Text('Сохранить')),
      ],
    );
  }
}
