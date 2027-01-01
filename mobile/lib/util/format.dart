/// Форматирование и разбор чисел в сотых долях.
///
/// Внутри приложения все средние, рейтинги, бонусы и штрафы хранятся
/// целыми числами в сотых: 4,67 -> 467, 82,00 -> 8200.
library;

/// Округлить дробь `numerator / denominator` до целого половину вверх.
int roundDivHalfUp(int numerator, int denominator) {
  assert(denominator > 0);
  return (numerator * 2 + denominator) ~/ (2 * denominator);
}

/// Округлить дробь `numerator / denominator` до целого вверх.
int ceilDiv(int numerator, int denominator) {
  assert(denominator > 0);
  return (numerator + denominator - 1) ~/ denominator;
}

/// Разобрать число с запятой или точкой в сотые.
///
/// Возвращает `null`, если строка пустая или не является числом.
int? parseHundredths(String raw) {
  final text = raw.trim().replaceAll(',', '.').replaceAll(' ', '');
  if (text.isEmpty) return null;
  if (!RegExp(r'^\d+(\.\d*)?$').hasMatch(text)) return null;

  final parts = text.split('.');
  final whole = int.parse(parts[0]);
  var fraction = parts.length > 1 ? parts[1] : '';
  if (fraction.length > 2) {
    // Третий знак округляем половину вверх.
    final rest = int.parse(fraction.substring(2));
    fraction = fraction.substring(0, 2);
    var hundredths = whole * 100 + int.parse(fraction.padRight(2, '0'));
    if (rest >= 5) hundredths += 1;
    return hundredths;
  }
  return whole * 100 + int.parse(fraction.padRight(2, '0'));
}

/// Строка с сотыми: 467 -> "4,67", 8200 -> "82,00".
String formatHundredths(int hundredths) {
  final sign = hundredths < 0 ? '−' : '';
  final abs = hundredths.abs();
  final whole = abs ~/ 100;
  final frac = (abs % 100).toString().padLeft(2, '0');
  return '$sign$whole,$frac';
}

/// Строка с сотыми без ведущих нулей, но всегда с двумя знаками:
/// 500 -> "5,00", 1050 -> "10,50".
String formatHundredthsShort(int hundredths) => formatHundredths(hundredths);

/// Дата и время из миллисекунд эпохи: "30.12.2026, 14:05".
String formatDateTime(int millis) {
  final dt = DateTime.fromMillisecondsSinceEpoch(millis);
  String two(int v) => v.toString().padLeft(2, '0');
  return '${two(dt.day)}.${two(dt.month)}.${dt.year}, '
      '${two(dt.hour)}:${two(dt.minute)}';
}

/// Год начала учебного года: «2026/2027» → 2026.
int? parseAcademicYearStart(String value) {
  final match = RegExp(r'^\d{4}\b').firstMatch(value.trim());
  return match == null ? null : int.parse(match[0]!);
}

/// Текущий учебный год: "2025/2026" (с сентября начинается новый).
String currentAcademicYear([DateTime? now]) {
  final date = now ?? DateTime.now();
  final start = date.month >= 9 ? date.year : date.year - 1;
  return '$start/${start + 1}';
}
