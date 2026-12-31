import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';
import 'package:student_rating/ui/summary_screen.dart';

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
    final fields = find.byType(TextField);
    await tester.enterText(fields.at(1), '70');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('85,00'), findsWidgets);

    // Бонус +5.
    await tester.enterText(fields.at(2), '5');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('90,00'), findsWidgets);

    // Прошлый семестр с итогом 80.
    await tester.tap(find.text('Добавить'));
    await tester.pump(const Duration(milliseconds: 500));
    final dialogFields = find.descendant(
      of: find.byType(AlertDialog),
      matching: find.byType(TextField),
    );
    await tester.enterText(dialogFields.at(0), '2025/2026');
    await tester.enterText(dialogFields.at(1), '80');
    await tester.tap(find.text('Сохранить'));
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.text('Общий рейтинг'), findsOneWidget);
    expect(find.text('85,00'), findsWidgets);

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.credit, 70);
    expect(saved.bonusH, 500);
    expect(saved.hasNb, isFalse);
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
    await repository.saveCurrentSemester(current!.copyWith(credit: 80));

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Петров Пётр'));
    await tester.pumpAndSettle();

    // Зачёт сдан, а Нб ещё нет — предупреждения нет.
    expect(find.text('Зачёт сдан'), findsOneWidget);
    expect(find.text('Есть Нб'), findsOneWidget);
    expect(find.textContaining('Итог в зачётку ставить нельзя'), findsNothing);

    // Включаем «Есть Нб» в карточке оценок.
    await tester.scrollUntilVisible(
      find.text('Есть Нб'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.tap(find.text('Есть Нб'));
    await tester.pump(const Duration(milliseconds: 500));

    // Предупреждение в карточке зачёта.
    expect(
      find.textContaining('Итог в зачётку ставить нельзя'),
      findsOneWidget,
    );

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.hasNb, isTrue);

    // Возврат в список: карточка помечена Нб.
    await tester.pageBack();
    await tester.pumpAndSettle();
    expect(find.text('Есть Нб · в зачётку нельзя'), findsOneWidget);
    expect(find.text('предварительный'), findsOneWidget);
  });

  testWidgets('бонус и штраф вручную: без лимита, предупреждение при > 10', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 3200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    final student = await repository.createStudent(name: 'Сидоров');
    await repository.saveCurrentSemester(
      (await repository.currentSemester(student.id!))!
          .copyWith(reg5: 2, credit: 80),
    );

    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Сидоров'));
    await tester.pumpAndSettle();

    final fields = find.byType(TextField);
    await tester.enterText(fields.at(2), '15');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byTooltip('Проверьте значение'), findsOneWidget);
    expect(find.textContaining('Обычно бонус'), findsNothing);

    // Текст показывается только по нажатию на иконку.
    await tester.tap(find.byTooltip('Проверьте значение'));
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.text('Обычно бонус не больше 10.'), findsOneWidget);
    await tester.tap(find.text('Понятно'));
    await tester.pump(const Duration(milliseconds: 500));

    await tester.enterText(fields.at(3), '12.5');
    await tester.pump(const Duration(milliseconds: 500));
    expect(find.byTooltip('Проверьте значение'), findsNWidgets(2));

    final saved = await repository.currentSemester(student.id!);
    expect(saved!.bonusH, 1500);
    expect(saved.penaltyH, 1250);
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
    expect(find.text('Нет студентов'), findsOneWidget);

    await tester.tap(find.text('Добавить студента').first);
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
    expect(find.text('Студентов: 1'), findsOneWidget);
    final savedStudent = (await repository.listStudents()).single;
    expect(savedStudent.groupId, isNotNull);
    expect(savedStudent.group, '101');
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
    expect(find.text('№ в журнале: 7'), findsOneWidget);

    await tester.pageBack();
    await tester.pumpAndSettle();
    await tester.tap(find.text('Сводка'));
    await tester.pumpAndSettle();
    expect(find.text('101'), findsWidgets);
    expect(find.text('№ 7'), findsOneWidget);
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

    // В группе есть студент с Нб — группа подсвечена счётчиком.
    expect(find.text('Нб: 1'), findsOneWidget);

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
        home: SummaryScreen(repository: repository, groupId: g1.id),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Сводка · 101'), findsOneWidget);
    expect(find.text('Альфа'), findsOneWidget);
    expect(find.text('Гамма'), findsNothing);
  });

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
