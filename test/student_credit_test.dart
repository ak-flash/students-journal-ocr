import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/models/student.dart';
import 'package:student_rating/ui/app.dart';

import 'support/fake_repository.dart';

class _DelayedSaveRepository extends FakeRepository {
  final response = Completer<void>();

  @override
  Future<Semester> saveCurrentSemester(Semester semester) async {
    final saved = await super.saveCurrentSemester(semester);
    if (saved.credit != null) await response.future;
    return saved;
  }
}

Future<int> _openStudent(
  WidgetTester tester,
  FakeRepository repository, {
  Size size = const Size(412, 2400),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);

  final student = await repository.createStudent(name: 'Иванов');
  final id = student.id!;
  final semester = (await repository.currentSemester(id))!;
  await repository.saveCurrentSemester(semester.copyWith(reg5: 1));
  await tester.pumpWidget(StudentRatingApp(repository: repository));
  await tester.pumpAndSettle();
  await tester.tap(find.text('Иванов'));
  await tester.pumpAndSettle();
  return id;
}

void main() {
  final card = find.ancestor(
    of: find.textContaining('61–75'),
    matching: find.byType(Card),
  );
  final field = find.descendant(of: card, matching: find.byType(TextField));
  final minus = find.byTooltip('Уменьшить балл зачёта');
  final plus = find.byTooltip('Увеличить балл зачёта');
  final three = find.textContaining(RegExp(r'^3\s+\(61–75\)$'));
  final four = find.textContaining(RegExp(r'^4\s+\(76–90\)$'));
  final five = find.textContaining(RegExp(r'^5\s+\(91–100\)$'));
  const afterSave = Duration(milliseconds: 800);

  String score(WidgetTester tester) =>
      tester.widget<TextField>(field).controller!.text;

  testWidgets(
    'кнопки зачёта подставляют нижнюю границу и пересчитывают рейтинг',
    (tester) async {
      final repo = FakeRepository();
      final id = await _openStudent(tester, repo);
      expect(score(tester), isEmpty);
      for (final (button, value, result) in [
        (three, '61', '80,50'),
        (four, '76', '88,00'),
        (five, '91', '95,50'),
      ]) {
        await tester.tap(button);
        await tester.pump();
        expect(score(tester), value);
        expect(
          tester.getSemantics(button),
          isSemantics(isButton: true, isSelected: true),
        );
        expect(find.text('Сдан'), findsOneWidget);
        expect(find.text(result), findsOneWidget);
        expect(tester.testTextInput.isVisible, isFalse);
      }
      expect(
        find.descendant(of: card, matching: find.byIcon(Icons.check_circle)),
        findsNothing,
      );
      await tester.pump(afterSave);
      expect((await repo.currentSemester(id))!.credit, 91);
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.tap(find.text('Иванов'));
      await tester.pumpAndSettle();
      expect(score(tester), '91');
      expect(tester.getSemantics(five), isSemantics(isSelected: true));
    },
  );

  testWidgets('шаг и выбор оценки сразу после ввода учитывают последний балл', (
    tester,
  ) async {
    final repo = FakeRepository();
    final id = await _openStudent(tester, repo);
    await tester.enterText(field, '75');
    await tester.pump();
    expect(tester.getSemantics(three), isSemantics(isSelected: true));
    await tester.tap(plus);
    await tester.pump();
    expect(score(tester), '76');
    expect(tester.getSemantics(three), isSemantics(isSelected: false));
    expect(tester.getSemantics(four), isSemantics(isSelected: true));
    await tester.pump(afterSave);
    expect((await repo.currentSemester(id))!.credit, 76);

    await tester.tap(minus);
    await tester.tap(minus);
    await tester.pump();
    expect(score(tester), '74');
    await tester.enterText(field, '90');
    await tester.pump();
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowUp);
    await tester.pump();
    expect(score(tester), '91');
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.pump();
    expect(score(tester), '90');

    await tester.enterText(field, '80');
    await tester.pump();
    expect(tester.getSemantics(four), isSemantics(isSelected: true));
    await tester.tap(four);
    await tester.pump(afterSave);
    expect(score(tester), '76');
    expect((await repo.currentSemester(id))!.credit, 76);
  });

  testWidgets('запоздалый ответ хранилища не отменяет следующий шаг', (
    tester,
  ) async {
    final repo = _DelayedSaveRepository();
    final id = await _openStudent(tester, repo);
    await tester.tap(three);
    await tester.pump(const Duration(milliseconds: 320));
    expect((await repo.currentSemester(id))!.credit, 61);

    await tester.tap(plus);
    await tester.pump();
    repo.response.complete();
    await tester.pump(afterSave);
    expect(score(tester), '62');
    expect(find.text('81,00'), findsOneWidget);
    expect((await repo.currentSemester(id))!.credit, 62);
  });

  testWidgets('пустой зачёт, границы 0 и 100, ограничение ввода и очистка', (
    tester,
  ) async {
    final repo = FakeRepository();
    final id = await _openStudent(tester, repo);
    expect(tester.getSemantics(minus), isSemantics(isEnabled: false));
    await tester.tap(plus);
    await tester.pump();
    expect(score(tester), '1');
    await tester.tap(minus);
    await tester.pump(afterSave);
    expect((await repo.currentSemester(id))!.credit, 0);
    expect(tester.getSemantics(minus), isSemantics(isEnabled: false));
    expect(find.textContaining('Зачёт не сдан'), findsOneWidget);

    await tester.enterText(field, '99');
    await tester.pump();
    await tester.tap(plus);
    await tester.pump(afterSave);
    expect(score(tester), '100');
    expect(tester.getSemantics(plus), isSemantics(isEnabled: false));
    expect(tester.getSemantics(five), isSemantics(isSelected: true));
    await tester.enterText(field, '101');
    await tester.pump();
    expect(score(tester), '100');
    expect(find.text('Введите балл от 0 до 100.'), findsNothing);
    expect(find.text('Сдан'), findsOneWidget);
    expect(tester.getSemantics(plus), isSemantics(isEnabled: false));
    expect((await repo.currentSemester(id))!.credit, 100);

    await tester.enterText(field, '');
    await tester.pump();
    await tester.enterText(field, '101');
    await tester.pump();
    expect(score(tester), isEmpty);
    expect(find.text('Введите балл от 0 до 100.'), findsNothing);

    await tester.enterText(field, '100');
    await tester.pump(afterSave);
    expect(score(tester), '100');
    expect((await repo.currentSemester(id))!.credit, 100);

    await tester.enterText(field, '');
    await tester.pump(afterSave);
    expect((await repo.currentSemester(id))!.credit, isNull);
    expect(find.text('не указан'), findsOneWidget);
    expect(find.textContaining('Зачёт не сдан'), findsNothing);
  });

  testWidgets('порог сдачи из настроек не сдвигает диапазоны оценок', (
    tester,
  ) async {
    final repo = FakeRepository();
    await repo.setSettingInt('threshold', 80);
    await _openStudent(tester, repo);
    await tester.tap(four);
    await tester.pump();
    expect(score(tester), '76');
    expect(find.textContaining('Зачёт не сдан'), findsOneWidget);
    expect(find.text('100,00'), findsOneWidget);
    await tester.enterText(field, '80');
    await tester.pump(afterSave);
    expect(find.text('Сдан'), findsOneWidget);
    expect(find.text('90,00'), findsOneWidget);
    expect(tester.getSemantics(four), isSemantics(isSelected: true));
  });

  testWidgets('узкий экран и крупный шрифт: подписи и кнопки доступны', (
    tester,
  ) async {
    tester.platformDispatcher.textScaleFactorTestValue = 1.3;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await _openStudent(tester, FakeRepository(), size: const Size(320, 760));
    await tester.scrollUntilVisible(
      card,
      300,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.pumpAndSettle();
    final buttons = find.descendant(
      of: card,
      matching: find.byWidgetPredicate(
        (widget) => widget is IconButton || widget is OutlinedButton,
      ),
    );
    expect(buttons, findsNWidgets(5));
    for (var i = 0; i < 5; i++) {
      final size = tester.getSize(buttons.at(i));
      expect(size.width, greaterThanOrEqualTo(48));
      expect(size.height, greaterThanOrEqualTo(48));
    }
    for (final preset in [three, four, five]) {
      expect(preset.hitTestable(), findsOneWidget);
      expect(
        tester.getTopLeft(preset).dy,
        greaterThan(tester.getBottomLeft(field).dy),
      );
    }
  });
}
