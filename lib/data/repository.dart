import 'dart:convert';

import 'package:sqflite/sqflite.dart';

import '../models/faculty.dart';
import '../models/student.dart';
import 'app_database.dart';

/// Доступ к локальным данным: студенты, семестры, настройки, бэкап.
class Repository {
  Repository(this._appDatabase);

  final AppDatabase _appDatabase;

  Future<Database> get _db => _appDatabase.database;

  // ---------- Факультеты ----------

  // Справочник входит в резервную копию вместе с остальными настройками.
  static const _facultiesKey = 'faculties';

  List<Faculty> _decodeFaculties(String? value) {
    if (value == null) return [...defaultFaculties];
    final names = jsonDecode(value) as Map<String, dynamic>;
    final result = <Faculty>[];
    for (final entry in names.entries) {
      final faculty = Faculty(entry.key.trim(), (entry.value as String).trim());
      final error = result.validateFaculty(faculty);
      if (error != null) throw FormatException(error);
      result.add(faculty);
    }
    return result;
  }

  Future<List<Faculty>> _storedFaculties(DatabaseExecutor db) async =>
      _decodeFaculties(await _setting(db, _facultiesKey));

  Future<List<String>> _usedFacultyNames(DatabaseExecutor db) async {
    final rows = await db.rawQuery(
      'SELECT faculty FROM study_groups UNION SELECT faculty FROM students',
    );
    return [for (final row in rows) row['faculty'] as String];
  }

  Future<List<Faculty>> listFaculties() async => _storedFaculties(await _db);

  Future<void> _writeFaculties(DatabaseExecutor db, List<Faculty> faculties) =>
      _setSetting(
        db,
        _facultiesKey,
        jsonEncode({
          for (final faculty in faculties) faculty.name: faculty.shortName,
        }),
      );

  Future<void> saveFaculty(Faculty value, {Faculty? previous}) async {
    final faculty = Faculty(value.name.trim(), value.shortName.trim());
    final db = await _db;
    await db.transaction((txn) async {
      final faculties = await _storedFaculties(txn);
      final error = faculties.validateFaculty(faculty, previous: previous);
      if (error != null) throw ArgumentError(error);
      final index = faculties.indexWhere((f) => f.name == previous?.name);
      if (index < 0) {
        faculties.add(faculty);
      } else {
        faculties[index] = faculty;
      }
      await _writeFaculties(txn, faculties);

      // Обновляем обе копии названия, включая старые варианты в другом регистре.
      if (previous == null) return;
      final used = await _usedFacultyNames(txn);
      for (final name in used.where(previous.matches)) {
        if (name == faculty.name) continue;
        for (final table in ['study_groups', 'students']) {
          await txn.update(
            table,
            {'faculty': faculty.name},
            where: 'faculty = ?',
            whereArgs: [name],
          );
        }
      }
    });
  }

  /// Возвращает false, если факультет указан у группы или студента.
  Future<bool> deleteFaculty(Faculty faculty) async {
    final db = await _db;
    return db.transaction((txn) async {
      if ((await _usedFacultyNames(txn)).any(faculty.matches)) return false;
      final faculties = await _storedFaculties(txn);
      faculties.removeWhere((f) => f.name == faculty.name);
      await _writeFaculties(txn, faculties);
      return true;
    });
  }

  // ---------- Группы ----------

  Future<List<StudyGroup>> listGroups() async {
    final db = await _db;
    final rows = await db.query(
      'study_groups',
      orderBy: 'year COLLATE NOCASE, course, number COLLATE NOCASE, id',
    );
    return rows.map(StudyGroup.fromMap).toList(growable: false);
  }

