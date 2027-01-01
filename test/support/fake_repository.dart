import 'dart:convert';

import 'package:student_rating/data/app_database.dart';
import 'package:student_rating/data/repository.dart';
import 'package:student_rating/models/faculty.dart';
import 'package:student_rating/models/student.dart';

/// Репозиторий в памяти для виджет-тестов (без SQLite).
class FakeRepository extends Repository {
  FakeRepository() : super(AppDatabase.instance);

  final List<Student> _students = [];
  final List<StudyGroup> _groups = [];
  final List<Faculty> _faculties = [...defaultFaculties];
  final Map<int, List<Semester>> _semesters = {};
  final Map<String, int> _settings = {};
  int _nextStudentId = 1;
  int _nextGroupId = 1;
  int _nextSemesterId = 1;

  Iterable<String> get _usedFacultyNames => [
    for (final group in _groups) group.faculty,
    for (final student in _students) student.faculty,
  ];

  @override
  Future<List<Faculty>> listFaculties() async => [..._faculties];

  @override
  Future<void> saveFaculty(Faculty faculty, {Faculty? previous}) async {
    final index = _faculties.indexWhere((f) => f.name == previous?.name);
    if (index < 0) {
      _faculties.add(faculty);
    } else {
      _faculties[index] = faculty;
    }
    if (previous == null) return;
    for (var i = 0; i < _groups.length; i++) {
      if (previous.matches(_groups[i].faculty)) {
        _groups[i] = _groups[i].copyWith(faculty: faculty.name);
      }
    }
    for (var i = 0; i < _students.length; i++) {
      if (previous.matches(_students[i].faculty)) {
        _students[i] = _students[i].copyWith(faculty: faculty.name);
      }
    }
  }

  @override
  Future<bool> deleteFaculty(Faculty faculty) async {
    if (_usedFacultyNames.any(faculty.matches)) return false;
    _faculties.removeWhere((f) => f.name == faculty.name);
    return true;
  }

  @override
  Future<List<StudyGroup>> listGroups() async => [..._groups];

  @override
  Future<StudyGroup?> getGroup(int id) async {
    for (final group in _groups) {
      if (group.id == id) return group;
    }
    return null;
  }

  @override
  Future<StudyGroup> createGroup({
    String faculty = '',
    int course = 1,
    String number = '',
    String year = '',
  }) async {
    final group = StudyGroup(
      id: _nextGroupId++,
      faculty: faculty,
      course: course,
      number: number,
      year: year,
    );
    _groups.add(group);
    return group;
  }

  @override
  Future<void> updateGroup(StudyGroup group) async {
    final index = _groups.indexWhere((item) => item.id == group.id);
    if (index >= 0) _groups[index] = group;
    for (var i = 0; i < _students.length; i++) {
      if (_students[i].groupId == group.id) {
        _students[i] = _students[i].copyWith(
          group: group.number,
          faculty: group.faculty,
        );
      }
    }
  }

  @override
  Future<void> deleteGroup(int id) async {
    _groups.removeWhere((group) => group.id == id);
    for (var i = 0; i < _students.length; i++) {
      if (_students[i].groupId == id) {
        _students[i] = _students[i].copyWith(
          group: '',
          faculty: '',
          clearGroupId: true,
        );
      }
    }
  }

  @override
  Future<int> countStudentsInGroup(int groupId) async =>
      _students.where((student) => student.groupId == groupId).length;

  @override
  Future<List<Student>> listStudents() async => [..._students];

  @override
  Future<List<Student>> listStudentsByGroup(int groupId) async =>
      _students.where((student) => student.groupId == groupId).toList();

  @override
  Future<List<Student>> listStudentsWithoutGroup() async =>
      _students.where((student) => student.groupId == null).toList();

  @override
  Future<Student?> getStudent(int id) async {
    for (final student in _students) {
      if (student.id == id) return student;
    }
    return null;
  }

