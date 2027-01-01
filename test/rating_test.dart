import 'package:flutter_test/flutter_test.dart';
import 'package:student_rating/calc/rating.dart';
import 'package:student_rating/calc/scale.dart';
import 'package:student_rating/util/format.dart';

void main() {
  group('Таблица 5 → 100', () {
    test('точные значения', () {
      expect(base5To100(500), 100);
      expect(base5To100(400), 76);
      expect(base5To100(300), 61);
      expect(base5To100(200), 1);
      expect(base5To100(447), 90);
    });

    test('подтягивание вверх', () {
      expect(snapBase5Up(444), 447);
      expect(base5To100(444), 90);
      expect(snapBase5Up(448), 450);
      expect(base5To100(448), 91);
      expect(snapBase5Up(467), 470);
      expect(base5To100(467), 94);
    });

    test('границы', () {
      expect(base5To100(0), 1);
      expect(base5To100(199), 1);
      expect(base5To100(501), 100);
    });
  });

  group('Средние и base', () {
    test('обычные 4,4,5 → 4,33', () {
      final r = calculateRating(reg4: 2, reg5: 1, fin5: 2);
      expect(r.avgRegularH, 433);
      expect(r.avgFinalH, 500);
      expect(r.base5H, 467);
      expect(r.snappedBase5H, 470);
      expect(r.base100, 94);
    });

    test('без итоговых — base по обычным', () {
      final r = calculateRating(reg4: 4);
      expect(r.avgRegularH, 400);
      expect(r.avgFinalH, isNull);
      expect(r.base5H, 400);
      expect(r.base100, 76);
    });

    test('без обычных — base по итоговым', () {
      final r = calculateRating(fin5: 2);
      expect(r.base5H, 500);
      expect(r.base100, 100);
    });

    test('нет оценок — нет расчёта', () {
      final r = calculateRating(bonusH: 500, credit: 80);
      expect(r.base5H, isNull);
      expect(r.semesterTotalH, isNull);
      expect(r.semesterCount, 0);
      expect(r.rating100H, isNull);
      expect(r.final100H, isNull);
    });

    test('ручное среднее имеет приоритет', () {
      final r = calculateRating(reg5: 10, baseOverrideH: 433);
      expect(r.base5H, 433);
      expect(r.snappedBase5H, 433);
      expect(r.base100, 86);
    });
  });

  group('Зачёт и рейтинг', () {
    test('зачёт 70 при base 94 → 82,00', () {
      final r = calculateRating(reg4: 2, reg5: 1, fin5: 2, credit: 70);
      expect(r.creditState, CreditState.passed);
      expect(r.rating100H, 8200);
    });

    test('зачёт 61 учитывается', () {
      final r = calculateRating(reg3: 1, credit: 61);
      expect(r.creditState, CreditState.passed);
      expect(r.rating100H, 6100);
    });

    test('зачёт 60 не учитывается', () {
      final r = calculateRating(reg4: 2, credit: 60);
      expect(r.creditState, CreditState.failed);
      expect(r.rating100H, 7600);
    });

    test('без зачёта рейтинг равен base100', () {
      final r = calculateRating(reg5: 1);
      expect(r.creditState, CreditState.empty);
      expect(r.rating100H, 10000);
    });

    test('прошлые семестры входят в среднее всех семестров', () {
      // Текущий base100 = 94, прошлый итог = 80 → среднее 87.
      // Зачёт 70 → (87 + 70) / 2 = 78,50.
      final r = calculateRating(
        reg4: 2,
        reg5: 1,
        fin5: 2,
        previousFinalHs: [8000],
        credit: 70,
      );
      expect(r.avgSemestersH, 8700);
      expect(r.semesterCount, 2);
      expect(r.rating100H, 7850);
      expect(r.final100H, 7850);
    });

    test('без оценок текущего семестра, но с прошлыми', () {
      final r = calculateRating(
        previousFinalHs: [8000],
        credit: 70,
        bonusH: 500,
        penaltyH: 100,
      );
      expect(r.semesterTotalH, isNull);
      expect(r.semesterCount, 1);
      expect(r.avgSemestersH, 8000);
      expect(r.rating100H, 7500);
      expect(r.final100H, 7500);
    });
  });

  group('Оценка итогового рейтинга', () {
    test('словесная оценка по 100-балльной таблице', () {
      expect(calculateRating(previousFinalHs: [10000]).levelWord, 'отл');
      expect(calculateRating(previousFinalHs: [9100]).levelWord, 'отл');
      expect(calculateRating(previousFinalHs: [9099]).levelWord, 'хор');
      expect(calculateRating(previousFinalHs: [8100]).levelWord, 'хор');
      expect(
        calculateRating(previousFinalHs: [8099]).levelWord,
        'хор с недочётами',
      );
      expect(
        calculateRating(previousFinalHs: [7600]).levelWord,
        'хор с недочётами',
      );
      expect(calculateRating(previousFinalHs: [7599]).levelWord, 'удовл');
      expect(calculateRating(previousFinalHs: [6100]).levelWord, 'удовл');
      expect(calculateRating(previousFinalHs: [6099]).levelWord, 'неуд');
    });
  });

  group('Бонусы, штрафы и итог', () {
    test('86 + 15 − 12 = 89 за семестр, с зачётом 80 получается 84,50', () {
      final r = calculateRating(
        reg4: 2,
        reg5: 1,
        credit: 80,
        bonusH: 1500,
        penaltyH: 1200,
      );
      expect(r.base100, 86);
      expect(r.semesterTotalH, 8900);
      expect(r.semesterTotalLimited, isFalse);
      expect(r.avgSemestersH, 8900);
      expect(r.final100H, 8450);
    });

    test('бонус и штраф входят только в итог текущего семестра', () {
      final r = calculateRating(
        baseOverrideH: 433,
        bonusH: 1500,
        penaltyH: 1200,
        previousFinalHs: [8001],
        credit: 80,
      );
      expect(r.semesterTotalH, 8900);
      expect(r.semesterCount, 2);
      expect(r.avgSemestersH, 8451);
      expect(r.final100H, 8226);
    });

    test('дробные баллы сохраняются, несданный зачёт не учитывается', () {
      final r = calculateRating(reg4: 1, bonusH: 250, penaltyH: 75, credit: 60);
      expect(r.semesterTotalH, 7775);
      expect(r.final100H, 7775);
    });

    test('границы 0 и 100 действуют до усреднения семестров и зачёта', () {
      final upper = calculateRating(
        reg5: 1,
        bonusH: 500,
        previousFinalHs: [8000],
        credit: 70,
      );
      expect(upper.semesterTotalH, 10000);
      expect(upper.semesterTotalLimited, isTrue);
      expect(upper.avgSemestersH, 9000);
      expect(upper.final100H, 8000);

      final lower = calculateRating(reg2: 1, penaltyH: 2000, credit: 70);
      expect(lower.semesterTotalH, 0);
      expect(lower.semesterTotalLimited, isTrue);
      expect(lower.final100H, 3500);
    });

    test('нижняя граница 0', () {
      final r = calculateRating(reg2: 1, bonusH: 0, penaltyH: 2000);
      expect(r.final100H, 0);
    });

    test('верхняя граница 100', () {
      final r = calculateRating(reg5: 1, bonusH: 2000);
      expect(r.final100H, 10000);
    });

    test('общий рейтинг — среднее вверх до сотых', () {
      expect(overallRatingHundredths([8200, 8501]), 8351);
      expect(overallRatingHundredths([8200, 8500]), 8350);
      expect(overallRatingHundredths([8300]), 8300);
      expect(overallRatingHundredths([]), isNull);
    });
  });

  group('Разбор чисел', () {
    test('parseHundredths', () {
      expect(parseHundredths('4,67'), 467);
      expect(parseHundredths('4.67'), 467);
      expect(parseHundredths('5'), 500);
      expect(parseHundredths('4,675'), 468);
      expect(parseHundredths(''), isNull);
      expect(parseHundredths('abc'), isNull);
    });

    test('formatHundredths', () {
      expect(formatHundredths(467), '4,67');
      expect(formatHundredths(8200), '82,00');
      expect(formatHundredths(0), '0,00');
    });
  });
}