  Future<StudyGroup?> getGroup(int id) async {
    final db = await _db;
    final rows = await db.query(
      'study_groups',
      where: 'id = ?',
      whereArgs: [id],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return StudyGroup.fromMap(rows.first);
  }

  Future<StudyGroup> createGroup({
    String faculty = '',
    int course = 1,
    String number = '',
    String year = '',
  }) async {
    final db = await _db;
    final id = await db.insert('study_groups', {
      'faculty': faculty,
      'course': course,
      'number': number,
      'year': year,
      'created_at': DateTime.now().millisecondsSinceEpoch,
    });
    return StudyGroup(
      id: id,
      faculty: faculty,
      course: course,
      number: number,
      year: year,
    );
  }

  Future<void> updateGroup(StudyGroup group) async {
    final id = group.id;
    if (id == null) return;
    final db = await _db;
    await db.update(
      'study_groups',
      group.toMap()..remove('id'),
      where: 'id = ?',
      whereArgs: [id],
    );
    // Обновляем денормализованные названия у студентов этой группы.
    await db.update(
      'students',
      {'group_name': group.number, 'faculty': group.faculty},
      where: 'group_id = ?',
      whereArgs: [id],
    );
  }

  Future<void> deleteGroup(int id) async {
    final db = await _db;
    await db.transaction((txn) async {
      // Студенты остаются, но без группы.
      await txn.update(
        'students',
        {'group_id': null, 'group_name': '', 'faculty': ''},
        where: 'group_id = ?',
        whereArgs: [id],
      );
      await txn.delete('study_groups', where: 'id = ?', whereArgs: [id]);
    });
  }

  Future<int> countStudentsInGroup(int groupId) async {
    final db = await _db;
    final result = await db.rawQuery(
      'SELECT COUNT(*) AS c FROM students WHERE group_id = ?',
      [groupId],
    );
    return (result.first['c'] as int?) ?? 0;
  }

  // ---------- Студенты ----------

  /// Сортировка: сначала по ФИО, для пустых имён — по номеру в журнале.
  static const _studentOrder =
      "(CASE WHEN TRIM(name) = '' THEN journal_number ELSE name END) "
      'COLLATE NOCASE, id';

  Future<List<Student>> listStudents() async {
    final db = await _db;
    final rows = await db.query('students', orderBy: _studentOrder);
    return rows.map(Student.fromMap).toList(growable: false);
  }

  Future<List<Student>> listStudentsByGroup(int groupId) async {
    final db = await _db;
    final rows = await db.query(
      'students',
      where: 'group_id = ?',
      whereArgs: [groupId],
      orderBy: _studentOrder,
    );
    return rows.map(Student.fromMap).toList(growable: false);
  }

  /// Студенты без группы (старые записи, добавленные до появления групп).
  Future<List<Student>> listStudentsWithoutGroup() async {
    final db = await _db;
    final rows = await db.query(
      'students',
      where: 'group_id IS NULL',
      orderBy: _studentOrder,
    );
    return rows.map(Student.fromMap).toList(growable: false);
  }

  Future<Student?> getStudent(int id) async {
    final db = await _db;
    final rows = await db.query(
      'students',
      where: 'id = ?',
      whereArgs: [id],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return Student.fromMap(rows.first);
  }

  Future<Student> createStudent({
    String name = '',
    String journalNumber = '',
    String group = '',
    String faculty = '',
    int? groupId,
  }) async {
    var groupName = group;
    var facultyName = faculty;
    if (groupId != null) {
      final studyGroup = await getGroup(groupId);
      if (studyGroup != null) {
        groupName = studyGroup.number;
        facultyName = studyGroup.faculty;
      }
    }
    final db = await _db;
    final id = await db.insert('students', {
      'name': name,
      'journal_number': journalNumber,
      'group_name': groupName,
      'faculty': facultyName,
      'group_id': groupId,
      'created_at': DateTime.now().millisecondsSinceEpoch,
    });
    await db.insert('semesters', {
      'student_id': id,
      'name': 'Текущий семестр',
      'is_current': 1,
    });
    return Student(
      id: id,
      name: name,
      journalNumber: journalNumber,
      group: groupName,
      faculty: facultyName,
      groupId: groupId,
    );
  }

  Future<void> updateStudent(Student student) async {
    final id = student.id;
    if (id == null) return;
    var updated = student;
    if (student.groupId != null) {
      final studyGroup = await getGroup(student.groupId!);
      if (studyGroup != null) {
        updated = student.copyWith(
          group: studyGroup.number,
          faculty: studyGroup.faculty,
        );
      }
    }
    final db = await _db;
    await db.update(
      'students',
      updated.toMap()..remove('id'),
      where: 'id = ?',
      whereArgs: [id],
    );
  }

  Future<void> deleteStudent(int id) async {
    final db = await _db;
    await db.delete('students', where: 'id = ?', whereArgs: [id]);
  }

  // ---------- Семестры ----------

  Future<List<Semester>> semesters(int studentId) async {
    final db = await _db;
    final rows = await db.query(
      'semesters',
      where: 'student_id = ?',
      whereArgs: [studentId],
      orderBy: 'is_current DESC, id ASC',
    );
    return rows.map(Semester.fromMap).toList(growable: false);
  }

  Future<Semester?> currentSemester(int studentId) async {
    final db = await _db;
    final rows = await db.query(
      'semesters',
      where: 'student_id = ? AND is_current = 1',
      whereArgs: [studentId],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return Semester.fromMap(rows.first);
  }

  Future<Semester> saveCurrentSemester(Semester semester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    final stamped = semester.copyWith(updatedAt: now);
    final id = stamped.id;
    if (id == null) {
      final db = await _db;
      final newId = await db.insert('semesters', stamped.toMap());
      return stamped.copyWith(id: newId);
    }
    final db = await _db;
    await db.update(
      'semesters',
      stamped.toMap()..remove('id'),
      where: 'id = ?',
      whereArgs: [id],
    );
    return stamped;
  }

  Future<Semester> addPreviousSemester(
    int studentId,
    String name,
    int finalH,
  ) async {
    final db = await _db;
    final id = await db.insert('semesters', {
      'student_id': studentId,
      'name': name,
      'is_current': 0,
      'final_h': finalH,
    });
    return Semester(
      id: id,
      studentId: studentId,
      name: name,
      isCurrent: false,
      previousFinalH: finalH,
    );
  }

  Future<void> renameSemester(int id, String name) async {
    final db = await _db;
    await db.update(
      'semesters',
      {'name': name},
      where: 'id = ?',
      whereArgs: [id],
    );
  }

  Future<void> updatePreviousSemesterFinal(int id, int finalH) async {
    final db = await _db;
    await db.update(
      'semesters',
      {'final_h': finalH},
      where: 'id = ?',
      whereArgs: [id],
    );
  }

  Future<void> deleteSemester(int id) async {
    final db = await _db;
    await db.delete('semesters', where: 'id = ?', whereArgs: [id]);
  }

  // ---------- Настройки ----------

  Future<String?> _setting(DatabaseExecutor db, String key) async {
    final rows = await db.query(
      'settings',
      where: 'key = ?',
      whereArgs: [key],
      limit: 1,
    );
    return rows.firstOrNull?['value'] as String?;
  }

  Future<void> _setSetting(
    DatabaseExecutor db,
    String key,
    String value,
  ) async {
    await db.insert('settings', {
      'key': key,
      'value': value,
    }, conflictAlgorithm: ConflictAlgorithm.replace);
  }

  Future<int> getSettingInt(String key, int fallback) async =>
      int.tryParse(await _setting(await _db, key) ?? '') ?? fallback;

  Future<void> setSettingInt(String key, int value) async =>
      _setSetting(await _db, key, '$value');

  // ---------- Бэкап ----------

  Future<Map<String, Object?>> exportData() async {
    final db = await _db;
    final students = await db.query('students', orderBy: 'id');
    final semesters = await db.query('semesters', orderBy: 'id');
    final settings = await db.query('settings');
    final groups = await db.query('study_groups', orderBy: 'id');
    return {
      'app': 'student_rating',
      'version': 2,
      'exported_at': DateTime.now().toIso8601String(),
      'groups': groups,
      'students': students,
      'semesters': semesters,
      'settings': settings,
    };
  }

  Future<void> importData(Map<String, Object?> data) async {
    final groups = (data['groups'] as List?) ?? const [];
    final students = (data['students'] as List?) ?? const [];
    final semesters = (data['semesters'] as List?) ?? const [];
    final settings = (data['settings'] as List?) ?? const [];

    final db = await _db;
    await db.transaction((txn) async {
      await txn.delete('semesters');
      await txn.delete('students');
      await txn.delete('study_groups');
      await txn.delete('settings');

      // Восстанавливаем связи: старый id -> новый id.
      final oldGroups = <int, int>{};
      for (final raw in groups) {
        if (raw is! Map) continue;
        final map = Map<String, Object?>.from(raw);
        final oldId = map['id'] as int?;
        map.remove('id');
        final newId = await txn.insert('study_groups', map);
        if (oldId != null) oldGroups[oldId] = newId;
      }

      final oldStudents = <int, int>{};
      for (final raw in students) {
        if (raw is! Map) continue;
        final map = Map<String, Object?>.from(raw);
        final oldId = map['id'] as int?;
        map.remove('id');
        final oldGroupId = map['group_id'] as int?;
        if (oldGroupId != null && oldGroups.containsKey(oldGroupId)) {
          map['group_id'] = oldGroups[oldGroupId];
        } else {
          map['group_id'] = null;
        }
        final newId = await txn.insert('students', map);
        if (oldId != null) oldStudents[oldId] = newId;
      }

      for (final raw in semesters) {
        if (raw is! Map) continue;
        final map = Map<String, Object?>.from(raw);
        final oldStudentId = map['student_id'] as int?;
        map.remove('id');
        if (oldStudentId != null && oldStudents.containsKey(oldStudentId)) {
          map['student_id'] = oldStudents[oldStudentId];
        }
        await txn.insert('semesters', map);
      }

      for (final raw in settings) {
        if (raw is! Map) continue;
        final map = Map<String, Object?>.from(raw);
        // Устаревшие лимиты бонусов/штрафов больше не используются.
        final key = map['key'];
        if (key == 'bonus_limit_h' || key == 'penalty_limit_h') continue;
        if (key == _facultiesKey) _decodeFaculties(map['value'] as String);
        await txn.insert('settings', map);
      }
    });
  }

  Future<void> clearAll() async {
    final db = await _db;
    await db.transaction((txn) async {
      await txn.delete('semesters');
      await txn.delete('students');
      await txn.delete('study_groups');
      await txn.delete('settings');
    });
  }
}
