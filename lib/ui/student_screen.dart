import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../calc/rating.dart';
import '../data/repository.dart';
import '../models/faculty.dart';
import '../models/student.dart';
import '../util/format.dart';
import 'theme.dart';

class StudentScreen extends StatefulWidget {
  const StudentScreen({
    super.key,
    required this.repository,
    required this.studentId,
  });

  final Repository repository;
  final int studentId;

  @override
  State<StudentScreen> createState() => _StudentScreenState();
}

class _StudentScreenState extends State<StudentScreen> {
  Student? _student;
  StudyGroup? _group;
  List<Faculty> _faculties = const [];
  Semester? _current;
  List<Semester> _previous = const [];
  bool _loading = true;

  int _threshold = 61;

  final _base = TextEditingController();
  final _credit = TextEditingController();
  final _bonus = TextEditingController();
  final _penalty = TextEditingController();

  Timer? _saveTimer;
  Timer? _creditTimer;
  String? _pendingCredit;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _saveTimer?.cancel();
    _creditTimer?.cancel();
    var current = _current;
    final pendingCredit = _pendingCredit;
    if (current != null && pendingCredit != null) {
      current = _applyCreditValue(current, pendingCredit);
    }
    if (current != null) {
      unawaited(widget.repository.saveCurrentSemester(current));
    }
    _base.dispose();
    _credit.dispose();
    _bonus.dispose();
    _penalty.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final student = await widget.repository.getStudent(widget.studentId);
    final groupId = student?.groupId;
    final group = groupId == null
        ? null
        : await widget.repository.getGroup(groupId);
    final semesters = await widget.repository.semesters(widget.studentId);
    Semester? current;
    final previous = <Semester>[];
    for (final semester in semesters) {
      if (semester.isCurrent) {
        current ??= semester;
      } else {
        previous.add(semester);
      }
    }
    current ??= await widget.repository.saveCurrentSemester(
      Semester(studentId: widget.studentId),
    );

    final threshold = await widget.repository.getSettingInt('threshold', 61);
    final faculties = await widget.repository.listFaculties();

