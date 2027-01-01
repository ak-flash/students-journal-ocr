import '../util/format.dart';
import 'scale.dart';

/// Состояние зачёта.
enum CreditState { empty, failed, passed }

/// Подробный расчёт студента за семестр.
///
/// Все значения в сотых: 4,33 -> 433, 82,00 -> 8200.
class RatingBreakdown {
  const RatingBreakdown({
    required this.avgRegularH,
    required this.avgFinalH,
    required this.base5H,
    required this.snappedBase5H,
    required this.base100,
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

  /// Среднее всех семестров (текущий base100 и прошлые итоги), в сотых.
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
  bool get hasData => final100H != null;

  /// Оценка по 5-балльной шкале для итога (ориентир из Таблицы 1).
  String get level5 {
    final value = final100H;
    if (value == null) return '—';
    if (value >= 9100) return '5';
    if (value >= 7600) return '4';
    if (value >= 6100) return '3';
    return '2';
  }

  /// Словесная оценка по таблице перевода 100-балльного рейтинга.
  String get levelWord {
    final value = final100H;
    if (value == null) return '';
    if (value >= 9100) return 'отл';
    if (value >= 8100) return 'хор';
    if (value >= 7600) return 'хор с недочётами';
    if (value >= 6100) return 'удовл';
    return 'неуд';
  }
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

  final semesterScores = <int>[
    ...previousFinalHs,
    if (base100 != null) base100 * 100,
  ];
  final avgSemestersH = semesterScores.isEmpty
      ? null
      : ceilDiv(
          semesterScores.fold<int>(0, (sum, value) => sum + value),
          semesterScores.length,
        );

  final creditState = credit == null
      ? CreditState.empty
      : (credit >= threshold ? CreditState.passed : CreditState.failed);

  int? rating100H;
  if (avgSemestersH != null) {
    rating100H = creditState == CreditState.passed
        ? ceilDiv(avgSemestersH + credit! * 100, 2)
        : avgSemestersH;
  }

  int? final100H;
  if (rating100H != null) {
    final raw = rating100H + bonusH - penaltyH;
    final100H = raw.clamp(0, 10000);
  }

  return RatingBreakdown(
    avgRegularH: avgRegularH,
    avgFinalH: avgFinalH,
    base5H: base5H,
    snappedBase5H: snappedBase5H,
    base100: base100,
    avgSemestersH: avgSemestersH,
    semesterCount: semesterScores.length,
    credit: credit,
    creditState: creditState,
    threshold: threshold,
    rating100H: rating100H,
    bonusH: bonusH,
    penaltyH: penaltyH,
    final100H: final100H,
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
  final values = semesterFinalH.toList(growable: false);
  if (values.isEmpty) return null;
  return ceilDiv(
    values.fold<int>(0, (sum, value) => sum + value),
    values.length,
  );
}
