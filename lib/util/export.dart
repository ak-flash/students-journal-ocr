import 'dart:io';

import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import '../data/student_stats.dart';
import '../models/student.dart';
import 'format.dart';

/// Ячейка CSV: экранирование `;`, кавычек и переводов строк.
String csvCell(String value) {
  if (value.contains(';') || value.contains('"') || value.contains('\n')) {
    return '"${value.replaceAll('"', '""')}"';
  }
  return value;
}

/// Безопасное имя файла из названия группы.
String safeFileName(String value, {String fallback = 'group'}) {
  final cleaned = value
      .trim()
      .replaceAll(RegExp(r'[\\/:*?"<>|\s]+'), '_')
      .replaceAll(RegExp(r'^_+|_+$'), '');
  return cleaned.isEmpty ? fallback : cleaned;
}

/// Сводная таблица по студентам (CSV).
String buildSummaryCsv(List<StudentStats> rows) {
  final buffer = StringBuffer();
  buffer.writeln(
    'ФИО;Номер в журнале;Группа;Факультет;Обычные;Итоговые;Среднее 5;'
    'Среднее 100;Зачёт;Рейтинг;Бонус;Штраф;Итог;Средний;Есть Нб;Заполнено',
  );
  for (final row in rows) {
    final r = row.rating;
    buffer.writeln(
      [
        csvCell(row.student.name),
        csvCell(row.student.journalNumber),
        csvCell(row.student.group),
        csvCell(row.student.faculty),
        r?.avgRegularH == null ? '' : formatHundredths(r!.avgRegularH!),
        r?.avgFinalH == null ? '' : formatHundredths(r!.avgFinalH!),
        r?.base5H == null ? '' : formatHundredths(r!.base5H!),
        r?.base100?.toString() ?? '',
        r?.credit?.toString() ?? '',
        r?.rating100H == null ? '' : formatHundredths(r!.rating100H!),
        r == null ? '' : formatHundredths(r.bonusH),
        r == null ? '' : formatHundredths(r.penaltyH),
        r?.final100H == null ? '' : formatHundredths(r!.final100H!),
        row.averageH == null ? '' : formatHundredths(row.averageH!),
        row.hasNb ? 'да' : '',
        row.updatedAt == null ? '' : formatDateTime(row.updatedAt!),
      ].join(';'),
    );
  }
  return buffer.toString();
}

/// Список студентов группы (CSV): номер по порядку, ФИО, номер в журнале.
String buildStudentListCsv(List<Student> students) {
  final sorted = [...students]
    ..sort(
      (a, b) =>
          a.displayName.toLowerCase().compareTo(b.displayName.toLowerCase()),
    );
  final buffer = StringBuffer();
  buffer.writeln('№;ФИО;Номер в журнале');
  var index = 1;
  for (final student in sorted) {
    buffer.writeln(
      [index, csvCell(student.name), csvCell(student.journalNumber)].join(';'),
    );
    index++;
  }
  return buffer.toString();
}

Future<void> shareGroupSummaryCsv(StudyGroup group, List<StudentStats> rows) =>
    shareTextFile(
      text: '\uFEFF${buildSummaryCsv(rows)}',
      fileName: 'group_${safeFileName(group.title)}_summary.csv',
      subject: 'Сводка группы ${group.title}',
    );

/// Поделиться текстовым файлом (CSV и т.п.) через системное меню.
Future<void> shareTextFile({
  required String text,
  required String fileName,
  String subject = 'Рейтинг студентов',
}) async {
  final dir = await getTemporaryDirectory();
  final file = File('${dir.path}/$fileName');
  await file.writeAsString(text);
  await SharePlus.instance.share(
    ShareParams(files: [XFile(file.path)], subject: subject),
  );
}