    if (!mounted) return;
    setState(() {
      _student = student;
      _current = current;
      _previous = previous;
      _threshold = threshold;
      _loading = false;
      _group = group;
      _faculties = faculties;
      _syncBaseController(force: true);
      _credit.text = current!.credit?.toString() ?? '';
      _bonus.text = current.bonusH == 0 ? '' : _formatPoints(current.bonusH);
      _penalty.text = current.penaltyH == 0
          ? ''
          : _formatPoints(current.penaltyH);
    });
  }

  RatingBreakdown? get _rating {
    final current = _current;
    if (current == null) return null;
    return calculateRating(
      reg2: current.reg2,
      reg3: current.reg3,
      reg4: current.reg4,
      reg5: current.reg5,
      fin2: current.fin2,
      fin3: current.fin3,
      fin4: current.fin4,
      fin5: current.fin5,
      baseOverrideH: current.baseOverrideH,
      previousFinalHs: [
        for (final semester in _previous)
          if (semester.previousFinalH != null) semester.previousFinalH!,
      ],
      credit: current.credit,
      bonusH: current.bonusH,
      penaltyH: current.penaltyH,
      threshold: _threshold,
    );
  }

  void _syncBaseController({bool force = false}) {
    final current = _current;
    if (current == null) return;
    if (!force && current.baseOverrideH != null) return;
    final baseH = current.baseOverrideH ?? _calculatedBaseH(current);
    _base.text = baseH == null ? '' : formatHundredths(baseH);
  }

  int? _calculatedBaseH(Semester current) {
    return calculateRating(
      reg2: current.reg2,
      reg3: current.reg3,
      reg4: current.reg4,
      reg5: current.reg5,
      fin2: current.fin2,
      fin3: current.fin3,
      fin4: current.fin4,
      fin5: current.fin5,
      credit: current.credit,
      threshold: _threshold,
    ).base5H;
  }

  void _updateCurrent(Semester updated, {bool syncBase = false}) {
    setState(() {
      _current = updated;
      if (syncBase) _syncBaseController(force: true);
    });
    _scheduleSave();
  }

  void _scheduleSave() {
    _saveTimer?.cancel();
    _saveTimer = Timer(const Duration(milliseconds: 300), _persist);
  }

  Future<void> _persist() async {
    final current = _current;
    if (current == null) return;
    final saved = await widget.repository.saveCurrentSemester(current);
    if (mounted && _current == current) {
      setState(() => _current = saved);
    }
  }

  void _changeCount({
    required bool isFinal,
    required int grade,
    required int delta,
  }) {
    final current = _current;
    if (current == null) return;
    final updated = _applyGradeDelta(
      current,
      isFinal: isFinal,
      grade: grade,
      delta: delta,
    );
    _updateCurrent(updated, syncBase: current.baseOverrideH == null);
  }

  void _setCount({
    required bool isFinal,
    required int grade,
    required int count,
  }) {
    final current = _current;
    if (current == null) return;
    final updated = _applyGradeSet(
      current,
      isFinal: isFinal,
      grade: grade,
      count: count,
    );
    _updateCurrent(updated, syncBase: current.baseOverrideH == null);
  }

  Future<void> _clearGrades() async {
    final current = _current;
    if (current == null || !_hasGrades(current)) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Очистить оценки?'),
        content: const Text(
          'Все оценки за обычные и итоговые занятия будут удалены.',
        ),
        actions: [
          DialogActions(
            children: [
              TextButton(
                onPressed: () => Navigator.pop(context, false),
                child: const Text('Отменить'),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(context, true),
                child: const Text('Очистить'),
              ),
            ],
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final latest = _current;
    if (latest == null) return;
    _updateCurrent(
      latest.copyWith(
        reg2: 0,
        reg3: 0,
        reg4: 0,
        reg5: 0,
        fin2: 0,
        fin3: 0,
        fin4: 0,
        fin5: 0,
      ),
      syncBase: true,
    );
  }

  Future<void> _openTapMode(Semester current) async {
    final result = await showModalBottomSheet<Semester>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _TapCountSheet(
        initial: current,
        threshold: _threshold,
        previousFinalHs: [
          for (final semester in _previous)
            if (semester.previousFinalH != null) semester.previousFinalH!,
        ],
      ),
    );
    if (result == null || !mounted) return;
    _updateCurrent(result, syncBase: current.baseOverrideH == null);
  }

  void _onBaseChanged(String raw) {
    final current = _current;
    if (current == null) return;
    final parsed = parseHundredths(raw);
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(clearBaseOverride: true), syncBase: true);
      return;
    }
    if (parsed == null) return;
    _updateCurrent(current.copyWith(baseOverrideH: parsed));
  }

  void _resetBase() {
    final current = _current;
    if (current == null) return;
    _updateCurrent(current.copyWith(clearBaseOverride: true), syncBase: true);
  }

  void _onCreditChanged(String raw) {
    _pendingCredit = raw;
    _creditTimer?.cancel();
    _creditTimer = Timer(const Duration(milliseconds: 450), () {
      final pending = _pendingCredit;
      if (pending == null) return;
      _pendingCredit = null;
      final current = _current;
      if (current == null) return;
      _updateCurrent(_applyCreditValue(current, pending));
    });
  }

  void _setCredit(int value) {
    final current = _current;
    if (current == null) return;
    // Кнопка задаёт готовый балл, даже если ручной ввод ещё в обработке.
    _creditTimer?.cancel();
    _pendingCredit = null;
    final text = '$value';
    _credit.value = TextEditingValue(
      text: text,
      selection: TextSelection.collapsed(offset: text.length),
    );
    _updateCurrent(current.copyWith(credit: value));
  }

  Semester _applyCreditValue(Semester current, String raw) {
    if (raw.trim().isEmpty) return current.copyWith(clearCredit: true);
    final value = int.tryParse(raw.trim());
    if (value == null || value < 0 || value > 100) return current;
    return current.copyWith(credit: value);
  }

  void _onBonusChanged(String raw) {
    final current = _current;
    if (current == null) return;
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(bonusH: 0));
      return;
    }
    final value = int.tryParse(raw.trim());
    if (value == null || value < 0) return;
    _updateCurrent(current.copyWith(bonusH: value * 100));
  }

  void _onPenaltyChanged(String raw) {
    final current = _current;
    if (current == null) return;
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(penaltyH: 0));
      return;
    }
    final value = int.tryParse(raw.trim());
    if (value == null || value < 0) return;
    _updateCurrent(current.copyWith(penaltyH: value * 100));
  }

  Future<void> _editStudent() async {
    final student = _student;
    if (student == null) return;
    final groups = await widget.repository.listGroups();
    if (!mounted) return;
    final updated = await showDialog<Student>(
      context: context,
      builder: (_) => _StudentEditDialog(
        student: student,
        groups: groups,
        currentGroupId: _group?.id,
      ),
    );
    if (updated == null) return;
    await widget.repository.updateStudent(updated);
    if (!mounted) return;
    final updatedGroup = updated.groupId == null
        ? null
        : await widget.repository.getGroup(updated.groupId!);
    if (!mounted) return;
    final freshStudent =
        (await widget.repository.getStudent(widget.studentId)) ?? updated;
    if (!mounted) return;
    setState(() {
      _student = freshStudent;
      _group = updatedGroup;
    });
  }

  Future<void> _addPreviousSemester() async {
    final result = await showDialog<_PreviousDraft>(
      context: context,
      builder: (_) => const _PreviousSemesterDialog(),
    );
    if (result == null) return;
    final semester = await widget.repository.addPreviousSemester(
      widget.studentId,
      result.name,
      result.finalH,
    );
    if (!mounted) return;
    setState(() => _previous = [..._previous, semester]);
  }

  Future<void> _editPreviousSemester(Semester semester) async {
    final id = semester.id;
    if (id == null) return;
    final result = await showDialog<_PreviousDraft>(
      context: context,
      builder: (_) => _PreviousSemesterDialog(
        name: semester.name,
        finalH: semester.previousFinalH,
      ),
    );
    if (result == null) return;
    await widget.repository.renameSemester(id, result.name);
    await widget.repository.updatePreviousSemesterFinal(id, result.finalH);
    if (!mounted) return;
    setState(() {
      _previous = [
        for (final item in _previous)
          if (item.id == id)
            item.copyWith(name: result.name, previousFinalH: result.finalH)
          else
            item,
      ];
    });
  }

  Future<void> _deletePreviousSemester(Semester semester) async {
    final id = semester.id;
    if (id == null) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Удалить семестр?'),
        content: Text('«${semester.name}» больше не будет учитываться.'),
        actions: [
          DialogActions(
            children: [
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
        ],
      ),
    );
    if (confirmed != true) return;
    await widget.repository.deleteSemester(id);
    if (!mounted) return;
    setState(
      () => _previous = _previous.where((item) => item.id != id).toList(),
    );
  }

  /// Среднее по всем семестрам, включая текущий, без учёта зачёта.
  int? get _averageSemestersH =>
      _previous.isEmpty ? null : _rating?.avgSemestersH;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final student = _student;
    final group = _group;
    final current = _current;
    final rating = _rating;

    final groupParts = <String>[];
    if (group != null) {
      final number = group.number.trim();
      groupParts.add(number.isEmpty ? 'Без номера' : '$number гр.');
      groupParts.add('${group.course} курс');
    } else {
      final number = student?.group.trim() ?? '';
      if (number.isNotEmpty) groupParts.add('$number гр.');
    }
    final groupFaculty = group?.faculty.trim() ?? '';
    final faculty = _faculties.shortNameFor(
      groupFaculty.isNotEmpty ? groupFaculty : student?.faculty ?? '',
    );
    if (faculty.isNotEmpty) groupParts.add(faculty);
    final journalNumber = student?.journalNumber.trim() ?? '';
    final groupLabel = groupParts.join(' · ');

    return Scaffold(
      appBar: AppBar(
        title: Text(student?.displayName ?? 'Студент'),
        actions: [
          IconButton(
            onPressed: _editStudent,
            icon: const Icon(Icons.edit_outlined),
            tooltip: 'Изменить данные',
          ),
        ],
      ),
      body: _loading || current == null
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: EdgeInsets.fromLTRB(
                screenPadding,
                cardGap,
                screenPadding,
                32 + MediaQuery.viewPaddingOf(context).bottom,
              ),
              children: [
                if (journalNumber.isNotEmpty || groupLabel.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: cardGap),
                    child: Align(
                      alignment: AlignmentDirectional.centerStart,
                      child: Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          if (journalNumber.isNotEmpty)
                            Chip(
                              label: Text(
                                '№ $journalNumber',
                                semanticsLabel:
                                    'Номер в журнале: $journalNumber',
                              ),
                              backgroundColor:
                                  theme.colorScheme.secondaryContainer,
                              labelStyle: theme.textTheme.labelLarge?.copyWith(
                                color: theme.colorScheme.onSecondaryContainer,
                                fontWeight: FontWeight.w600,
                              ),
                              visualDensity: VisualDensity.compact,
                            ),
                          if (groupLabel.isNotEmpty)
                            Chip(
                              label: FittedBox(
                                fit: BoxFit.scaleDown,
                                child: Text(
                                  groupLabel,
                                  maxLines: 1,
                                  softWrap: false,
                                  semanticsLabel: groupParts.join(', '),
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                _GradesCard(
                  current: current,
                  onChange: _changeCount,
                  onSetCount: _setCount,
                  onOpenTapMode: () => _openTapMode(current),
                  onClear: _clearGrades,
                  onHasNbChanged: (value) =>
                      _updateCurrent(current.copyWith(hasNb: value)),
                ),
                const SizedBox(height: cardGap),
                _SemesterCard(
                  controller: _base,
                  bonus: _bonus,
                  penalty: _penalty,
                  rating: rating,
                  hasOverride: current.baseOverrideH != null,
                  onChanged: _onBaseChanged,
                  onReset: _resetBase,
                  onBonusChanged: _onBonusChanged,
                  onPenaltyChanged: _onPenaltyChanged,
                ),
                const SizedBox(height: cardGap),
                _PreviousSemestersCard(
                  semesters: _previous,
                  averageH: _averageSemestersH,
                  onAdd: _addPreviousSemester,
                  onEdit: _editPreviousSemester,
                  onDelete: _deletePreviousSemester,
                ),
                const SizedBox(height: cardGap),
                _CreditCard(
                  controller: _credit,
                  rating: rating,
                  onChanged: _onCreditChanged,
                  onSet: _setCredit,
                ),
                const SizedBox(height: cardGap),
                _ResultCard(
                  rating: rating,
                  hasNb: current.hasNb,
                  previousCount: _previous.length,
                ),
              ],
            ),
    );
  }
}

bool _hasGrades(Semester semester) =>
    semester.reg2 +
        semester.reg3 +
        semester.reg4 +
        semester.reg5 +
        semester.fin2 +
        semester.fin3 +
        semester.fin4 +
        semester.fin5 >
    0;

int _gradeCount(Semester current, {required bool isFinal, required int grade}) {
  if (isFinal) {
    return switch (grade) {
      2 => current.fin2,
      3 => current.fin3,
      4 => current.fin4,
      _ => current.fin5,
    };
  }
  return switch (grade) {
    2 => current.reg2,
    3 => current.reg3,
    4 => current.reg4,
    _ => current.reg5,
  };
}

/// Применить изменение счётчика оценки (только счётчики, без сохранения).
Semester _applyGradeDelta(
  Semester current, {
  required bool isFinal,
  required int grade,
  required int delta,
}) {
  final next = _gradeCount(current, isFinal: isFinal, grade: grade) + delta;
  return _applyGradeSet(current, isFinal: isFinal, grade: grade, count: next);
}

/// Задать точное количество оценок (только счётчик, без сохранения).
Semester _applyGradeSet(
  Semester current, {
  required bool isFinal,
  required int grade,
  required int count,
}) {
  final key = '${isFinal ? 'fin' : 'reg'}$grade';
  final next = count.clamp(0, 999);
  return current.copyWith(
    reg2: key == 'reg2' ? next : null,
    reg3: key == 'reg3' ? next : null,
    reg4: key == 'reg4' ? next : null,
    reg5: key == 'reg5' ? next : null,
    fin2: key == 'fin2' ? next : null,
    fin3: key == 'fin3' ? next : null,
    fin4: key == 'fin4' ? next : null,
    fin5: key == 'fin5' ? next : null,
  );
}

class _TapModeButton extends StatelessWidget {
  const _TapModeButton({required this.onPressed});

  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return FilledButton.tonalIcon(
      onPressed: onPressed,
      icon: const Icon(Icons.touch_app_outlined),
      label: const Text('Режим счёта'),
    );
  }
}

