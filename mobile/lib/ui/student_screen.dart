import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../calc/rating.dart';
import '../data/repository.dart';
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
  Semester? _current;
  List<Semester> _previous = const [];
  bool _loading = true;

  int _threshold = 61;

  final _base = TextEditingController();
  final _credit = TextEditingController();
  final _bonus = TextEditingController();
  final _penalty = TextEditingController();

  Timer? _saveTimer;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _saveTimer?.cancel();
    final current = _current;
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

    if (!mounted) return;
    setState(() {
      _student = student;
      _current = current;
      _previous = previous;
      _threshold = threshold;
      _loading = false;
      _group = group;
      _syncBaseController(force: true);
      _credit.text = current!.credit?.toString() ?? '';
      _bonus.text = current.bonusH == 0 ? '' : formatHundredths(current.bonusH);
      _penalty.text = current.penaltyH == 0
          ? ''
          : formatHundredths(current.penaltyH);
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
    if (mounted) {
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
    final map = {
      'reg2': current.reg2,
      'reg3': current.reg3,
      'reg4': current.reg4,
      'reg5': current.reg5,
      'fin2': current.fin2,
      'fin3': current.fin3,
      'fin4': current.fin4,
      'fin5': current.fin5,
    };
    final key = '${isFinal ? 'fin' : 'reg'}$grade';
    final next = (map[key]! + delta).clamp(0, 999);
    final updated = current.copyWith(
      reg2: key == 'reg2' ? next : null,
      reg3: key == 'reg3' ? next : null,
      reg4: key == 'reg4' ? next : null,
      reg5: key == 'reg5' ? next : null,
      fin2: key == 'fin2' ? next : null,
      fin3: key == 'fin3' ? next : null,
      fin4: key == 'fin4' ? next : null,
      fin5: key == 'fin5' ? next : null,
    );
    _updateCurrent(updated, syncBase: current.baseOverrideH == null);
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
    final current = _current;
    if (current == null) return;
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(clearCredit: true));
      return;
    }
    final value = int.tryParse(raw.trim());
    if (value == null || value < 0 || value > 100) return;
    _updateCurrent(current.copyWith(credit: value));
  }

  void _onBonusChanged(String raw) {
    final current = _current;
    if (current == null) return;
    final parsed = parseHundredths(raw);
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(bonusH: 0));
      return;
    }
    if (parsed == null || parsed < 0) return;
    _updateCurrent(current.copyWith(bonusH: parsed));
  }

  void _onPenaltyChanged(String raw) {
    final current = _current;
    if (current == null) return;
    final parsed = parseHundredths(raw);
    if (raw.trim().isEmpty) {
      _updateCurrent(current.copyWith(penaltyH: 0));
      return;
    }
    if (parsed == null || parsed < 0) return;
    _updateCurrent(current.copyWith(penaltyH: parsed));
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
    await widget.repository.deleteSemester(id);
    if (!mounted) return;
    setState(
      () => _previous = _previous.where((item) => item.id != id).toList(),
    );
  }

  int? get _overallH {
    final finals = <int>[
      for (final semester in _previous)
        if (semester.previousFinalH != null) semester.previousFinalH!,
      if (_rating?.final100H != null) _rating!.final100H!,
    ];
    return finals.isEmpty ? null : overallRatingHundredths(finals);
  }

  @override
  Widget build(BuildContext context) {
    final student = _student;
    final group = _group;
    final current = _current;
    final rating = _rating;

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
              padding: const EdgeInsets.fromLTRB(
                screenPadding,
                cardGap,
                screenPadding,
                32,
              ),
              children: [
                if (group != null ||
                    (student?.group ?? '').isNotEmpty ||
                    (student?.faculty ?? '').isNotEmpty ||
                    (student?.journalNumber ?? '').isNotEmpty ||
                    current.updatedAt != null)
                  Padding(
                    padding: const EdgeInsets.only(bottom: cardGap),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: [
                        if (group != null)
                          Chip(label: Text('Группа ${group.title}')),
                        if (group != null && group.faculty.trim().isNotEmpty)
                          Chip(label: Text(group.faculty)),
                        if (group != null)
                          Chip(label: Text('${group.course} курс')),
                        if (group == null && (student?.group ?? '').isNotEmpty)
                          Chip(label: Text(student!.group)),
                        if (group == null &&
                            (student?.faculty ?? '').isNotEmpty)
                          Chip(label: Text(student!.faculty)),
                        if ((student?.journalNumber ?? '').isNotEmpty)
                          Chip(
                            label: Text(
                              '№ в журнале: ${student!.journalNumber.trim()}',
                            ),
                          ),
                        if (current.updatedAt != null)
                          Chip(
                            avatar: const Icon(Icons.schedule, size: 16),
                            label: Text(
                              'Заполнено: ${formatDateTime(current.updatedAt!)}',
                            ),
                          ),
                      ],
                    ),
                  ),
                _GradesCard(
                  current: current,
                  onChange: _changeCount,
                  onHasNbChanged: (value) =>
                      _updateCurrent(current.copyWith(hasNb: value)),
                ),
                const SizedBox(height: cardGap),
                _BaseCard(
                  controller: _base,
                  rating: rating,
                  hasOverride: current.baseOverrideH != null,
                  onChanged: _onBaseChanged,
                  onReset: _resetBase,
                ),
                const SizedBox(height: cardGap),
                _CreditCard(
                  controller: _credit,
                  rating: rating,
                  threshold: _threshold,
                  hasNb: current.hasNb,
                  onChanged: _onCreditChanged,
                ),
                const SizedBox(height: cardGap),
                _BonusCard(
                  bonus: _bonus,
                  penalty: _penalty,
                  bonusH: current.bonusH,
                  penaltyH: current.penaltyH,
                  onBonusChanged: _onBonusChanged,
                  onPenaltyChanged: _onPenaltyChanged,
                ),
                const SizedBox(height: cardGap),
                _ResultCard(rating: rating, hasNb: current.hasNb),
                const SizedBox(height: cardGap),
                _PreviousSemestersCard(
                  semesters: _previous,
                  overallH: _overallH,
                  onAdd: _addPreviousSemester,
                  onEdit: _editPreviousSemester,
                  onDelete: _deletePreviousSemester,
                ),
              ],
            ),
    );
  }
}

