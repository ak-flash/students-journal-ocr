import 'package:flutter_test/flutter_test.dart';
import 'package:student_rating/data/student_stats.dart';
import 'package:student_rating/models/student.dart';
import 'package:student_rating/util/export.dart';

void main() {
  test('displayName: ФИО, иначе номер в журнале', () {
    expect(
      const Student(name: 'Иванов', journalNumber: '7').displayName,
      'Иванов',
    );
    expect(const Student(journalNumber: '7').displayName, '№ 7');
    expect(const Student().displayName, 'Без имени');
  });

  test('CSV списка студентов группы', () {
    final csv = buildStudentListCsv(const [
      Student(name: 'Петров', journalNumber: '2'),
      Student(journalNumber: '1'),
    ]);
    expect(csv, contains('№;ФИО;Номер в журнале'));
    expect(csv, contains('1;Петров;2'));
    expect(csv, contains('2;;1'));
  });

  test('CSV сводки содержит номер в журнале и Нб', () {
    final csv = buildSummaryCsv(const [
      StudentStats(
        student: Student(name: 'Петров', journalNumber: '12', group: '101'),
        rating: null,
        overallH: null,
        semesterCount: 0,
        hasNb: true,
        updatedAt: null,
      ),
    ]);
    expect(csv, contains('ФИО;Номер в журнале;Группа'));
    expect(csv, contains('Петров;12;101'));
    expect(csv, contains(';да;'));
  });

  test('сортировка студентов по имени', () {
    const rows = [
      StudentStats(
        student: Student(name: 'Бета'),
        rating: null,
        overallH: null,
        semesterCount: 0,
        hasNb: false,
        updatedAt: null,
      ),
      StudentStats(
        student: Student(name: 'Альфа'),
        rating: null,
        overallH: null,
        semesterCount: 0,
        hasNb: false,
        updatedAt: null,
      ),
    ];
    final sorted = sortStudentStats(rows, StudentSort.name);
    expect(sorted.first.student.name, 'Альфа');
  });
}