/// Режим счёта по нажатиям: крупные кнопки оценок, живой счётчик,
/// отмена последнего действия. Изменения применяются только по «Готово».
class _TapCountSheet extends StatefulWidget {
  const _TapCountSheet({
    required this.initial,
    required this.threshold,
    required this.previousFinalHs,
  });

  final Semester initial;
  final int threshold;
  final List<int> previousFinalHs;

  @override
  State<_TapCountSheet> createState() => _TapCountSheetState();
}

class _TapCountSheetState extends State<_TapCountSheet> {
  late Semester _draft = widget.initial;
  bool _isFinal = false;
  final List<_TapStep> _history = [];

  RatingBreakdown get _rating => calculateRating(
    reg2: _draft.reg2,
    reg3: _draft.reg3,
    reg4: _draft.reg4,
    reg5: _draft.reg5,
    fin2: _draft.fin2,
    fin3: _draft.fin3,
    fin4: _draft.fin4,
    fin5: _draft.fin5,
    baseOverrideH: _draft.baseOverrideH,
    previousFinalHs: widget.previousFinalHs,
    credit: _draft.credit,
    bonusH: _draft.bonusH,
    penaltyH: _draft.penaltyH,
    threshold: widget.threshold,
  );

  int _count(bool isFinal, int grade) {
    final current = _draft;
    if (isFinal) {
      return switch (grade) {
        2 => current.fin2,
        3 => current.fin3,
        4 => current.fin4,
        _ => current.fin5,
      };
    }
    return switch (grade) {
      2 => current.reg2,
      3 => current.reg3,
      4 => current.reg4,
      _ => current.reg5,
    };
  }

  void _tap(int grade) {
    final updated = _applyGradeDelta(
      _draft,
      isFinal: _isFinal,
      grade: grade,
      delta: 1,
    );
    setState(() {
      _draft = updated;
      _history.add(_TapStep(isFinal: _isFinal, grade: grade, delta: 1));
    });
  }

  void _undo() {
    if (_history.isEmpty) return;
    final step = _history.removeLast();
    setState(() {
      _draft = _applyGradeDelta(
        _draft,
        isFinal: step.isFinal,
        grade: step.grade,
        delta: -step.delta,
      );
    });
  }

