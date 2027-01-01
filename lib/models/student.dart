import '../util/format.dart';
import 'faculty.dart';

/// Учебная группа: факультет, курс, номер группы, учебный год.
class StudyGroup {
  const StudyGroup({
    this.id,
    this.faculty = '',
    this.course = 1,
    this.number = '',
    this.year = '',
    this.createdAt,
  });

  final int? id;
  final String faculty;
  final int course;
  final String number;

  /// Учебный год, например «2025/2026». Редактируется вручную.
  final String year;
  final int? createdAt;

  String get title {
    final num = number.trim();
    return num.isEmpty ? 'Без номера' : num;
  }

  /// Например, «сП24-01» для первой группы 3-го курса в 2026/2027 году.
  String? fullName(Iterable<Faculty> faculties) {
    final code = faculties.groupCodeFor(faculty);
    final startYear = parseAcademicYearStart(year);
    if (code == null || startYear == null || course < 1) return null;

    // В журнале номер может включать курс: 301 → 01, 411 → 11.
    var ordinal = number.trim();
    if (ordinal.length == 3 && ordinal.startsWith('$course')) {
      ordinal = ordinal.substring(1);
    }
    if (!RegExp(r'^\d{1,2}$').hasMatch(ordinal)) return null;

    final admissionYear = startYear - course + 1;
    final yy = (admissionYear % 100).toString().padLeft(2, '0');
    return 'с$code$yy-${ordinal.padLeft(2, '0')}';
  }

  String get subtitle => [
    if (faculty.trim().isNotEmpty) faculty.trim(),
    '$course курс',
    if (year.trim().isNotEmpty) year.trim(),
  ].join(' · ');

  StudyGroup copyWith({
    int? id,
    String? faculty,
    int? course,
    String? number,
    String? year,
    int? createdAt,
  }) {
    return StudyGroup(
      id: id ?? this.id,
      faculty: faculty ?? this.faculty,
      course: course ?? this.course,
      number: number ?? this.number,
      year: year ?? this.year,
      createdAt: createdAt ?? this.createdAt,
    );
  }

  Map<String, Object?> toMap() => {
    if (id != null) 'id': id,
    'faculty': faculty,
    'course': course,
    'number': number,
    'year': year,
    'created_at': createdAt ?? DateTime.now().millisecondsSinceEpoch,
  };

  factory StudyGroup.fromMap(Map<String, Object?> map) => StudyGroup(
    id: map['id'] as int?,
    faculty: (map['faculty'] as String?) ?? '',
    course: map['course'] as int? ?? 1,
    number: (map['number'] as String?) ?? '',
    year: (map['year'] as String?) ?? '',
    createdAt: map['created_at'] as int?,
  );
}

/// Студент. ФИО, группа и факультет необязательны.
class Student {
  const Student({
    this.id,
    this.name = '',
    this.journalNumber = '',
    this.group = '',
    this.faculty = '',
    this.groupId,
    this.createdAt,
  });

  final int? id;
  final String name;

  /// Номер в журнале. Можно указать вместо ФИО.
  final String journalNumber;

  /// Название группы (дублирует номер группы для совместимости и экспорта).
  final String group;

  /// Факультет (дублирует факультет группы).
  final String faculty;

  /// Ссылка на учебную группу, если студент добавлен в неё.
  final int? groupId;
  final int? createdAt;

  /// Как показывать студента: ФИО, иначе «№ N» из журнала.
  String get displayName {
    final trimmedName = name.trim();
    if (trimmedName.isNotEmpty) return trimmedName;
    final number = journalNumber.trim();
    if (number.isNotEmpty) return '№ $number';
    return 'Без имени';
  }

  Student copyWith({
    int? id,
    String? name,
    String? journalNumber,
    String? group,
    String? faculty,
    int? groupId,
    bool clearGroupId = false,
    DateTime? createdAt,
  }) {
    return Student(
      id: id ?? this.id,
      name: name ?? this.name,
      journalNumber: journalNumber ?? this.journalNumber,
      group: group ?? this.group,
      faculty: faculty ?? this.faculty,
      groupId: clearGroupId ? null : (groupId ?? this.groupId),
      createdAt: createdAt == null
          ? this.createdAt
          : createdAt.millisecondsSinceEpoch,
    );
  }

  Map<String, Object?> toMap() => {
    if (id != null) 'id': id,
    'name': name,
    'journal_number': journalNumber,
    'group_name': group,
    'faculty': faculty,
    'group_id': groupId,
    'created_at': createdAt ?? DateTime.now().millisecondsSinceEpoch,
  };

  factory Student.fromMap(Map<String, Object?> map) => Student(
    id: map['id'] as int?,
    name: (map['name'] as String?) ?? '',
    journalNumber: (map['journal_number'] as String?) ?? '',
    group: (map['group_name'] as String?) ?? '',
    faculty: (map['faculty'] as String?) ?? '',
    groupId: map['group_id'] as int?,
    createdAt: map['created_at'] as int?,
  );
}

