import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';

import 'support/fake_repository.dart';

Future<int> _openStudent(
  WidgetTester tester,
  FakeRepository repository, {
  bool withGrades = true,
}) async {
  tester.view.physicalSize = const Size(1000, 3200);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);

  final student = await repository.createStudent(name: 'Иванов');
  final id = student.id!;
  final semester = (await repository.currentSemester(id))!;
  await repository.saveCurrentSemester(
    withGrades
        ? semester.copyWith(reg5: 2, fin4: 1, credit: 80, bonusH: 500)
        : semester,
  );
  await tester.pumpWidget(StudentRatingApp(repository: repository));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Иванов'));
  await tester.pumpAndSettle();
  return id;
}

void main() {
  final clearButton = find.widgetWithIcon(
    IconButton,
    Icons.delete_sweep_outlined,
  );

  testWidgets('очистка оценок: подтверждение, сброс только счётчиков', (
    tester,
  ) async {
    final repo = FakeRepository();
    final id = await _openStudent(tester, repo);

    expect(clearButton, findsOneWidget);
    expect(find.text('Очистить'), findsNothing);
    expect(tester.widget<IconButton>(clearButton).onPressed, isNotNull);
    final title = find.text('Оценки за занятия');
    expect(tester.getCenter(clearButton).dy, tester.getCenter(title).dy);
    expect(
      tester.getCenter(clearButton).dx,
      greaterThan(tester.getCenter(title).dx),
    );

    await tester.tap(clearButton);
    await tester.pumpAndSettle();
    expect(find.text('Очистить оценки?'), findsOneWidget);

    // Кнопки диалога стоят в один ряд, подпись не переносится.
    final cancelAction = find.widgetWithText(TextButton, 'Отменить');
    final clearAction = find.widgetWithText(FilledButton, 'Очистить');
    expect(tester.getCenter(cancelAction).dy, tester.getCenter(clearAction).dy);
    final actionsWrap = tester.widget<Wrap>(
      find.ancestor(of: cancelAction, matching: find.byType(Wrap)).first,
    );
    expect(actionsWrap.spacing, 8);
    expect(actionsWrap.runSpacing, 8);
    expect(
      tester
          .getSize(
            find.descendant(of: clearAction, matching: find.text('Очистить')),
          )
          .height,
      tester
          .getSize(
            find.descendant(of: cancelAction, matching: find.text('Отменить')),
          )
          .height,
    );

    // Отмена оставляет оценки на месте.
    await tester.tap(find.text('Отменить'));
    await tester.pumpAndSettle();
    expect(find.text('Очистить оценки?'), findsNothing);
    var saved = (await repo.currentSemester(id))!;
    expect(saved.reg5, 2);
    expect(saved.fin4, 1);

    await tester.tap(clearButton);
    await tester.pumpAndSettle();
    await tester.tap(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.text('Очистить'),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    saved = (await repo.currentSemester(id))!;
    for (final count in [
      saved.reg2,
      saved.reg3,
      saved.reg4,
      saved.reg5,
      saved.fin2,
      saved.fin3,
      saved.fin4,
      saved.fin5,
    ]) {
      expect(count, 0);
    }
    expect(saved.credit, 80);
    expect(saved.bonusH, 500);

    final average = find.widgetWithText(TextField, 'По 5-ти бальной');
    expect(tester.widget<TextField>(average).controller!.text, isEmpty);
    expect(tester.widget<IconButton>(clearButton).onPressed, isNull);
    expect(tester.getSemantics(clearButton), isSemantics(isEnabled: false));
  });

  testWidgets('без оценок кнопка очистки недоступна', (tester) async {
    await _openStudent(tester, FakeRepository(), withGrades: false);

    expect(clearButton, findsOneWidget);
    expect(tester.widget<IconButton>(clearButton).onPressed, isNull);
    expect(tester.getSemantics(clearButton), isSemantics(isEnabled: false));
  });
}