  void _reset() {
    setState(() {
      _draft = _isFinal
          ? _draft.copyWith(fin2: 0, fin3: 0, fin4: 0, fin5: 0)
          : _draft.copyWith(reg2: 0, reg3: 0, reg4: 0, reg5: 0);
      _history.removeWhere((step) => step.isFinal == _isFinal);
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final rating = _rating;
    final total =
        _draft.reg2 +
        _draft.reg3 +
        _draft.reg4 +
        _draft.reg5 +
        _draft.fin2 +
        _draft.fin3 +
        _draft.fin4 +
        _draft.fin5;
    final changed =
        _draft.reg2 != widget.initial.reg2 ||
        _draft.reg3 != widget.initial.reg3 ||
        _draft.reg4 != widget.initial.reg4 ||
        _draft.reg5 != widget.initial.reg5 ||
        _draft.fin2 != widget.initial.fin2 ||
        _draft.fin3 != widget.initial.fin3 ||
        _draft.fin4 != widget.initial.fin4 ||
        _draft.fin5 != widget.initial.fin5;

    return Padding(
      padding: EdgeInsets.fromLTRB(
        16,
        0,
        16,
        16 + MediaQuery.viewPaddingOf(context).bottom,
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text('Режим счёта', style: theme.textTheme.titleLarge),
          const SizedBox(height: 4),
          Text(
            'Нажмите на оценку, чтобы добавить одну. Итог пересчитывается '
            'сразу, но сохраняется только после «Готово».',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 16),
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: theme.colorScheme.surfaceContainerHighest.withValues(
                alpha: 0.45,
              ),
              borderRadius: BorderRadius.circular(16),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Текущий итог',
                        style: theme.textTheme.labelLarge?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                    Text(
                      'Оценок: $total',
                      style: theme.textTheme.labelMedium?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Wrap(
                  crossAxisAlignment: WrapCrossAlignment.end,
                  spacing: 8,
                  runSpacing: 2,
                  children: [
                    Text(
                      rating.final100H == null
                          ? '—'
                          : formatHundredths(rating.final100H!),
                      style: theme.textTheme.displaySmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: theme.colorScheme.primary,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                    if (rating.final100H != null)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 6),
                        child: Text(
                          'из 100 · ${rating.level5}',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                      ),
                  ],
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          SegmentedButton<bool>(
            segments: const [
              ButtonSegment(
                value: false,
                icon: Icon(Icons.groups_outlined),
                label: Text('Обычные'),
              ),
              ButtonSegment(
                value: true,
                icon: Icon(Icons.flag_outlined),
                label: Text('Итоговые'),
              ),
            ],
            selected: {_isFinal},
            onSelectionChanged: (value) =>
                setState(() => _isFinal = value.first),
          ),
          const SizedBox(height: 12),
          for (final pair in const [
            [2, 3],
            [4, 5],
          ])
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Row(
                children: [
                  Expanded(
                    child: _TapGradeRow(
                      grade: pair[0],
                      count: _count(_isFinal, pair[0]),
                      onTap: () => _tap(pair[0]),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: _TapGradeRow(
                      grade: pair[1],
                      count: _count(_isFinal, pair[1]),
                      onTap: () => _tap(pair[1]),
                    ),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 2),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: _history.isEmpty ? null : _undo,
                  icon: const Icon(Icons.undo),
                  label: const Text('Отменить'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: TextButton.icon(
                  onPressed: _reset,
                  icon: const Icon(Icons.restart_alt),
                  label: const Text('Сбросить'),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  onPressed: () => Navigator.pop(context),
                  child: const Text('Отменить всё'),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: FilledButton(
                  onPressed: changed
                      ? () => Navigator.pop(context, _draft)
                      : () => Navigator.pop(context),
                  child: const Text('Готово'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _TapStep {
  const _TapStep({
    required this.isFinal,
    required this.grade,
    required this.delta,
  });

  final bool isFinal;
  final int grade;
  final int delta;
}

class _TapGradeRow extends StatelessWidget {
  const _TapGradeRow({
    required this.grade,
    required this.count,
    required this.onTap,
  });

  final int grade;
  final int count;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final foreground = theme.colorScheme.onPrimaryContainer;
    return Material(
      color: theme.colorScheme.primaryContainer,
      borderRadius: BorderRadius.circular(20),
      child: InkWell(
        borderRadius: BorderRadius.circular(20),
        onTap: onTap,
        child: SizedBox(
          height: 116,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Text(
                  '$grade',
                  style: theme.textTheme.displaySmall?.copyWith(
                    fontWeight: FontWeight.w800,
                    color: foreground,
                  ),
                ),
                const SizedBox(height: 2),
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(
                      '× $count',
                      style: theme.textTheme.titleLarge?.copyWith(
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: foreground,
                      ),
                    ),
                    const SizedBox(width: 6),
                    Icon(Icons.add_circle_outline, size: 24, color: foreground),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _GradesCard extends StatelessWidget {
  const _GradesCard({
    required this.current,
    required this.onChange,
    required this.onSetCount,
    required this.onOpenTapMode,
    required this.onClear,
    required this.onHasNbChanged,
  });

  final Semester current;
  final void Function({
    required bool isFinal,
    required int grade,
    required int delta,
  })
  onChange;
  final void Function({
    required bool isFinal,
    required int grade,
    required int count,
  })
  onSetCount;
  final VoidCallback onOpenTapMode;
  final VoidCallback onClear;
  final ValueChanged<bool> onHasNbChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return _SectionCard(
      title: 'Оценки за занятия',
      trailing: IconButton(
        onPressed: _hasGrades(current) ? onClear : null,
        icon: const Icon(Icons.delete_sweep_outlined),
        tooltip: 'Очистить оценки',
        color: theme.colorScheme.error,
        visualDensity: VisualDensity.compact,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _TapModeButton(onPressed: onOpenTapMode),
          const SizedBox(height: 12),
          _GradeCounters(
            title: 'Обычные',
            values: [current.reg2, current.reg3, current.reg4, current.reg5],
            isFinal: false,
            onChange: onChange,
            onSetCount: onSetCount,
          ),
          const Divider(height: 28),
          _GradeCounters(
            title: 'Итоговые',
            values: [current.fin2, current.fin3, current.fin4, current.fin5],
            isFinal: true,
            onChange: onChange,
            onSetCount: onSetCount,
          ),
          const Divider(height: 28),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Есть Нб'),
            subtitle: Text(
              'Незакрытые пропуски.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            value: current.hasNb,
            onChanged: onHasNbChanged,
          ),
        ],
      ),
    );
  }
}

class _GradeCounters extends StatelessWidget {
  const _GradeCounters({
    required this.title,
    required this.values,
    required this.isFinal,
    required this.onChange,
    required this.onSetCount,
  });

  final String title;
  final List<int> values;
  final bool isFinal;
  final void Function({
    required bool isFinal,
    required int grade,
    required int delta,
  })
  onChange;
  final void Function({
    required bool isFinal,
    required int grade,
    required int count,
  })
  onSetCount;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: theme.textTheme.titleSmall?.copyWith(
            color: theme.colorScheme.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 8),
        for (var index = 0; index < 4; index++)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 2),
            child: Row(
              children: [
                SizedBox(
                  width: 36,
                  child: Text(
                    '${index + 2}',
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                Expanded(
                  child: Center(
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        IconButton.filledTonal(
                          onPressed: values[index] == 0
                              ? null
                              : () => onChange(
                                  isFinal: isFinal,
                                  grade: index + 2,
                                  delta: -1,
                                ),
                          icon: const Icon(Icons.remove),
                          tooltip: 'Уменьшить количество оценок ${index + 2}',
                        ),
                        const SizedBox(width: 12),
                        _EditableCount(
                          value: values[index],
                          tooltip: 'Изменить количество оценок ${index + 2}',
                          onChanged: (count) => onSetCount(
                            isFinal: isFinal,
                            grade: index + 2,
                            count: count,
                          ),
                        ),
                        const SizedBox(width: 12),
                        IconButton.filledTonal(
                          onPressed: () => onChange(
                            isFinal: isFinal,
                            grade: index + 2,
                            delta: 1,
                          ),
                          icon: const Icon(Icons.add),
                          tooltip: 'Увеличить количество оценок ${index + 2}',
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

/// Счётчик, который можно поправить вручную по нажатию на число.
class _EditableCount extends StatefulWidget {
  const _EditableCount({
    required this.value,
    required this.tooltip,
    required this.onChanged,
  });

  final int value;
  final String tooltip;
  final ValueChanged<int> onChanged;

  @override
  State<_EditableCount> createState() => _EditableCountState();
}

class _EditableCountState extends State<_EditableCount> {
  final TextEditingController _controller = TextEditingController();
  final FocusNode _focusNode = FocusNode();
  bool _editing = false;

  @override
  void initState() {
    super.initState();
    _controller.text = '${widget.value}';
    _focusNode.addListener(_onFocusChanged);
  }

  @override
  void didUpdateWidget(covariant _EditableCount oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_editing && oldWidget.value != widget.value) {
      _controller.text = '${widget.value}';
    }
  }

  @override
  void dispose() {
    _focusNode.removeListener(_onFocusChanged);
    _focusNode.dispose();
    _controller.dispose();
    super.dispose();
  }

  void _onFocusChanged() {
    if (!_focusNode.hasFocus && _editing) {
      _commit(_controller.text);
    }
  }

  void _startEditing() {
    _controller.text = '${widget.value}';
    setState(() => _editing = true);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _focusNode.requestFocus();
      _controller.selection = TextSelection(
        baseOffset: 0,
        extentOffset: _controller.text.length,
      );
    });
  }

  void _commit(String raw) {
    if (!_editing) return;
    final parsed = int.tryParse(raw.trim());
    final count = (parsed ?? widget.value).clamp(0, 999);
    setState(() => _editing = false);
    _focusNode.unfocus();
    if (count != widget.value) widget.onChanged(count);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_editing) {
      return ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 84),
        child: TextField(
          controller: _controller,
          focusNode: _focusNode,
          autofocus: true,
          keyboardType: TextInputType.number,
          textAlign: TextAlign.center,
          maxLength: 3,
          buildCounter: (
            _, {
            required currentLength,
            required isFocused,
            maxLength,
          }) => null,
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
          style: theme.textTheme.titleLarge?.copyWith(
            fontFeatures: const [FontFeature.tabularFigures()],
          ),
          decoration: const InputDecoration(
            isDense: true,
            contentPadding: EdgeInsets.symmetric(horizontal: 8, vertical: 8),
            hintText: '0',
          ),
          onSubmitted: _commit,
          onTapOutside: (_) => _focusNode.unfocus(),
        ),
      );
    }

    return Tooltip(
      message: widget.tooltip,
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: _startEditing,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 44, minWidth: 56),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
            child: Center(
              child: Text(
                '${widget.value}',
                style: theme.textTheme.titleLarge?.copyWith(
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Не даёт ввести балл больше 100; пустое поле соответствует «не указан».
class _CreditRangeFormatter extends TextInputFormatter {
  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    final value = int.tryParse(newValue.text);
    if (newValue.text.isNotEmpty && (value == null || value > 100)) {
      return oldValue;
    }
    return newValue;
  }
}

class _CreditInput extends StatelessWidget {
  const _CreditInput({
    required this.controller,
    required this.onChanged,
    required this.onDecrease,
    required this.onIncrease,
  });

  final TextEditingController controller;
  final ValueChanged<String> onChanged;
  final VoidCallback? onDecrease;
  final VoidCallback? onIncrease;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final field = TextField(
      controller: controller,
      keyboardType: TextInputType.number,
      inputFormatters: [
        FilteringTextInputFormatter.digitsOnly,
        _CreditRangeFormatter(),
      ],
      maxLength: 3,
      textAlign: TextAlign.center,
      selectAllOnFocus: true,
      onChanged: onChanged,
      onTapOutside: (_) => FocusScope.of(context).unfocus(),
      style: theme.textTheme.titleLarge?.copyWith(
        fontFeatures: const [FontFeature.tabularFigures()],
      ),
      decoration: InputDecoration(
        isDense: true,
        counterText: '',
        hintText: 'из 100',
        hintStyle: theme.textTheme.bodyMedium?.copyWith(
          color: theme.colorScheme.onSurfaceVariant,
        ),
        contentPadding: const EdgeInsets.symmetric(horizontal: 8, vertical: 12),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
      ),
    );
    return Row(
      mainAxisAlignment: MainAxisAlignment.center,
      spacing: 12,
      children: [
        IconButton.filledTonal(
          onPressed: onDecrease,
          icon: const Icon(Icons.remove),
          tooltip: 'Уменьшить балл зачёта',
        ),
        Flexible(
          child: CallbackShortcuts(
            bindings: {
              const SingleActivator(LogicalKeyboardKey.arrowDown): ?onDecrease,
              const SingleActivator(LogicalKeyboardKey.arrowUp): ?onIncrease,
            },
            child: Semantics(
              label: 'Балл зачёта по 100-балльной шкале',
              child: SizedBox(width: 112, child: field),
            ),
          ),
        ),
        IconButton.filledTonal(
          onPressed: onIncrease,
          icon: const Icon(Icons.add),
          tooltip: 'Увеличить балл зачёта',
        ),
      ],
    );
  }
}

/// Числовое поле с постоянной подписью: подпись остаётся видимой при вводе.
class _LabeledNumberField extends StatelessWidget {
  const _LabeledNumberField({
    required this.controller,
    required this.onChanged,
    required this.labelText,
    required this.semanticsLabel,
    required this.decimal,
    required this.maxLength,
    this.valueStyle,
  });

  final TextEditingController controller;
  final ValueChanged<String> onChanged;
  final String labelText;
  final String semanticsLabel;
  final bool decimal;
  final int maxLength;

  /// Стиль введённого числа; без него используется `titleMedium`.
  final TextStyle? valueStyle;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Semantics(
      label: semanticsLabel,
      child: TextField(
        controller: controller,
        keyboardType: decimal
            ? const TextInputType.numberWithOptions(decimal: true)
            : TextInputType.number,
        inputFormatters: [
          FilteringTextInputFormatter.allow(
            RegExp(decimal ? r'[0-9,\.]' : r'[0-9]'),
          ),
        ],
        maxLength: maxLength,
        buildCounter: (
          _, {
          required currentLength,
          required isFocused,
          maxLength,
        }) => null,
        maxLines: 1,
        onChanged: onChanged,
        style: (valueStyle ?? theme.textTheme.titleMedium)?.copyWith(
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
        decoration: InputDecoration(
          labelText: labelText,
          labelStyle: theme.textTheme.titleMedium,
          contentPadding: const EdgeInsets.symmetric(
            horizontal: 12,
            vertical: 12,
          ),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
        ),
      ),
    );
  }
}

class _InlineBadge extends StatelessWidget {
  const _InlineBadge({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      constraints: const BoxConstraints(minWidth: 88),
      alignment: Alignment.center,
      padding: const EdgeInsets.symmetric(horizontal: 8),
      decoration: BoxDecoration(
        color: theme.colorScheme.primaryContainer,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        text,
        textAlign: TextAlign.center,
        style: theme.textTheme.headlineMedium?.copyWith(
          fontWeight: FontWeight.w700,
          color: theme.colorScheme.onPrimaryContainer,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      ),
    );
  }
}

/// Целые баллы показываем без «,00», дробные из сохранённых данных — с сотыми.
String _formatPoints(int valueH) =>
    valueH % 100 == 0 ? '${valueH ~/ 100}' : formatHundredths(valueH);

class _SemesterCard extends StatelessWidget {
  const _SemesterCard({
    required this.controller,
    required this.bonus,
    required this.penalty,
    required this.rating,
    required this.hasOverride,
    required this.onChanged,
    required this.onReset,
    required this.onBonusChanged,
    required this.onPenaltyChanged,
  });

  final TextEditingController controller;
  final TextEditingController bonus;
  final TextEditingController penalty;
  final RatingBreakdown? rating;
  final bool hasOverride;
  final ValueChanged<String> onChanged;
  final VoidCallback onReset;
  final ValueChanged<String> onBonusChanged;
  final ValueChanged<String> onPenaltyChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final r = rating;
    final points = r?.base100;
    final semesterTotalH = r?.semesterTotalH;
    final belowThreshold =
        semesterTotalH != null && semesterTotalH < (r?.threshold ?? 61) * 100;

    return _SectionCard(
      title: 'Среднее за семестр',
      backgroundColor: belowThreshold ? theme.colorScheme.errorContainer : null,
      trailing: hasOverride
          ? IconButton(
              onPressed: onReset,
              icon: const Icon(Icons.restart_alt),
              tooltip: 'Сбросить к расчётному',
              visualDensity: VisualDensity.compact,
            )
          : null,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Expanded(
                  child: _LabeledNumberField(
                    controller: controller,
                    onChanged: onChanged,
                    labelText: 'По 5-ти бальной',
                    semanticsLabel: 'Средний балл по 5-балльной шкале',
                    decimal: true,
                    maxLength: 5,
                    valueStyle: theme.textTheme.titleLarge,
                  ),
                ),
                const SizedBox(width: 12),
                _InlineBadge(text: points == null ? '—' : '$points'),
              ],
            ),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: _LabeledNumberField(
                  controller: bonus,
                  onChanged: onBonusChanged,
                  labelText: 'Бонус',
                  semanticsLabel: 'Бонус, баллов',
                  decimal: false,
                  maxLength: 4,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: _LabeledNumberField(
                  controller: penalty,
                  onChanged: onPenaltyChanged,
                  labelText: 'Штраф',
                  semanticsLabel: 'Штраф, баллов',
                  decimal: false,
                  maxLength: 4,
                ),
              ),
            ],
          ),
          if (r?.hasAdjustments ?? false) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: BoxDecoration(
                color: theme.colorScheme.surfaceContainerHighest.withValues(
                  alpha: 0.45,
                ),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      'Итог, баллы',
                      style: theme.textTheme.bodyMedium?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ),
                  Text(
                    semesterTotalH == null
                        ? '—'
                        : _formatPoints(semesterTotalH),
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (belowThreshold) ...[
            const SizedBox(height: 12),
            Text(
              'Требуется повышение рейтинга',
              style: theme.textTheme.bodyMedium?.copyWith(
                color: theme.colorScheme.onErrorContainer,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _CreditCard extends StatelessWidget {
  const _CreditCard({
    required this.controller,
    required this.rating,
    required this.onChanged,
    required this.onSet,
  });

  final TextEditingController controller;
  final RatingBreakdown? rating;
  final ValueChanged<String> onChanged;
  final ValueChanged<int> onSet;

  void _step(int delta) {
    // Два быстрых нажатия могут прийти до следующей перерисовки.
    final next = (int.tryParse(controller.text) ?? 0) + delta;
    if (next >= 0 && next <= 100) onSet(next);
  }

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder(
      valueListenable: controller,
      builder: (context, value, _) =>
          _buildCard(context, int.tryParse(value.text)),
    );
  }

  Widget _buildCard(BuildContext context, int? score) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final points = score ?? 0;
    final invalid = points > 100;
    // Пока набирается число, не показываем результат предыдущего ввода.
    final state = rating?.credit == score ? rating?.creditState : null;

    return _SectionCard(
      title: 'Зачёт',
      trailing: state == CreditState.passed
          ? Text(
              'Сдан',
              style: theme.textTheme.labelLarge?.copyWith(
                color: colors.primary,
              ),
            )
          : null,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        spacing: 12,
        children: [
          _CreditInput(
            controller: controller,
            onChanged: onChanged,
            onDecrease: points == 0 ? null : () => _step(-1),
            onIncrease: invalid || points >= 100 ? null : () => _step(1),
          ),
          _CreditPresets(score: score, onSet: onSet),
          if (invalid || state == CreditState.failed)
            Text(
              invalid
                  ? 'Введите балл от 0 до 100.'
                  : 'Зачёт не сдан. В расчёте не учитывается.',
              style: theme.textTheme.bodySmall?.copyWith(color: colors.error),
            ),
        ],
      ),
    );
  }
}

class _CreditPresets extends StatelessWidget {
  const _CreditPresets({required this.score, required this.onSet});

  final int? score;
  final ValueChanged<int> onSet;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    const gap = 8.0;
    const padding = EdgeInsets.symmetric(horizontal: 4, vertical: 6);
    final labels = [for (final r in gradeRanges) '(${r.min}–${r.max})'];
    final style = theme.textTheme.bodySmall!;
    // Если хотя бы один диапазон не помещается, выводим кнопки столбцом.
    final labelWidth = TextPainter.computeWidth(
      text: TextSpan(
        text: labels.join('\n'),
        style: MediaQuery.boldTextOf(context)
            ? style.copyWith(fontWeight: FontWeight.bold)
            : style,
      ),
      textDirection: Directionality.of(context),
      textScaler: MediaQuery.textScalerOf(context),
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        final width =
            (constraints.maxWidth - gap * (labels.length - 1)) / labels.length;
        final stacked = width < 48 || width < labelWidth + padding.horizontal;
        final buttons = List.generate(gradeRanges.length, (i) {
          final range = gradeRanges[i];
          final points = score;
          final selected =
              points != null && points >= range.min && points <= range.max;
          return OutlinedButton(
            isSelected: selected,
            onPressed: () => onSet(range.min),
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(48, 48),
              padding: padding,
              backgroundColor: selected ? colors.primaryContainer : null,
              side: BorderSide(
                color: selected ? colors.primary : colors.outlineVariant,
                width: selected ? 2 : 1,
              ),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(12),
              ),
            ),
            child: Text.rich(
              TextSpan(
                text: '${range.grade}${stacked ? '  ' : '\n'}',
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                  color: selected ? colors.onPrimaryContainer : colors.primary,
                ),
                children: [
                  TextSpan(
                    text: labels[i],
                    style: style.copyWith(
                      color: selected
                          ? colors.onPrimaryContainer
                          : colors.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
              textAlign: TextAlign.center,
              semanticsLabel:
                  'Оценка ${range.grade}, от ${range.min} до ${range.max}. Поставить ${range.min}',
            ),
          );
        });
        if (stacked) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            spacing: gap,
            children: buttons,
          );
        }
        return Row(
          spacing: gap,
          children: [for (final button in buttons) Expanded(child: button)],
        );
      },
    );
  }
}

class _ResultCard extends StatelessWidget {
  const _ResultCard({
    required this.rating,
    required this.hasNb,
    required this.previousCount,
  });

  final RatingBreakdown? rating;
  final bool hasNb;
  final int previousCount;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final value = rating;
    final semesterTotalH = value?.semesterTotalH;
    final points = value?.final100H;
    final score = points == null ? null : formatHundredths(points);
    final levelWord = value?.levelWord ?? '';
    final splitGrade = levelWord.contains(' ');
    final resultColor = theme.colorScheme.onPrimaryContainer;

    return _SectionCard(
      title: 'Расчёт',
      child: value == null || score == null
          ? Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Добавьте оценки за занятия, чтобы увидеть итог.',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    _StepChip(
                      number: '1',
                      text: 'Обычные и итоговые оценки',
                      active: true,
                    ),
                    _StepChip(
                      number: '2',
                      text: 'Зачёт',
                      active: value?.credit != null,
                    ),
                    _StepChip(number: '3', text: 'Итог', active: false),
                  ],
                ),
              ],
            )
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.primaryContainer,
                    borderRadius: BorderRadius.circular(14),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: FittedBox(
                          fit: BoxFit.scaleDown,
                          alignment: AlignmentDirectional.centerStart,
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              // Баллы — на выделенной подложке.
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 4,
                                ),
                                decoration: BoxDecoration(
                                  color: theme.colorScheme.surface,
                                  borderRadius: BorderRadius.circular(14),
                                ),
                                child: Text(
                                  score,
                                  semanticsLabel: '$score из 100',
                                  style: theme.textTheme.displayMedium
                                      ?.copyWith(
                                        fontWeight: FontWeight.w700,
                                        color: resultColor,
                                        fontFeatures: const [
                                          FontFeature.tabularFigures(),
                                        ],
                                      ),
                                ),
                              ),
                              const SizedBox(width: 24),
                              Text.rich(
                                TextSpan(
                                  children: [
                                    TextSpan(
                                      text: value.level5,
                                      style: theme.textTheme.displaySmall
                                          ?.copyWith(
                                            height: splitGrade ? 1 : null,
                                            fontWeight: FontWeight.w800,
                                            color: resultColor,
                                            fontFeatures: const [
                                              FontFeature.tabularFigures(),
                                            ],
                                          ),
                                    ),
                                    TextSpan(
                                      text: splitGrade
                                          ? '\n$levelWord'
                                          : ' $levelWord',
                                      style: theme.textTheme.titleSmall
                                          ?.copyWith(
                                            fontWeight: FontWeight.w600,
                                            color: resultColor.withValues(
                                              alpha: 0.86,
                                            ),
                                          ),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                      if (hasNb) ...[
                        const SizedBox(width: 8),
                        Tooltip(
                          message: 'Есть незакрытые пропуски',
                          child: Icon(
                            Icons.warning_amber_rounded,
                            size: 20,
                            color: theme.colorScheme.error,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(height: 16),
                Text(
                  'Как получился балл',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 6),
                _ResultRow(
                  label: 'За занятия',
                  trailing: Wrap(
                    spacing: 4,
                    children: [
                      _AvgInfo(
                        valueH: value.avgRegularH,
                        explanation: 'Среднее по обычным занятиям',
                      ),
                      _AvgInfo(
                        valueH: value.avgFinalH,
                        explanation: 'Среднее по итоговым занятиям',
                        color: value.hasFailedFinal
                            ? theme.colorScheme.error
                            : null,
                      ),
                    ],
                  ),
                ),
                _ResultRow(
                  label: 'Среднее',
                  value: value.base5H == null
                      ? '—'
                      : '${formatHundredths(value.base5H!)} → '
                            '${value.base100}',
                ),
                if (semesterTotalH != null && value.hasAdjustments) ...[
                  if (value.bonusH != 0)
                    _ResultRow(
                      label: 'Бонус',
                      value: '+${_formatPoints(value.bonusH)}',
                    ),
                  if (value.penaltyH != 0)
                    _ResultRow(
                      label: 'Штраф',
                      value: '−${_formatPoints(value.penaltyH)}',
                    ),
                  _ResultRow(
                    label: 'Итого за семестр',
                    value: _formatPoints(semesterTotalH),
                    calculation: _semesterCalculation(value),
                  ),
                  if (value.semesterTotalLimited)
                    Text(
                      semesterTotalH == 0
                          ? 'Минимум за семестр — 0 баллов.'
                          : 'Максимум за семестр — 100 баллов.',
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                ],
                if (value.semesterCount > 1)
                  _ResultRow(
                    label: 'Среднее ${value.semesterCount} семестров',
                    value: value.avgSemestersH == null
                        ? '—'
                        : formatHundredths(value.avgSemestersH!),
                  ),
                _ResultRow(
                  label: 'Зачёт',
                  value: _creditValue(value),
                  valueColor: value.creditState == CreditState.failed
                      ? theme.colorScheme.error
                      : null,
                ),
                if (hasNb) ...[
                  const SizedBox(height: 12),
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: theme.colorScheme.errorContainer,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Icon(
                          Icons.warning_amber_rounded,
                          size: 20,
                          color: theme.colorScheme.onErrorContainer,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            'Есть Нб: итог предварительный.',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onErrorContainer,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
                if (previousCount > 0) ...[
                  const SizedBox(height: 12),
                  Text(
                    'В расчёте также ${previousCount == 1 ? 'учтён' : 'учтены'} '
                    '$previousCount ${_semesterWord(previousCount)}.',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                  ),
                ],
              ],
            ),
    );
  }

  String _semesterCalculation(RatingBreakdown value) {
    return [
      '${value.base100}',
      if (value.bonusH != 0) '+ ${_formatPoints(value.bonusH)}',
      if (value.penaltyH != 0) '− ${_formatPoints(value.penaltyH)}',
    ].join(' ');
  }

  String _creditValue(RatingBreakdown value) {
    if (value.credit == null) return 'не указан';
    return '${value.credit}';
  }

  String _semesterWord(int count) {
    final mod100 = count % 100;
    final mod10 = count % 10;
    if (mod100 >= 11 && mod100 <= 14) return 'семестров';
    if (mod10 == 1) return 'семестр';
    if (mod10 >= 2 && mod10 <= 4) return 'семестра';
    return 'семестров';
  }
}

class _StepChip extends StatelessWidget {
  const _StepChip({
    required this.number,
    required this.text,
    required this.active,
  });

  final String number;
  final String text;
  final bool active;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: active
            ? theme.colorScheme.secondaryContainer
            : theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.5),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            number,
            style: theme.textTheme.labelMedium?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          const SizedBox(width: 6),
          Text(text, style: theme.textTheme.labelMedium),
        ],
      ),
    );
  }
}

class _PreviousSemestersCard extends StatelessWidget {
  const _PreviousSemestersCard({
    required this.semesters,
    required this.averageH,
    required this.onAdd,
    required this.onEdit,
    required this.onDelete,
  });

  final List<Semester> semesters;
  final int? averageH;
  final VoidCallback onAdd;
  final ValueChanged<Semester> onEdit;
  final ValueChanged<Semester> onDelete;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return _SectionCard(
      title: 'Прошлые семестры',
      trailing: TextButton.icon(
        onPressed: onAdd,
        icon: const Icon(Icons.add),
        label: const Text('Добавить'),
      ),
      child: semesters.isEmpty
          ? null
          : Column(
              children: [
                for (final semester in semesters)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text(semester.name),
                    subtitle: Text(
                      semester.previousFinalH == null
                          ? 'Рейтинг не указан'
                          : 'Рейтинг: ${formatHundredths(semester.previousFinalH!)}',
                    ),
                    onTap: () => onEdit(semester),
                    trailing: IconButton(
                      onPressed: () => onDelete(semester),
                      icon: const Icon(Icons.delete_outline),
                      tooltip: 'Удалить семестр',
                    ),
                  ),
                if (averageH != null) ...[
                  const Divider(height: 20),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          'Средний рейтинг',
                          style: theme.textTheme.titleMedium,
                        ),
                      ),
                      Text(
                        formatHundredths(averageH!),
                        style: theme.textTheme.titleLarge?.copyWith(
                          fontWeight: FontWeight.w700,
                          fontFeatures: const [FontFeature.tabularFigures()],
                        ),
                      ),
                    ],
                  ),
                ],
              ],
            ),
    );
  }
}

class _SectionCard extends StatelessWidget {
  const _SectionCard({
    required this.title,
    this.backgroundColor,
    this.child,
    this.trailing,
  });

  final String title;
  final Color? backgroundColor;
  final Widget? child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Card(
      color: backgroundColor,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Flexible(
                  child: Text(
                    title,
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                ),
                ?trailing,
              ],
            ),
            if (child != null) ...[const SizedBox(height: 12), child!],
          ],
        ),
      ),
    );
  }
}

class _ResultRow extends StatelessWidget {
  const _ResultRow({
    required this.label,
    this.value,
    this.calculation,
    this.valueColor,
    this.trailing,
  }) : assert(value != null || trailing != null);

  final String label;
  final String? value;
  final String? calculation;
  final Color? valueColor;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    // На узких экранах отдаём больше места двум средним и формуле.
    final compact = MediaQuery.sizeOf(context).width < 360;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          Expanded(
            flex: compact ? 2 : 3,
            child: Padding(
              padding: const EdgeInsetsDirectional.only(end: 8),
              child: Text(
                label,
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          ),
          Expanded(
            flex: 4,
            child:
                trailing ??
                Text.rich(
                  TextSpan(
                    text: value,
                    children: [
                      if (calculation != null)
                        TextSpan(
                          text: ' ($calculation)',
                          style: theme.textTheme.bodyLarge?.copyWith(
                            color: theme.colorScheme.onSurfaceVariant,
                          ),
                        ),
                    ],
                  ),
                  textAlign: TextAlign.start,
                  style: theme.textTheme.headlineSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                    color: valueColor,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
          ),
        ],
      ),
    );
  }
}

class _AvgInfo extends StatelessWidget {
  const _AvgInfo({required this.valueH, required this.explanation, this.color});

  final int? valueH;
  final String explanation;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          valueH == null ? '—' : formatHundredths(valueH!),
          style: theme.textTheme.bodyLarge?.copyWith(
            fontSize: 20,
            color: color,
            fontFeatures: const [FontFeature.tabularFigures()],
          ),
        ),
        const SizedBox(width: 2),
        IconButton(
          onPressed: () {
            ScaffoldMessenger.of(context)
              ..hideCurrentSnackBar()
              ..showSnackBar(SnackBar(content: Text(explanation)));
          },
          icon: const Icon(Icons.info_outline, size: 18),
          padding: EdgeInsets.zero,
          constraints: const BoxConstraints(minWidth: 28, minHeight: 28),
          visualDensity: VisualDensity.compact,
          tooltip: explanation,
        ),
      ],
    );
  }
}

