import '../calc/rating.dart';
import '../models/student.dart';
import 'repository.dart';

/// Сортировка студентов в списке и сводке.
enum StudentSort { name, finalScore }

/// Рассчитанные данные студента для списка и сводки.
class StudentStats {
  const StudentStats({
    required this.student,
    required this.rating,
    required this.averageH,
    required this.semesterCount,
    required this.hasNb,
    required this.updatedAt,
  });

  final Student student;
  final RatingBreakdown? rating;

  /// Среднее по всем семестрам, включая текущий, без учёта зачёта.
  /// Заполняется, только когда семестров больше одного.
  final int? averageH;
  final int semesterCount;
  final bool hasNb;
  final int? updatedAt;

  int get finalH => rating?.final100H ?? -1;
}

/// Загрузить и рассчитать данные студентов (всех или одной группы).
Future<List<StudentStats>> loadStudentStats(
  Repository repository, {
  int? groupId,
}) async {
  final threshold = await repository.getSettingInt('threshold', 61);
  final students = groupId == null
      ? await repository.listStudents()
      : await repository.listStudentsByGroup(groupId);
  final rows = <StudentStats>[];
  for (final student in students) {
    final id = student.id;
    if (id == null) continue;
    final semesters = await repository.semesters(id);
    Semester? current;
    final previousFinals = <int>[];
    for (final semester in semesters) {
      if (semester.isCurrent) {
        current ??= semester;
      } else if (semester.previousFinalH != null) {
        previousFinals.add(semester.previousFinalH!);
      }
    }
    final rating = current == null
        ? null
        : calculateRating(
            reg2: current.reg2,
            reg3: current.reg3,
            reg4: current.reg4,
            reg5: current.reg5,
            fin2: current.fin2,
            fin3: current.fin3,
            fin4: current.fin4,
            fin5: current.fin5,
            baseOverrideH: current.baseOverrideH,
            previousFinalHs: previousFinals,
            credit: current.credit,
            bonusH: current.bonusH,
            penaltyH: current.penaltyH,
            threshold: threshold,
          );
    final semesterCount =
        previousFinals.length +
        (rating?.avgSemestersH != null && rating?.base100 != null ? 1 : 0);
    rows.add(
      StudentStats(
        student: student,
        rating: rating,
        averageH: semesterCount > 1 ? rating?.avgSemestersH : null,
        semesterCount: semesterCount,
        hasNb: current?.nbOpen ?? false,
        updatedAt: current?.updatedAt,
      ),
    );
  }
  return rows;
}

/// Отсортировать копию списка студентов.
List<StudentStats> sortStudentStats(List<StudentStats> rows, StudentSort sort) {
  final list = [...rows];
  switch (sort) {
    case StudentSort.name:
      list.sort(
        (a, b) => a.student.displayName.toLowerCase().compareTo(
          b.student.displayName.toLowerCase(),
        ),
      );
    case StudentSort.finalScore:
      list.sort((a, b) {
        final byScore = b.finalH.compareTo(a.finalH);
        if (byScore != 0) return byScore;
        return a.student.displayName.toLowerCase().compareTo(
          b.student.displayName.toLowerCase(),
        );
      });
  }
  return list;
}