class _GradesCard extends StatelessWidget {
  const _GradesCard({
    required this.current,
    required this.onChange,
    required this.onHasNbChanged,
  });

  final Semester current;
  final void Function({
    required bool isFinal,
    required int grade,
    required int delta,
  })
  onChange;
  final ValueChanged<bool> onHasNbChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return _SectionCard(
      title: 'Оценки за занятия',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _GradeCounters(
            title: 'Обычные',
            values: [current.reg2, current.reg3, current.reg4, current.reg5],
            isFinal: false,
            onChange: onChange,
          ),
          const Divider(height: 28),
          _GradeCounters(
            title: 'Итоговые',
            values: [current.fin2, current.fin3, current.fin4, current.fin5],
            isFinal: true,
            onChange: onChange,
          ),
          const Divider(height: 28),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Есть Нб'),
            subtitle: Text(
              'Незакрытые пропуски. Пока не отработаны, итог в зачётку '
              'не ставится.',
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
                Expanded(
                  child: Center(
                    child: Text(
                      '${values[index]}',
                      style: theme.textTheme.titleLarge?.copyWith(
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                ),
                IconButton.filledTonal(
                  onPressed: () =>
                      onChange(isFinal: isFinal, grade: index + 2, delta: 1),
                  icon: const Icon(Icons.add),
                  tooltip: 'Увеличить количество оценок ${index + 2}',
                ),
              ],
            ),
          ),
      ],
    );
  }
}

class _BaseCard extends StatelessWidget {
  const _BaseCard({
    required this.controller,
    required this.rating,
    required this.hasOverride,
    required this.onChanged,
    required this.onReset,
  });

  final TextEditingController controller;
  final RatingBreakdown? rating;
  final bool hasOverride;
  final ValueChanged<String> onChanged;
  final VoidCallback onReset;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final base = rating?.base5H;
    final snapped = rating?.snappedBase5H;
    final points = rating?.base100;

