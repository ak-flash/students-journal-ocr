import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';
import 'package:student_rating/ui/group_summary_screen.dart';

import 'support/fake_repository.dart';

void main() {
  testWidgets('полный сценарий: оценки, зачёт, бонус, прошлый семестр', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final student = await repository.createStudent(
      name: 'Иванов Иван',
      group: '101',
    );

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    expect(find.text('Студенты'), findsWidgets);
    expect(find.text('Иванов Иван'), findsOneWidget);

    await tester.tap(find.text('Иванов Иван'));
    await tester.pumpAndSettle();

    expect(find.text('Оценки за занятия'), findsOneWidget);
    expect(find.text('Расчёт'), findsOneWidget);

    // Две обычные пятёрки.
    final addFive = find.byTooltip('Увеличить количество оценок 5').first;
    await tester.tap(addFive);
    await tester.pump();
    await tester.tap(addFive);
    await tester.pumpAndSettle();

    expect(find.text('100,00'), findsWidgets);

    // Зачёт 70. После ввода текста не используем pumpAndSettle:
    // курсор в поле мигает и постоянно планирует кадры.
    final creditField = find.widgetWithText(TextField, 'из 100');
    await tester.enterText(creditField, '70');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('85,00'), findsWidgets);

    // Бонус +5: за семестр по-прежнему максимум 100, с зачётом — 85.
    final bonusField = find.widgetWithText(TextField, 'Бонус');
    await tester.enterText(bonusField, '5');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('100 (100 + 5)'), findsOneWidget);
    expect(find.text('85,00'), findsOneWidget);

    // Прошлый семестр с итогом 80.
    await tester.tap(find.text('Добавить'));
    await tester.pump(const Duration(milliseconds: 500));
    final dialogFields = find.descendant(
      of: find.byType(AlertDialog),
      matching: find.byType(TextField),
    );
    expect(find.text('Итоговый балл'), findsOneWidget);
    expect(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.text('из 100'),
      ),
      findsOneWidget,
    );
    // Семестр и балл — в одной строке, кнопки тоже.
    final semesterSelect = find.byType(DropdownButtonFormField<int>);
    expect(
      tester.getTopLeft(semesterSelect).dy,
      tester.getTopLeft(dialogFields.at(0)).dy,
    );
    expect(
      tester.getTopRight(semesterSelect).dx,
      lessThan(tester.getTopLeft(dialogFields.at(0)).dx),
    );
    // Лишней кнопки «Закрыть» нет — только «Сохранить».
    expect(find.text('Закрыть'), findsNothing);
    expect(find.widgetWithText(FilledButton, 'Сохранить'), findsOneWidget);
    await tester.enterText(dialogFields.at(0), '80');
    await tester.tap(find.text('Сохранить'));
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.text('Средний рейтинг'), findsOneWidget);
    expect(find.text('Рейтинг: 80,00'), findsOneWidget);
    // (100 + 80) / 2 = 90 за два семестра, (90 + 70) / 2 = 80 с зачётом.
    expect(find.text('90,00'), findsNWidgets(2));
    expect(find.text('80,00'), findsOneWidget);
    expect(
      tester.getCenter(find.text('100 (100 + 5)')).dy,
      lessThan(tester.getCenter(find.text('Среднее 2 семестров')).dy),
    );

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.credit, 70);
    expect(saved.bonusH, 500);
    expect(saved.hasNb, isFalse);

    // В списке под итогом — отдельное среднее по семестрам, без зачёта.
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('80,00'), findsOneWidget);
    expect(find.text('средний 90,00'), findsOneWidget);
  });

  testWidgets('метка Нб: тумблер, предупреждение в зачёте и в списке', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final student = await repository.createStudent(
      name: 'Петров Пётр',
      group: '202',
    );
    final current = await repository.currentSemester(student.id!);
    await repository.saveCurrentSemester(
      current!.copyWith(reg4: 1, credit: 80),
    );

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Петров Пётр'));
    await tester.pumpAndSettle();

    // Зачёт сдан, а Нб ещё нет — предупреждения нет.
    expect(find.text('Сдан'), findsOneWidget);
    expect(find.byTooltip('Зачёт сдан'), findsNothing);
    expect(find.text('Есть Нб'), findsOneWidget);
    expect(find.textContaining('Есть Нб: незакрытые пропуски'), findsNothing);
    final score = find.text('78,00');
    final grade = find.text('4\nхор с недочётами');
    final badge = find
        .ancestor(of: score, matching: find.byType(Container))
        .first;
    expect(
      tester.getRect(grade).height,
      lessThanOrEqualTo(tester.getRect(badge).height),
    );
    expect(tester.getTopLeft(grade).dx - tester.getTopRight(badge).dx, 24);
    final scoreLeft = tester.getTopLeft(score).dx;
    expect(
      scoreLeft - tester.getTopLeft(find.text('Расчёт')).dx,
      inInclusiveRange(0, 24),
    );

    // Включаем «Есть Нб» в карточке оценок.
    await tester.scrollUntilVisible(
      find.text('Есть Нб'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.tap(find.text('Есть Нб'));
    await tester.pump(const Duration(milliseconds: 500));

    // В карточке зачёта предупреждения нет — оно остаётся в «Расчёте».
    expect(find.textContaining('Есть Нб: незакрытые пропуски'), findsNothing);
    expect(find.text('Есть Нб: итог предварительный.'), findsOneWidget);
    // Значок в «Расчёте» появляется справа и не сдвигает баллы.
    expect(tester.getTopLeft(score).dx, scoreLeft);
    expect(
      tester.getTopLeft(find.byTooltip('Есть незакрытые пропуски')).dx,
      greaterThan(tester.getTopRight(grade).dx),
    );

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.hasNb, isTrue);

    // Возврат в список: выделена только карточка студента, не группа.
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('Есть Нб'), findsOneWidget);
    expect(find.text('предварительный'), findsOneWidget);
    final groupCard = tester.widget<Card>(
      find.ancestor(of: find.text('Без группы'), matching: find.byType(Card)),
    );
    expect(groupCard.shape, isNull);
    final studentCard = find.ancestor(
      of: find.text('Есть Нб'),
      matching: find.byWidgetPredicate((widget) {
        if (widget is! Container) return false;
        final decoration = widget.decoration;
        return decoration is BoxDecoration && decoration.border != null;
      }),
    );
    expect(studentCard, findsOneWidget);
  });

  testWidgets('бонус и штраф вручную: подписанные поля равной ширины', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(360, 1400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final student = await repository.createStudent(name: 'Сидоров');
    await repository.saveCurrentSemester(
      (await repository.currentSemester(student.id!))!
          .copyWith(reg4: 2, reg5: 1, credit: 80),
    );

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Сидоров'));
    await tester.pumpAndSettle();

    // Все четыре поля видны сразу, с постоянными подписями и равной шириной
    // для бонуса и штрафа; высота не ниже минимальной цели касания 48.
    final allFields = find.descendant(
      of: find.byType(Card),
      matching: find.byType(TextField),
    );
    expect(allFields, findsNWidgets(4));
    for (var i = 0; i < 4; i++) {
      expect(tester.getSize(allFields.at(i)).height, greaterThanOrEqualTo(48));
    }
    expect(
      tester.getSize(allFields.at(1)).width,
      tester.getSize(allFields.at(2)).width,
    );
    expect(tester.getSize(allFields.at(1)).width, greaterThan(120));

    // Крупный шрифт только у среднего и зачёта, бонус и штраф — как раньше.
    double fontSize(int i) =>
        tester.widget<TextField>(allFields.at(i)).style!.fontSize!;
    expect(fontSize(0), 22);
    expect(fontSize(3), 22);
    final credit = tester.widget<TextField>(allFields.at(3));
    expect(credit.decoration!.hintStyle!.fontSize, 14);
    expect(find.text('по 100-балльной шкале'), findsNothing);
    expect(find.text('Порог сдачи: 61'), findsNothing);
    expect(fontSize(1), 16);
    expect(fontSize(2), 16);
    expect(find.text('Среднее за семестр'), findsOneWidget);
    expect(find.text('По 5-ти бальной'), findsOneWidget);
    // Без бонуса и штрафа итоговая строка не нужна.
    expect(find.text('Итог, баллы'), findsNothing);

    // Баллы крупнее среднего, а плашка и поле одинаковой высоты.
    final semesterCard = find.ancestor(
      of: find.text('По 5-ти бальной'),
      matching: find.byType(Card),
    );
    // Прокручиваем до среднего, чтобы ListView построил и карточку расчёта.
    await tester.ensureVisible(semesterCard);
    await tester.pumpAndSettle();
    final pointsText = find.descendant(
      of: semesterCard,
      matching: find.text('86'),
    );
    // Без бонуса и штрафа в карточке только плашка среднего;
    // зачёт учитывается лишь в общем рейтинге.
    expect(pointsText, findsOneWidget);
    expect(find.text('83,00'), findsOneWidget);
    final resultCard = find.widgetWithText(Card, 'Расчёт');
    expect(find.text('Итого за семестр'), findsNothing);
    expect(
      find.descendant(of: semesterCard, matching: find.textContaining('→')),
      findsNothing,
    );
    final averageRect = tester.getRect(allFields.at(0));
    final ratingBadge = find
        .ancestor(of: pointsText, matching: find.byType(Container))
        .first;
    expect(averageRect.width, greaterThan(180));
    expect(tester.getSize(ratingBadge).height, averageRect.height);
    expect(
      tester.widget<Text>(pointsText).style!.fontSize,
      greaterThan(fontSize(0)),
    );
    expect(tester.getCenter(pointsText).dy, closeTo(averageRect.center.dy, 1));
    expect(find.text('0 или больше'), findsNothing);

    final bonusField = find.widgetWithText(TextField, 'Бонус');
    final penaltyField = find.widgetWithText(TextField, 'Штраф');
    await tester.enterText(bonusField, '15');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byTooltip('Проверьте значение'), findsNothing);
    expect(find.text('+15'), findsOneWidget);
    expect(find.text('−12'), findsNothing);
    expect(find.text('Итого за семестр'), findsOneWidget);
    expect(find.text('100 (86 + 15)'), findsOneWidget);
    expect(find.text('Максимум за семестр — 100 баллов.'), findsOneWidget);
    expect(find.text('90,00'), findsOneWidget);

    await tester.enterText(penaltyField, '12');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('+15'), findsOneWidget);
    expect(find.text('−12'), findsOneWidget);

    // В обоих блоках итог один и тот же, лимит больше не применяется.
    expect(find.text('Максимум за семестр — 100 баллов.'), findsNothing);
    expect(find.text('Итог, баллы'), findsOneWidget);
    expect(
      find.descendant(of: semesterCard, matching: find.text('89')),
      findsOneWidget,
    );
    final semesterResult = find.text('89 (86 + 15 − 12)');
    expect(semesterResult, findsOneWidget);
    expect(
      tester.getTopLeft(semesterResult).dx,
      greaterThan(tester.getTopRight(find.text('Итого за семестр')).dx),
    );
    expect(
      tester.getCenter(semesterResult).dy,
      closeTo(tester.getCenter(find.text('Итого за семестр')).dy, 1),
    );
    // Крупные баллы и оценка — в одной строке без подписи.
    expect(resultCard, findsOneWidget);
    expect(
      find.descendant(
        of: resultCard,
        matching: find.textContaining(RegExp('рейтинг', caseSensitive: false)),
      ),
      findsNothing,
    );
    final score = find.text('84,50');
    final grade = find.text('4 хор');
    expect(
      tester.getRect(grade).center.dy,
      closeTo(tester.getRect(score).center.dy, 1),
    );
    expect(tester.widget<Text>(score).style!.fontSize, 45);
    final gradeSpan = tester.widget<Text>(grade).textSpan! as TextSpan;
    expect(gradeSpan.children!.first.style!.fontSize, 36);

    // Числа в столбце выровнены по левому краю.
    final columnLeft = tester.getTopLeft(find.text('+15')).dx;
    expect(tester.getTopLeft(semesterResult).dx, closeTo(columnLeft, 1));
    for (final text in ['4,33', '4,33 → 86', '−12', '80']) {
      final cell = find.descendant(of: resultCard, matching: find.text(text));
      expect(tester.getTopLeft(cell).dx, closeTo(columnLeft, 1), reason: text);
    }

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.bonusH, 1500);
    expect(saved.penaltyH, 1200);

    await tester.enterText(bonusField, '');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Итого за семестр'), findsOneWidget);
    expect(find.text('74 (86 − 12)'), findsOneWidget);
    expect(find.text('77,00'), findsOneWidget);

    // Даже если бонус и штраф равны, оба входят в расчёт.
    await tester.enterText(bonusField, '12');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Итого за семестр'), findsOneWidget);
    expect(find.text('86 (86 + 12 − 12)'), findsOneWidget);

    await tester.enterText(bonusField, '0');
    await tester.enterText(penaltyField, '0');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Итого за семестр'), findsNothing);
    expect(find.text('Итог, баллы'), findsNothing);
    expect(find.text('83,00'), findsOneWidget);
  });

  testWidgets('группы: создание, студент в группе, дата заполнения', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    expect(find.text('Пока нет групп'), findsOneWidget);
    await tester.tap(find.text('Добавить группу').first);
    await tester.pump(const Duration(milliseconds: 500));
    final fields = find.descendant(
      of: find.byType(AlertDialog),
      matching: find.byType(TextField),
    );
    await tester.enterText(fields.at(0), '101');
    await tester.tap(find.text('Сохранить'));
    await tester.pump(const Duration(milliseconds: 500));

    // Группа появилась и сразу развёрнута.
    expect(find.text('101'), findsOneWidget);

    await tester.tap(find.text('Добавить студента').first);
    await tester.pump(const Duration(milliseconds: 500));
    await tester.tap(find.text('ФИО'));
    await tester.pump(const Duration(milliseconds: 500));
    final nameField = find
        .descendant(
          of: find.byType(AlertDialog),
          matching: find.byType(TextField),
        )
        .first;
    await tester.enterText(nameField, 'Иванов Иван');
    await tester.tap(find.text('Сохранить'));
    await tester.pumpAndSettle();

    // Открылась карточка только что созданного студента.
    expect(find.text('Оценки за занятия'), findsOneWidget);

    await tester.pageBack();
    await tester.pumpAndSettle();

    expect(find.text('Иванов Иван'), findsOneWidget);
    final savedStudent = (await repository.listStudents()).single;
    expect(savedStudent.groupId, isNotNull);
    expect(savedStudent.group, '101');
  });

  testWidgets('новый студент: переключатель ФИО / номер, автонумерация 1..20', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final group = await repository.createGroup(number: '101');

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    Future<void> addByJournal({int? pick}) async {
      await tester.tap(find.text('Добавить студента').first);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Номер'));
      await tester.pumpAndSettle();
      if (pick != null) {
        await tester.tap(find.byType(DropdownButtonFormField<int>));
        await tester.pumpAndSettle();
        await tester.tap(find.text('$pick').last);
        await tester.pumpAndSettle();
      }
      await tester.tap(find.text('Сохранить'));
      await tester.pumpAndSettle();
      await tester.pageBack();
      await tester.pumpAndSettle();
    }

    await addByJournal();
    expect(
      (await repository.listStudentsByGroup(group.id!)).single.journalNumber,
      '1',
    );

    await addByJournal();
    expect(find.text('№ 2'), findsOneWidget);

    await addByJournal(pick: 5);
    expect(find.text('№ 5'), findsOneWidget);
    final saved = await repository.listStudentsByGroup(group.id!);
    expect(saved.map((s) => s.journalNumber).toList(), ['1', '2', '5']);
  });

  testWidgets('номер в журнале вместо ФИО', (tester) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final group = await repository.createGroup(number: '101');
    await repository.createStudent(journalNumber: '7', groupId: group.id);

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    expect(find.text('№ 7'), findsOneWidget);
    await tester.tap(find.text('№ 7'));
    await tester.pumpAndSettle();
    expect(find.widgetWithText(AppBar, '№ 7'), findsOneWidget);
    // Номер студента — отдельный бейдж перед группой.
    final numberBadge = find.widgetWithText(Chip, '№ 7');
    final groupBadge = find.widgetWithText(Chip, '101 гр. · 1 курс');
    expect(numberBadge, findsOneWidget);
    expect(groupBadge, findsOneWidget);
    expect(
      tester.getCenter(numberBadge).dx,
      lessThan(tester.getCenter(groupBadge).dx),
    );

    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.tap(find.byType(PopupMenuButton<String>).first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Сводка группы'));
    await tester.pumpAndSettle();
    expect(find.text('Сводка · 101'), findsOneWidget);
    expect(find.text('№ 7'), findsOneWidget);
  });

  testWidgets('общий экспорт CSV и JSON доступен на экране студентов', (
    tester,
  ) async {
    await tester.pumpWidget(StudentRatingApp(repository: FakeRepository()));
    await tester.pumpAndSettle();
    await tester.tap(find.byTooltip('Экспорт'));
    await tester.pumpAndSettle();
    expect(find.text('Все студенты (CSV)'), findsOneWidget);
    expect(find.text('Резервная копия (JSON)'), findsOneWidget);
  });

  testWidgets('группы: Нб, сортировка по итогу, сводка группы из меню', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final g1 = await repository.createGroup(number: '101');
    final g2 = await repository.createGroup(number: '102');
    final alfa = await repository.createStudent(name: 'Альфа', groupId: g1.id);
    final beta = await repository.createStudent(name: 'Бета', groupId: g1.id);
    await repository.createStudent(name: 'Гамма', groupId: g2.id);
    await repository.saveCurrentSemester(
      (await repository.currentSemester(alfa.id!))!
          .copyWith(reg5: 2, credit: 70, hasNb: true),
    );
    await repository.saveCurrentSemester(
      (await repository.currentSemester(beta.id!))!
          .copyWith(reg5: 2, credit: 90),
    );

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    // В карточке группы количество Нб не показывается.
    expect(find.text('Нб: 1'), findsNothing);

    // По умолчанию — по ФИО.
    expect(
      tester.getTopLeft(find.text('Альфа')).dy <
          tester.getTopLeft(find.text('Бета')).dy,
      isTrue,
    );

    // Переключаем сортировку на «По итогу»: у Беты итог выше.
    await tester.tap(find.byTooltip('Сортировка студентов'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('По итогу'), warnIfMissed: false);
    await tester.pumpAndSettle();
    expect(
      tester.getTopLeft(find.text('Бета')).dy <
          tester.getTopLeft(find.text('Альфа')).dy,
      isTrue,
    );

    // Массовые действия в меню группы.
    final groupCard = find
        .ancestor(of: find.text('101'), matching: find.byType(Card))
        .first;
    final menu = find
        .descendant(
          of: groupCard,
          matching: find.byType(PopupMenuButton<String>),
        )
        .first;
    await tester.tap(menu);
    await tester.pumpAndSettle();
    expect(find.text('Сводка группы'), findsOneWidget);
    expect(find.text('Экспорт сводки CSV'), findsOneWidget);
    expect(find.text('Экспорт списка студентов'), findsOneWidget);

    await tester.tap(find.text('Сводка группы'));
    await tester.pumpAndSettle();
    expect(find.text('Сводка · 101'), findsOneWidget);
    expect(find.text('Студентов: 2'), findsOneWidget);
    await tester.tap(find.byTooltip('Экспорт'));
    await tester.pumpAndSettle();
    expect(find.text('Экспорт CSV группы'), findsOneWidget);
    expect(find.text('Резервная копия (JSON)'), findsNothing);
  });

  testWidgets('сводка одной группы показывает только её студентов', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final g1 = await repository.createGroup(number: '101');
    final g2 = await repository.createGroup(number: '102');
    await repository.createStudent(name: 'Альфа', groupId: g1.id);
    await repository.createStudent(name: 'Гамма', groupId: g2.id);

    await tester.pumpWidget(
      MaterialApp(
        home: GroupSummaryScreen(repository: repository, group: g1),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Сводка · 101'), findsOneWidget);
    expect(find.text('Альфа'), findsOneWidget);
    expect(find.text('Гамма'), findsNothing);
  });

  testWidgets('режим счёта: крупные кнопки, живой счётчик, отмена', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final student = await repository.createStudent(name: 'Иванов Иван');

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Иванов Иван'));
    await tester.pumpAndSettle();

    await tester.tap(find.text('Режим счёта'));
    await tester.pumpAndSettle();
    expect(find.text('× 0'), findsNWidgets(4));

    // Кнопка оценки 5 — четвёртая строка.
    final five = find.byIcon(Icons.add_circle_outline).at(3);
    await tester.tap(five);
    await tester.pump();
    await tester.tap(five);
    await tester.pump();
    expect(find.text('× 2'), findsOneWidget);

    // Отмена снимает последнее нажатие.
    await tester.tap(find.text('Отменить'));
    await tester.pump();
    expect(find.text('× 1'), findsOneWidget);

    // Итоговые считаются отдельно.
    await tester.tap(find.text('Итоговые').last);
    await tester.pump();
    expect(find.text('× 0'), findsNWidgets(4));
    await tester.tap(find.byIcon(Icons.add_circle_outline).at(1));
    await tester.pump();
    expect(find.text('× 1'), findsOneWidget);

    // До «Готово» данные не меняются.
    expect((await repository.currentSemester(student.id!))!.reg5, 0);

    await tester.tap(find.text('Готово'));
    await tester.pumpAndSettle();
    final saved = await repository.currentSemester(student.id!);
    expect(saved!.reg5, 1);
    expect(saved.fin3, 1);
  });

  for (final resetFinal in [false, true]) {
    final selected = resetFinal ? 'Итоговые' : 'Обычные';
    final other = resetFinal ? 'Обычные' : 'Итоговые';
    testWidgets('режим счёта: сброс только «$selected»', (tester) async {
      tester.view.physicalSize = const Size(1000, 3200);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final repository = FakeRepository();
      final student = await repository.createStudent(name: 'Иванов Иван');
      final current = (await repository.currentSemester(student.id!))!;
      await repository.saveCurrentSemester(
        current.copyWith(reg2: 1, reg3: 1, reg4: 1, fin2: 1, fin3: 1, fin4: 1),
      );
      await tester.pumpWidget(StudentRatingApp(repository: repository));
      await tester.pumpAndSettle();

      Future<void> tap(String label) async {
        await tester.tap(find.text(label).last);
        await tester.pumpAndSettle();
      }

      await tap('Иванов Иван');
      await tap('Режим счёта');
      await tap(other);
      await tap('5');
      await tap(selected);
      await tap('5');
      await tap('Сбросить');
      expect(find.text('× 0'), findsNWidgets(4));
      expect(find.text('Оценок: 4'), findsOneWidget);

      await tap(other);
      expect(find.text('× 1'), findsNWidgets(4));
      await tap('Отменить');
      expect(find.text('Оценок: 3'), findsOneWidget);

      await tap('Готово');
      final saved = (await repository.currentSemester(student.id!))!;
      expect(saved.reg2, resetFinal ? 1 : 0);
      expect(saved.fin2, resetFinal ? 0 : 1);
    });
  }

  testWidgets('группы: при большом числе все свёрнуты по умолчанию', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    int? firstGroupId;
    for (var i = 1; i <= 5; i++) {
      final group = await repository.createGroup(number: '10$i');
      firstGroupId ??= group.id;
    }
    await repository.createStudent(name: 'Иванов', groupId: firstGroupId);

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    // Пять групп — все свёрнуты, студент внутри не виден.
    expect(find.text('Иванов'), findsNothing);
    expect(find.byTooltip('Развернуть все группы'), findsOneWidget);

    await tester.tap(find.byTooltip('Развернуть все группы'));
    await tester.pumpAndSettle();
    expect(find.text('Иванов'), findsOneWidget);
    expect(find.byTooltip('Свернуть все группы'), findsOneWidget);
  });
}