class _PreviousDraft {
  const _PreviousDraft({required this.name, required this.finalH});

  final String name;
  final int finalH;
}

class _PreviousSemesterDialog extends StatefulWidget {
  const _PreviousSemesterDialog({this.name, this.finalH});

  final String? name;
  final int? finalH;

  @override
  State<_PreviousSemesterDialog> createState() =>
      _PreviousSemesterDialogState();
}

class _PreviousSemesterDialogState extends State<_PreviousSemesterDialog> {
  static const _semesterCount = 12;

  late final TextEditingController _final = TextEditingController(
    text: widget.finalH == null ? '' : formatHundredths(widget.finalH!),
  );
  late int _number = _semesterNumberFromName(widget.name);
  String? _error;

  static int _semesterNumberFromName(String? name) {
    final match = RegExp(
      r'(\d+)\s*семестр',
      caseSensitive: false,
    ).firstMatch(name ?? '');
    final parsed = int.tryParse(match?.group(1) ?? '');
    if (parsed == null || parsed < 1 || parsed > _semesterCount) return 1;
    return parsed;
  }

  @override
  void dispose() {
    _final.dispose();
    super.dispose();
  }

  void _submit() {
    final finalH = parseHundredths(_final.text);
    if (finalH == null || finalH < 0 || finalH > 10000) {
      setState(() => _error = 'Введите рейтинг от 0 до 100');
      return;
    }
    Navigator.pop(
      context,
      _PreviousDraft(name: '$_number семестр', finalH: finalH),
    );
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.name == null ? 'Прошлый семестр' : 'Изменить семестр'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(
                width: 112,
                child: DropdownButtonFormField<int>(
                  initialValue: _number,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: 'Семестр'),
                  items: [
                    for (var number = 1; number <= _semesterCount; number++)
                      DropdownMenuItem(value: number, child: Text('$number')),
                  ],
                  onChanged: (value) {
                    if (value != null) setState(() => _number = value);
                  },
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: TextField(
                  controller: _final,
                  autofocus: widget.name == null,
                  keyboardType: const TextInputType.numberWithOptions(
                    decimal: true,
                  ),
                  inputFormatters: [
                    FilteringTextInputFormatter.allow(RegExp(r'[0-9,\.]')),
                  ],
                  decoration: const InputDecoration(
                    labelText: 'Итоговый балл',
                    hintText: 'из 100',
                  ),
                ),
              ),
            ],
          ),
          if (_error != null) ...[
            const SizedBox(height: 8),
            Align(
              alignment: Alignment.centerLeft,
              child: Text(
                _error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            ),
          ],
        ],
      ),
      actions: [
        FilledButton(onPressed: _submit, child: const Text('Сохранить')),
      ],
    );
  }
}