    return _SectionCard(
      title: 'Среднее по 5-балльной',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextField(
            controller: controller,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp(r'[0-9,\.]')),
            ],
            onChanged: onChanged,
            decoration: InputDecoration(
              labelText: 'Среднее',
              suffixIcon: hasOverride
                  ? IconButton(
                      onPressed: onReset,
                      icon: const Icon(Icons.restart_alt),
                      tooltip: 'Сбросить к расчётному',
                    )
                  : null,
            ),
          ),
          const SizedBox(height: 8),
          if (base == null)
            Text(
              'Появится после ввода оценок.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          else
            Text(
              'С подтягиванием вверх: ${formatHundredths(snapped!)} → '
              '$points баллов',
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          if (rating?.base5H != null && controller.text.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                'Можно ввести вручную, значение подтянется вверх по таблице.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _CreditCard extends StatelessWidget {
  const _CreditCard({
    required this.controller,
    required this.rating,
    required this.threshold,
    required this.hasNb,
    required this.onChanged,
  });

  final TextEditingController controller;
  final RatingBreakdown? rating;
  final int threshold;
  final bool hasNb;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final state = rating?.creditState ?? CreditState.empty;
    final isFailed = state == CreditState.failed;

    return _SectionCard(
      title: 'Зачёт',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextField(
            controller: controller,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            onChanged: onChanged,
            decoration: InputDecoration(
              labelText: 'Зачёт, 100 баллов',
              helperText: 'Порог сдачи: $threshold',
              errorText: isFailed
                  ? 'Зачёт не сдан: меньше $threshold. В расчёте не учитывается.'
                  : null,
            ),
          ),
          if (state == CreditState.passed)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Row(
                children: [
                  Icon(
                    Icons.check_circle,
                    size: 18,
                    color: theme.colorScheme.primary,
                  ),
                  const SizedBox(width: 6),
                  Text('Зачёт сдан', style: theme.textTheme.bodySmall),
                ],
              ),
            ),
          if (state == CreditState.passed && hasNb)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Container(
                padding: const EdgeInsets.all(10),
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
                        'Есть Нб. Итог в зачётку ставить нельзя, пока все '
                        'пропуски не отработаны.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onErrorContainer,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _BonusCard extends StatelessWidget {
  const _BonusCard({
    required this.bonus,
    required this.penalty,
    required this.bonusH,
    required this.penaltyH,
    required this.onBonusChanged,
    required this.onPenaltyChanged,
  });

  final TextEditingController bonus;
  final TextEditingController penalty;
  final int bonusH;
  final int penaltyH;
  final ValueChanged<String> onBonusChanged;
  final ValueChanged<String> onPenaltyChanged;

  /// Свыше 10 баллов — редкий случай, просим проверить ввод.
  static const _warnThresholdH = 1000;

  @override
  Widget build(BuildContext context) {
    return _SectionCard(
      title: 'Бонусы и штрафы',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextField(
            controller: bonus,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp(r'[0-9,\.]')),
            ],
            onChanged: onBonusChanged,
            decoration: const InputDecoration(
              labelText: 'Бонус, баллов',
              helperText: '0 или больше',
            ),
          ),
          if (bonusH > _warnThresholdH)
            const _LargeValueWarning(text: 'Обычно бонус не больше 10.'),
          const SizedBox(height: 16),
          TextField(
            controller: penalty,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp(r'[0-9,\.]')),
            ],
            onChanged: onPenaltyChanged,
            decoration: const InputDecoration(
              labelText: 'Штраф, баллов',
              helperText: '0 или больше',
            ),
          ),
          if (penaltyH > _warnThresholdH)
            const _LargeValueWarning(text: 'Обычно штраф не больше 10.'),
        ],
      ),
    );
  }
}

class _LargeValueWarning extends StatelessWidget {
  const _LargeValueWarning({required this.text});

  final String text;

  void _show(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        content: Text(text),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Понятно'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Row(
        children: [
          IconButton(
            onPressed: () => _show(context),
            icon: Icon(
              Icons.warning_amber_rounded,
              size: 20,
              color: theme.colorScheme.error,
            ),
            tooltip: 'Проверьте значение',
            visualDensity: VisualDensity.compact,
            padding: EdgeInsets.zero,
            constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          ),
        ],
      ),
    );
  }
}

class _ResultCard extends StatelessWidget {
  const _ResultCard({required this.rating, required this.hasNb});

  final RatingBreakdown? rating;
  final bool hasNb;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final value = rating;

