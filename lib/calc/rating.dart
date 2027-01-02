import '../util/format.dart';
import 'scale.dart';

/// Состояние зачёта.
enum CreditState { empty, failed, passed }

/// Границы оценок по таблице 1. Порог сдачи зачёта настраивается отдельно.
const gradeRanges = [
  (grade: 3, min: 61, max: 75),
  (grade: 4, min: 76, max: 90),
  (grade: 5, min: 91, max: 100),
];

/// Подробный расчёт студента за семестр.
///
/// Значения с суффиксом H хранятся в сотых: 4,33 -> 433, 82,00 -> 8200.
class RatingBreakdown {
  const RatingBreakdown({
    required this.avgRegularH,
    required this.avgFinalH,
    required this.base5H,
    required this.snappedBase5H,
    required this.base100,
    required this.semesterTotalH,
    required this.semesterTotalLimited,
    required this.avgSemestersH,
    required this.semesterCount,
    required this.credit,
    required this.creditState,
    required this.threshold,
    required this.rating100H,
    required this.bonusH,
    required this.penaltyH,
    required this.final100H,
    required this.hasFailedFinal,
  });

  final int? avgRegularH;
  final int? avgFinalH;
  final int? base5H;
  final int? snappedBase5H;
  final int? base100;

  /// Балл текущего семестра после бонуса и штрафа, до учёта зачёта.
  final int? semesterTotalH;

  /// Пришлось ограничить сумму баллов диапазоном от 0 до 100.
  final bool semesterTotalLimited;

  /// Среднее итогов текущего и прошлых семестров.
  final int? avgSemestersH;

  /// Сколько семестров учтено в среднем (включая текущий).
  final int semesterCount;
  final int? credit;
  final CreditState creditState;
  final int threshold;
  final int? rating100H;
  final int bonusH;
  final int penaltyH;
  final int? final100H;

  /// Есть ли среди итоговых оценок двойки.
  final bool hasFailedFinal;

  bool get hasRegular => avgRegularH != null;
  bool get hasFinal => avgFinalH != null;
  bool get hasAnyGrade => hasRegular || hasFinal;
  bool get hasAdjustments => bonusH != 0 || penaltyH != 0;
  bool get hasData => final100H != null;

  int? get _grade {
    final value = final100H;
    if (value == null) return null;
    for (final range in gradeRanges.reversed) {
      if (value >= range.min * 100) return range.grade;
    }
    return 2;
  }

  /// Оценка по 5-балльной шкале для итога (ориентир из Таблицы 1).
  String get level5 => _grade?.toString() ?? '—';

  /// Словесная оценка по таблице перевода 100-балльного рейтинга.
  String get levelWord => switch (_grade) {
    null => '',
    5 => 'отл',
    4 => final100H! >= 8100 ? 'хор' : 'хор с недочётами',
    3 => 'удовл',
    _ => 'неуд',
  };
}

RatingBreakdown calculateRating({
  int reg2 = 0,
  int reg3 = 0,
  int reg4 = 0,
  int reg5 = 0,
  int fin2 = 0,
  int fin3 = 0,
  int fin4 = 0,
  int fin5 = 0,
  int? baseOverrideH,
  Iterable<int> previousFinalHs = const [],
  int? credit,
  int bonusH = 0,
  int penaltyH = 0,
  int threshold = 61,
}) {
  final avgRegularH = _averageFromCounts({2: reg2, 3: reg3, 4: reg4, 5: reg5});
  final avgFinalH = _averageFromCounts({2: fin2, 3: fin3, 4: fin4, 5: fin5});

  int? base5H;
  if (baseOverrideH != null) {
    base5H = baseOverrideH;
  } else if (avgRegularH != null && avgFinalH != null) {
    base5H = roundDivHalfUp(avgRegularH + avgFinalH, 2);
  } else {
    base5H = avgRegularH ?? avgFinalH;
  }

  final snappedBase5H = base5H == null ? null : snapBase5Up(base5H);
  final base100 = snappedBase5H == null ? null : scaleTable[snappedBase5H];

  // Бонус и штраф относятся только к текущему семестру. Прошлые
  // семестры уже введены с учётом своих бонусов и штрафов.
  final semesterSumH = base100 == null
      ? null
      : base100 * 100 + bonusH - penaltyH;
  final semesterTotalH = semesterSumH?.clamp(0, 10000);
  final semesterScores = <int>[...previousFinalHs, ?semesterTotalH];
  final avgSemestersH = overallRatingHundredths(semesterScores);

  final creditState = credit == null
      ? CreditState.empty
      : (credit >= threshold ? CreditState.passed : CreditState.failed);

  int? rating100H;
  if (avgSemestersH != null) {
    rating100H = creditState == CreditState.passed
        ? ceilDiv(avgSemestersH + credit! * 100, 2)
        : avgSemestersH;
  }

  return RatingBreakdown(
    avgRegularH: avgRegularH,
    avgFinalH: avgFinalH,
    base5H: base5H,
    snappedBase5H: snappedBase5H,
    base100: base100,
    semesterTotalH: semesterTotalH,
    semesterTotalLimited: semesterTotalH != semesterSumH,
    avgSemestersH: avgSemestersH,
    semesterCount: semesterScores.length,
    credit: credit,
    creditState: creditState,
    threshold: threshold,
    rating100H: rating100H,
    bonusH: bonusH,
    penaltyH: penaltyH,
    final100H: rating100H?.clamp(0, 10000),
    hasFailedFinal: fin2 > 0,
  );
}

/// Среднее по счётчикам оценок, в сотых.
int? _averageFromCounts(Map<int, int> counts) {
  var total = 0;
  var n = 0;
  counts.forEach((grade, count) {
    total += grade * count;
    n += count;
  });
  if (n == 0) return null;
  return roundDivHalfUp(total * 100, n);
}

/// Общий рейтинг по семестрам: среднее, округлённое вверх до сотых.
int? overallRatingHundredths(Iterable<int> semesterFinalH) {
  var total = 0;
  var count = 0;
  for (final score in semesterFinalH) {
    total += score;
    count++;
  }
  return count == 0 ? null : ceilDiv(total, count);
}