  @override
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
    final student = Student(
      id: _nextStudentId++,
      name: name,
      journalNumber: journalNumber,
      group: groupName,
      faculty: facultyName,
      groupId: groupId,
    );
    _students.add(student);
    _semesters[student.id!] = [
      Semester(
        id: _nextSemesterId++,
        studentId: student.id,
        name: 'Текущий семестр',
      ),
    ];
    return student;
  }

  @override
  Future<void> updateStudent(Student student) async {
    final index = _students.indexWhere((item) => item.id == student.id);
    if (index < 0) return;
    var updated = student;
    if (student.groupId != null) {
      final group = await getGroup(student.groupId!);
      if (group != null) {
        updated = student.copyWith(group: group.number, faculty: group.faculty);
      }
    }
    _students[index] = updated;
  }

  @override
  Future<void> deleteStudent(int id) async {
    _students.removeWhere((student) => student.id == id);
    _semesters.remove(id);
  }

  @override
  Future<List<Semester>> semesters(int studentId) async =>
      [...?_semesters[studentId]]..sort((a, b) {
        if (a.isCurrent == b.isCurrent) return a.id!.compareTo(b.id!);
        return a.isCurrent ? -1 : 1;
      });

  @override
  Future<Semester?> currentSemester(int studentId) async {
    for (final semester in _semesters[studentId] ?? const <Semester>[]) {
      if (semester.isCurrent) return semester;
    }
    return null;
  }

  @override
  Future<Semester> saveCurrentSemester(Semester semester) async {
    final studentId = semester.studentId!;
    final list = _semesters.putIfAbsent(studentId, () => []);
    if (semester.id == null) {
      final saved = semester.copyWith(id: _nextSemesterId++);
      list.add(saved);
      return saved;
    }
    final index = list.indexWhere((item) => item.id == semester.id);
    if (index >= 0) list[index] = semester;
    return semester;
  }

  @override
  Future<Semester> addPreviousSemester(
    int studentId,
    String name,
    int finalH,
  ) async {
    final semester = Semester(
      id: _nextSemesterId++,
      studentId: studentId,
      name: name,
      isCurrent: false,
      previousFinalH: finalH,
    );
    _semesters.putIfAbsent(studentId, () => []).add(semester);
    return semester;
  }

  @override
  Future<void> renameSemester(int id, String name) async {
    for (final list in _semesters.values) {
      final index = list.indexWhere((item) => item.id == id);
      if (index >= 0) list[index] = list[index].copyWith(name: name);
    }
  }

  @override
  Future<void> updatePreviousSemesterFinal(int id, int finalH) async {
    for (final list in _semesters.values) {
      final index = list.indexWhere((item) => item.id == id);
      if (index >= 0) {
        list[index] = list[index].copyWith(previousFinalH: finalH);
      }
    }
  }

  @override
  Future<void> deleteSemester(int id) async {
    for (final list in _semesters.values) {
      list.removeWhere((item) => item.id == id);
    }
  }

  @override
  Future<int> getSettingInt(String key, int fallback) async =>
      _settings[key] ?? fallback;

  @override
  Future<void> setSettingInt(String key, int value) async {
    _settings[key] = value;
  }

  @override
  Future<void> clearAll() async {
    _students.clear();
    _groups.clear();
    _faculties
      ..clear()
      ..addAll(defaultFaculties);
    _semesters.clear();
    _settings.clear();
  }

  @override
  Future<Map<String, Object?>> exportData() async => {
    'app': 'student_rating',
    'version': 2,
    'groups': [
      for (final group in _groups) {'id': group.id, ...group.toMap()},
    ],
    'students': [for (final student in _students) student.toMap()],
    'semesters': [
      for (final list in _semesters.values)
        for (final semester in list) semester.toMap(),
    ],
    'settings': [
      {
        'key': 'faculties',
        'value': jsonEncode({for (final f in _faculties) f.name: f.shortName}),
      },
      for (final entry in _settings.entries)
        {'key': entry.key, 'value': '${entry.value}'},
    ],
  };
}