    return _SectionCard(
      title: 'Расчёт',
      child: value == null || !value.hasData
          ? Text(
              'Добавьте оценки, чтобы увидеть расчёт.',
              style: theme.textTheme.bodyMedium?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            )
          : Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _ResultRow(
                  label: 'Обычные',
                  value: value.avgRegularH == null
                      ? '—'
                      : formatHundredths(value.avgRegularH!),
                ),
                _ResultRow(
                  label: 'Итоговые',
                  value: value.avgFinalH == null
                      ? '—'
                      : formatHundredths(value.avgFinalH!),
                ),
                _ResultRow(
                  label: 'Среднее 5',
                  value: value.base5H == null
                      ? '—'
                      : formatHundredths(value.base5H!),
                ),
                _ResultRow(
                  label: 'Среднее 100',
                  value: value.base100?.toString() ?? '—',
                ),
                _ResultRow(
                  label: 'Зачёт',
                  value: value.credit?.toString() ?? '—',
                ),
                _ResultRow(
                  label: 'Рейтинг',
                  value: value.rating100H == null
                      ? '—'
                      : formatHundredths(value.rating100H!),
                ),
                _ResultRow(
                  label: 'Бонус',
                  value: '+${formatHundredths(value.bonusH)}',
                ),
                _ResultRow(
                  label: 'Штраф',
                  value: '−${formatHundredths(value.penaltyH)}',
                ),
                const Divider(height: 24),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Expanded(
                      child: Text('Итог', style: theme.textTheme.titleMedium),
                    ),
                    Text(
                      formatHundredths(value.final100H!),
                      style: theme.textTheme.headlineMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: theme.colorScheme.primary,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                    const SizedBox(width: 8),
                    Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Text(
                        'из 100 · ${value.level5}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                    ),
                  ],
                ),
                if (hasNb) ...[
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Icon(
                        Icons.warning_amber_rounded,
                        size: 18,
                        color: theme.colorScheme.error,
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text(
                          'Есть Нб: итог предварительный, в зачётку ставить '
                          'нельзя.',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: theme.colorScheme.error,
                          ),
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

class _PreviousSemestersCard extends StatelessWidget {
  const _PreviousSemestersCard({
    required this.semesters,
    required this.overallH,
    required this.onAdd,
    required this.onEdit,
    required this.onDelete,
  });

  final List<Semester> semesters;
  final int? overallH;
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
      child: Column(
        children: [
          if (semesters.isEmpty)
            Align(
              alignment: Alignment.centerLeft,
              child: Text(
                'Добавьте прошлые семестры, чтобы видеть общий рейтинг.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            )
          else
            for (final semester in semesters)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(semester.name),
                subtitle: Text(
                  semester.previousFinalH == null
                      ? 'Итог не указан'
                      : 'Итог: ${formatHundredths(semester.previousFinalH!)}',
                ),
                onTap: () => onEdit(semester),
                trailing: IconButton(
                  onPressed: () => onDelete(semester),
                  icon: const Icon(Icons.delete_outline),
                  tooltip: 'Удалить семестр',
                ),
              ),
          if (overallH != null) ...[
            const Divider(height: 20),
            Row(
              children: [
                Expanded(
                  child: Text(
                    'Общий рейтинг',
                    style: theme.textTheme.titleMedium,
                  ),
                ),
                Text(
                  formatHundredths(overallH!),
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
  const _SectionCard({required this.title, required this.child, this.trailing});

  final String title;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    title,
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                ),
                ?trailing,
              ],
            ),
            const SizedBox(height: 12),
            child,
          ],
        ),
      ),
    );
  }
}

class _ResultRow extends StatelessWidget {
  const _ResultRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        children: [
          Expanded(
            child: Text(
              label,
              style: theme.textTheme.bodyMedium?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          ),
          Text(
            value,
            style: theme.textTheme.bodyLarge?.copyWith(
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ),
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
  late final TextEditingController _name = TextEditingController(
    text: widget.name ?? '',
  );
  late final TextEditingController _final = TextEditingController(
    text: widget.finalH == null ? '' : formatHundredths(widget.finalH!),
  );
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _final.dispose();
    super.dispose();
  }

  void _submit() {
    final name = _name.text.trim();
    final finalH = parseHundredths(_final.text);
    if (name.isEmpty) {
      setState(() => _error = 'Введите название семестра');
      return;
    }
    if (finalH == null || finalH < 0 || finalH > 10000) {
      setState(() => _error = 'Введите итог от 0 до 100');
      return;
    }
    Navigator.pop(context, _PreviousDraft(name: name, finalH: finalH));
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.name == null ? 'Прошлый семестр' : 'Изменить семестр'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          TextField(
            controller: _name,
            autofocus: widget.name == null,
            decoration: const InputDecoration(
              labelText: 'Название',
              hintText: '2025/2026, 1 семестр',
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _final,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp(r'[0-9,\.]')),
            ],
            decoration: const InputDecoration(labelText: 'Итог, 100 баллов'),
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
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Отменить'),
        ),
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
        TextButton(
          onPressed: () => Navigator.pop(context),
          child: const Text('Отменить'),
        ),
        FilledButton(
          onPressed: () {
            Navigator.pop(
              context,
              widget.student.copyWith(
                name: _name.text.trim(),
                journalNumber: _journal.text.trim(),
                groupId: _groupId,
                clearGroupId: _groupId == null,
                group: _groupId == null ? '' : null,
                faculty: _groupId == null ? '' : null,
              ),
            );
          },
          child: const Text('Сохранить'),
        ),
      ],
    );
  }
}