/// Семестр студента.
///
/// Текущий семестр хранит счётчики, среднее, зачёт и бонусы.
/// Прошлый семестр хранит только название и итоговый рейтинг (в сотых).
class Semester {
  const Semester({
    this.id,
    this.studentId,
    this.name = 'Текущий семестр',
    this.isCurrent = true,
    this.reg2 = 0,
    this.reg3 = 0,
    this.reg4 = 0,
    this.reg5 = 0,
    this.fin2 = 0,
    this.fin3 = 0,
    this.fin4 = 0,
    this.fin5 = 0,
    this.baseOverrideH,
    this.credit,
    this.bonusH = 0,
    this.penaltyH = 0,
    this.previousFinalH,
    this.hasNb = false,
    this.updatedAt,
  });

  final int? id;
  final int? studentId;
  final String name;
  final bool isCurrent;
  final int reg2;
  final int reg3;
  final int reg4;
  final int reg5;
  final int fin2;
  final int fin3;
  final int fin4;
  final int fin5;

  /// Ручное среднее по 5-балльной шкале (в сотых), если задано.
  final int? baseOverrideH;

  /// Зачёт по 100-балльной шкале, 0..100.
  final int? credit;

  /// Бонус и штраф в баллах 100-балльной шкалы (в сотых).
  final int bonusH;
  final int penaltyH;

  /// Итог прошлого семестра (в сотых), только для `isCurrent == false`.
  final int? previousFinalH;

  /// Есть незакрытые пропуски (Нб). Пока флаг стоит, итог нельзя ставить
  /// в зачётку: студент сначала должен отработать все Нб.
  final bool hasNb;

  /// Нб ещё не закрыты — итог нельзя ставить в зачётку.
  bool get nbOpen => isCurrent && hasNb;

  /// Когда последний раз редактировали семестр (мс).
  final int? updatedAt;

  Semester copyWith({
    int? id,
    int? studentId,
    String? name,
    bool? isCurrent,
    int? reg2,
    int? reg3,
    int? reg4,
    int? reg5,
    int? fin2,
    int? fin3,
    int? fin4,
    int? fin5,
    int? baseOverrideH,
    bool clearBaseOverride = false,
    int? credit,
    bool clearCredit = false,
    int? bonusH,
    int? penaltyH,
    int? previousFinalH,
    bool? hasNb,
    int? updatedAt,
  }) {
    return Semester(
      id: id ?? this.id,
      studentId: studentId ?? this.studentId,
      name: name ?? this.name,
      isCurrent: isCurrent ?? this.isCurrent,
      reg2: reg2 ?? this.reg2,
      reg3: reg3 ?? this.reg3,
      reg4: reg4 ?? this.reg4,
      reg5: reg5 ?? this.reg5,
      fin2: fin2 ?? this.fin2,
      fin3: fin3 ?? this.fin3,
      fin4: fin4 ?? this.fin4,
      fin5: fin5 ?? this.fin5,
      baseOverrideH: clearBaseOverride
          ? null
          : (baseOverrideH ?? this.baseOverrideH),
      credit: clearCredit ? null : (credit ?? this.credit),
      bonusH: bonusH ?? this.bonusH,
      penaltyH: penaltyH ?? this.penaltyH,
      previousFinalH: previousFinalH ?? this.previousFinalH,
      hasNb: hasNb ?? this.hasNb,
      updatedAt: updatedAt ?? this.updatedAt,
    );
  }

  Map<String, Object?> toMap() => {
    if (id != null) 'id': id,
    'student_id': studentId,
    'name': name,
    'is_current': isCurrent ? 1 : 0,
    'reg2': reg2,
    'reg3': reg3,
    'reg4': reg4,
    'reg5': reg5,
    'fin2': fin2,
    'fin3': fin3,
    'fin4': fin4,
    'fin5': fin5,
    'base_override_h': baseOverrideH,
    'credit': credit,
    'bonus_h': bonusH,
    'penalty_h': penaltyH,
    'final_h': previousFinalH,
    'has_nb': hasNb ? 1 : 0,
    'updated_at': updatedAt,
  };

  factory Semester.fromMap(Map<String, Object?> map) => Semester(
    id: map['id'] as int?,
    studentId: map['student_id'] as int?,
    name: (map['name'] as String?) ?? '',
    isCurrent: (map['is_current'] as int? ?? 1) == 1,
    reg2: map['reg2'] as int? ?? 0,
    reg3: map['reg3'] as int? ?? 0,
    reg4: map['reg4'] as int? ?? 0,
    reg5: map['reg5'] as int? ?? 0,
    fin2: map['fin2'] as int? ?? 0,
    fin3: map['fin3'] as int? ?? 0,
    fin4: map['fin4'] as int? ?? 0,
    fin5: map['fin5'] as int? ?? 0,
    baseOverrideH: map['base_override_h'] as int?,
    credit: map['credit'] as int?,
    bonusH: map['bonus_h'] as int? ?? 0,
    penaltyH: map['penalty_h'] as int? ?? 0,
    previousFinalH: map['final_h'] as int?,
    hasNb: (map['has_nb'] as int? ?? 0) == 1,
    updatedAt: map['updated_at'] as int?,
  );
}
