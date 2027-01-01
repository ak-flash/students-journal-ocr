import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';
import 'package:student_rating/ui/scale_table_screen.dart';

import 'support/fake_repository.dart';

void main() {
  const tableLabel = 'Табл. 5-100';

  testWidgets('вместо сводки таблица открывается из нижнего меню', (
    tester,
  ) async {
    await tester.pumpWidget(StudentRatingApp(repository: FakeRepository()));
    await tester.pumpAndSettle();

    final bar = tester.widget<NavigationBar>(find.byType(NavigationBar));
    expect(bar.destinations.cast<NavigationDestination>().map((d) => d.label), [
      'Студенты',
      tableLabel,
      'Настройки',
    ]);
    expect(find.text('Сводка'), findsNothing);
    await tester.longPress(find.text(tableLabel));
    await tester.pumpAndSettle();
    expect(find.text('Перевод 5 → 100', findRichText: true), findsOneWidget);

    await tester.tap(find.text(tableLabel));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(AppBar, 'Перевод 5 → 100'), findsOneWidget);
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('Закрыть'), findsNothing);

    await tester.tap(find.text('Настройки'));
    await tester.pumpAndSettle();
    expect(find.text('Порог зачёта'), findsOneWidget);
    expect(find.widgetWithText(ListTile, 'Таблица 5 → 100'), findsNothing);
    expect(find.text('Посмотреть значения перевода'), findsNothing);
    expect(find.text('Среднее из 5'), findsNothing);
  });

  testWidgets('на узком экране с крупным шрифтом подписи меню не переносятся', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 800);
    tester.view.devicePixelRatio = 1;
    tester.platformDispatcher.textScaleFactorTestValue = 1.3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);

    await tester.pumpWidget(StudentRatingApp(repository: FakeRepository()));
    await tester.pumpAndSettle();
    await tester.tap(find.text(tableLabel));
    await tester.pumpAndSettle();
    for (final title in ['Студенты', tableLabel, 'Настройки']) {
      final item = find.descendant(
        of: find.byType(NavigationBar),
        matching: find.text(title),
      );
      final label = tester.renderObject<RenderParagraph>(item);
      expect(
        label.getMaxIntrinsicWidth(double.infinity),
        lessThanOrEqualTo(label.size.width),
        reason: title,
      );
    }
  });

  testWidgets('Таблица 5 → 100: крупные числа и сворачивание ниже 3,00', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    await repository.setSettingInt('threshold', 70);
    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text(tableLabel));
    await tester.pumpAndSettle();

    final screen = find.byType(ScaleTableScreen);
    final textTheme = Theme.of(tester.element(screen)).textTheme;
    Finder text(String value) =>
        find.descendant(of: screen, matching: find.text(value));
    double? fontSize(String value) =>
        tester.renderObject<RenderParagraph>(text(value)).text.style?.fontSize;
    expect(fontSize('5,00'), 20);
    expect(fontSize('100'), 20);
    expect(fontSize('Среднее из 5'), textTheme.labelLarge!.fontSize);
    expect(fontSize('Баллы из 100'), textTheme.labelLarge!.fontSize);

    final header = tester.getRect(text('Среднее из 5'));
    final list = find.descendant(of: screen, matching: find.byType(Scrollable));
    final toggle = text('Ниже 3,00');
    await tester.drag(list, const Offset(0, -2400));
    await tester.pumpAndSettle();
    expect(fontSize('Ниже 3,00'), textTheme.labelLarge!.fontSize);
    expect(text('3,00').hitTestable(), findsOneWidget);
    expect(text('61').hitTestable(), findsOneWidget);
    expect(text('2,98'), findsNothing);
    expect(
      tester.getSemantics(toggle),
      isSemantics(isExpanded: false, hasExpandedState: true),
    );

    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(tester.getSemantics(toggle), isSemantics(isExpanded: true));
    expect(text('3,00').hitTestable(), findsOneWidget);
    expect(text('2,98').hitTestable(), findsOneWidget);
    expect(fontSize('2,98'), 20);
    expect(fontSize('60'), 20);

    await tester.drag(list, const Offset(0, -3200));
    await tester.pumpAndSettle();
    expect(text('2,00').hitTestable(), findsOneWidget);
    expect(text('1').hitTestable(), findsOneWidget);
    expect(tester.getRect(text('Среднее из 5')), header);

    await tester.tap(find.text('Студенты'));
    await tester.pumpAndSettle();
    await tester.tap(find.text(tableLabel));
    await tester.pumpAndSettle();
    expect(text('2,00').hitTestable(), findsOneWidget);
    expect(tester.getSemantics(toggle), isSemantics(isExpanded: true));
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(text('3,00').hitTestable(), findsOneWidget);
    expect(text('2,98'), findsNothing);
    expect(text('2,00'), findsNothing);
  });
}
