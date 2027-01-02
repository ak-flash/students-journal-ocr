import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';

import 'support/fake_repository.dart';

Future<void> _openStudent(
  WidgetTester tester,
  FakeRepository repository, {
  int? baseOverrideH,
  int bonusH = 0,
  int penaltyH = 0,
  int? threshold,
}) async {
  tester.view.physicalSize = const Size(412, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  if (threshold != null) {
    await repository.setSettingInt('threshold', threshold);
  }

  final student = await repository.createStudent(name: 'Иванов');
  final semester = (await repository.currentSemester(student.id!))!;
  await repository.saveCurrentSemester(
    semester.copyWith(
      baseOverrideH: baseOverrideH,
      bonusH: bonusH,
      penaltyH: penaltyH,
    ),
  );
  await tester.pumpWidget(StudentRatingApp(repository: repository));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Иванов'));
  await tester.pumpAndSettle();
}

void main() {
  const afterSave = Duration(milliseconds: 400);
  final card = find.ancestor(
    of: find.text('Среднее за семестр'),
    matching: find.byType(Card),
  );
  final warning = find.text('Требуется повышение рейтинга');
  final baseField = find.widgetWithText(TextField, 'По 5-ти бальной');
  final bonusField = find.widgetWithText(TextField, 'Бонус');
  final penaltyField = find.widgetWithText(TextField, 'Штраф');

  testWidgets('итог ниже порога выделяется красным и просит повысить рейтинг', (
    tester,
  ) async {
    final repo = FakeRepository();
    await _openStudent(tester, repo, baseOverrideH: 300);
    final scheme = Theme.of(tester.element(card)).colorScheme;

    // Ровно 61 — ещё не ниже порога.
    expect(warning, findsNothing);
    expect(tester.widget<Card>(card).color, isNull);

    await tester.enterText(baseField, '2,97'); // 60 баллов
    await tester.pump(afterSave);
    expect(warning, findsOneWidget);
    expect(tester.widget<Card>(card).color, scheme.errorContainer);

    // Бонус поднимает итог до 61 — предупреждение исчезает.
    await tester.enterText(bonusField, '1');
    await tester.pump(afterSave);
    expect(warning, findsNothing);
    expect(tester.widget<Card>(card).color, isNull);

    // Штраф снова опускает итог до 60.
    await tester.enterText(penaltyField, '1');
    await tester.pump(afterSave);
    expect(warning, findsOneWidget);
    expect(tester.widget<Card>(card).color, scheme.errorContainer);

    // Средний 3,00 — это 61, с бонусом и штрафом итог остаётся 61.
    await tester.enterText(baseField, '3,00');
    await tester.pump(afterSave);
    expect(warning, findsNothing);
    expect(tester.widget<Card>(card).color, isNull);
  });

  testWidgets('использует порог из настроек', (tester) async {
    final repo = FakeRepository();
    await _openStudent(tester, repo, baseOverrideH: 400, threshold: 80);
    final scheme = Theme.of(tester.element(card)).colorScheme;

    // 4,00 → 76 баллов, это ниже настроенного порога 80.
    expect(warning, findsOneWidget);
    expect(tester.widget<Card>(card).color, scheme.errorContainer);

    await tester.enterText(baseField, '4,13'); // 80 баллов
    await tester.pump(afterSave);
    expect(warning, findsNothing);
    expect(tester.widget<Card>(card).color, isNull);
  });
}