class _StudentEditDialog extends StatefulWidget {
  const _StudentEditDialog({
    required this.student,
    required this.groups,
    required this.currentGroupId,
  });

  final Student student;
  final List<StudyGroup> groups;
  final int? currentGroupId;

  @override
  State<_StudentEditDialog> createState() => _StudentEditDialogState();
}

class _StudentEditDialogState extends State<_StudentEditDialog> {
  late final TextEditingController _name = TextEditingController(
    text: widget.student.name,
  );
  late final TextEditingController _journal = TextEditingController(
    text: widget.student.journalNumber,
  );
  int? _groupId;

  @override
  void initState() {
    super.initState();
    _groupId = widget.currentGroupId;
  }

  @override
  void dispose() {
    _name.dispose();
    _journal.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Данные студента'),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(
              controller: _name,
              textCapitalization: TextCapitalization.words,
              decoration: const InputDecoration(labelText: 'ФИО'),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _journal,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(
                labelText: 'Номер в журнале',
                helperText: 'Можно указать вместо ФИО',
              ),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<int?>(
              initialValue: _groupId,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Группа'),
              items: [
                const DropdownMenuItem<int?>(
                  value: null,
                  child: Text('Без группы'),
                ),
                for (final group in widget.groups)
                  DropdownMenuItem<int?>(
                    value: group.id,
                    child: Text('${group.title} · ${group.subtitle}'),
                  ),
              ],
              onChanged: (value) => setState(() => _groupId = value),
            ),
          ],
        ),
      ),
      actions: [
        DialogActions(
          children: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('Отменить'),
            ),
            FilledButton(
              onPressed: () {
                // У старых записей номер группы и факультет есть и без groupId.
                final leftGroup =
                    widget.currentGroupId != null && _groupId == null;
                Navigator.pop(
                  context,
                  widget.student.copyWith(
                    name: _name.text.trim(),
                    journalNumber: _journal.text.trim(),
                    groupId: _groupId,
                    clearGroupId: _groupId == null,
                    group: leftGroup ? '' : null,
                    faculty: leftGroup ? '' : null,
                  ),
                );
              },
              child: const Text('Сохранить'),
            ),
          ],
        ),
      ],
    );
  }
}
