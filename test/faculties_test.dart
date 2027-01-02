import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/ui/app.dart';

import 'support/fake_repository.dart';

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

Future<void> _openDirectory(
  WidgetTester tester,
  FakeRepository repository,
) async {
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(StudentRatingApp(repository: repository));
  await tester.pumpAndSettle();
  await _tap(tester, find.text('Настройки'));
  await _tap(tester, find.text('Справочник факультетов'));
}

Future<void> _backToStudents(WidgetTester tester) async {
  await tester.pageBack();
  await tester.pumpAndSettle();
  await _tap(tester, find.text('Студенты'));
}

void main() {
  testWidgets(
    'новый факультет из настроек доступен в группе и карточке студента',
    (tester) async {
      final repository = FakeRepository();
      await _openDirectory(tester, repository);
      for (final short in ['ЛЕЧ', 'ПЕД', 'Стом', 'МБФ', 'МПД', 'Фарм']) {
        expect(find.text(short), findsOneWidget);
      }
      expect(find.text('Сестринское дело'), findsNothing);
      expect(find.text('СД'), findsNothing);
      await _tap(tester, find.text('Добавить факультет'));
      final name = find.widgetWithText(TextField, 'Полное название');
      final short = find.widgetWithText(TextField, 'Сокращение');
      await tester.enterText(name, ' Клиническая психология ');
      await _tap(tester, find.text('Сохранить'));
      expect(find.text('Введите сокращение'), findsOneWidget);
      await tester.enterText(short, ' пед ');
      await _tap(tester, find.text('Сохранить'));
      expect(find.text('Это сокращение уже занято'), findsOneWidget);
      await tester.enterText(short, ' КлП ');
      await _tap(tester, find.text('Сохранить'));
      expect(find.text('КлП'), findsOneWidget);

      await _backToStudents(tester);
      await _tap(tester, find.text('Добавить группу').first);
      await tester.enterText(
        find.widgetWithText(TextField, 'Номер группы'),
        '311',
      );
      await _tap(tester, find.byType(DropdownButtonFormField<String>));
      expect(find.text('СД'), findsNothing);
      expect(find.text('Сестринское дело'), findsNothing);
      expect(find.textContaining('Свой вариант'), findsNothing);
      expect(find.text('Свой факультет'), findsNothing);
      await _tap(tester, find.text('КлП').last);
      await _tap(tester, find.text('Сохранить'));
      expect(
        (await repository.listGroups()).single.faculty,
        'Клиническая психология',
      );
      await _tap(tester, find.text('Добавить студента'));
      await _tap(tester, find.text('Сохранить'));
      tester.view.physicalSize = const Size(320, 720);
      await tester.pumpAndSettle();
      final badge = find.widgetWithText(Chip, '311 гр. · 1 курс · КлП');
      final label = find.descendant(
        of: badge,
        matching: find.text('311 гр. · 1 курс · КлП'),
      );
      expect(badge, findsOneWidget);
      expect(find.widgetWithText(Chip, '№ 1'), findsOneWidget);
      expect(tester.widget<Text>(label).maxLines, 1);
      expect(
        tester.getRect(badge).contains(tester.getBottomRight(label)),
        isTrue,
      );
      expect(
        (await repository.listStudents()).single.faculty,
        'Клиническая психология',
      );
    },
  );

  testWidgets(
    'новое сокращение видно у существующего студента и при изменении группы',
    (tester) async {
      final repository = FakeRepository();
      final group = await repository.createGroup(
        number: '202',
        course: 2,
        faculty: 'Лечебное дело',
      );
      await repository.createStudent(name: 'Петров', groupId: group.id);
      await _openDirectory(tester, repository);
      await _tap(tester, find.text('ЛЕЧ'));
      await tester.enterText(
        find.widgetWithText(TextField, 'Сокращение'),
        'ЛФ',
      );
      await _tap(tester, find.text('Сохранить'));
      await _tap(tester, find.byTooltip('Удалить ПЕД'));
      await _tap(tester, find.text('Удалить'));
      expect(find.text('ПЕД'), findsNothing);

      await _backToStudents(tester);
      final search = find.byType(TextField);
      await tester.enterText(search, 'лф');
      await tester.pumpAndSettle();
      await _tap(tester, find.text('Петров'));
      expect(find.text('202 гр. · 2 курс · ЛФ'), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tester.enterText(search, '');
      await tester.pumpAndSettle();
      await _tap(tester, find.byType(PopupMenuButton<String>).first);
      await _tap(tester, find.text('Изменить'));
      expect(find.text('ЛФ'), findsOneWidget);
      await _tap(tester, find.byType(DropdownButtonFormField<String>));
      expect(find.text('ПЕД'), findsNothing);
      await _tap(tester, find.text('Стом').last);
      await _tap(tester, find.text('Сохранить'));
      await _tap(tester, find.text('Петров'));
      expect(find.text('202 гр. · 2 курс · Стом'), findsOneWidget);
    },
  );

  testWidgets(
    'старый факультет сохраняется в группе и не предлагается для новых групп',
    (tester) async {
      final repository = FakeRepository();
      await repository.createGroup(number: '101', faculty: 'Сестринское дело');
      await tester.pumpWidget(StudentRatingApp(repository: repository));
      await tester.pumpAndSettle();
      await _tap(tester, find.byType(PopupMenuButton<String>).first);
      await _tap(tester, find.text('Изменить'));
      expect(find.text('Сестринское дело'), findsOneWidget);
      await tester.enterText(
        find.widgetWithText(TextField, 'Номер группы'),
        '102',
      );
      await _tap(tester, find.text('Сохранить'));
      final group = (await repository.listGroups()).single;
      expect(group.number, '102');
      expect(group.faculty, 'Сестринское дело');

      await _tap(tester, find.text('Добавить группу'));
      await _tap(tester, find.byType(DropdownButtonFormField<String>));
      expect(find.text('Сестринское дело'), findsNothing);
      expect(find.textContaining('Свой вариант'), findsNothing);
    },
  );

  testWidgets('при пустом справочнике есть подсказка про настройки', (
    tester,
  ) async {
    final repository = FakeRepository();
    for (final faculty in await repository.listFaculties()) {
      await repository.deleteFaculty(faculty);
    }
    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();
    await _tap(tester, find.text('Добавить группу').first);
    expect(
      find.text('Сначала добавьте факультет в настройках.'),
      findsOneWidget,
    );
    expect(find.byType(AlertDialog), findsNothing);
  });

  testWidgets(
    'при правке ФИО сохраняются прежние группа и факультет без ссылки на группу',
    (tester) async {
      final repository = FakeRepository();
      await repository.createStudent(
        name: 'Иванов',
        group: '302',
        faculty: 'Медико-профилактическое дело',
      );
      await tester.pumpWidget(StudentRatingApp(repository: repository));
      await tester.pumpAndSettle();
      await _tap(tester, find.text('Иванов'));
      expect(find.text('302 гр. · МПД'), findsOneWidget);
      await _tap(tester, find.byTooltip('Изменить данные'));
      await tester.enterText(
        find.widgetWithText(TextField, 'ФИО'),
        'Иванов Иван',
      );
      await _tap(tester, find.text('Сохранить'));
      expect(find.text('Иванов Иван'), findsOneWidget);
      expect(find.text('302 гр. · МПД'), findsOneWidget);
      final saved = (await repository.listStudents()).single;
      expect(saved.faculty, 'Медико-профилактическое дело');
      expect(saved.group, '302');
    },
  );

  testWidgets(
    'при выходе из группы факультет этой группы исчезает из карточки',
    (tester) async {
      final repository = FakeRepository();
      final group = await repository.createGroup(
        number: '107',
        faculty: 'Педиатрия',
      );
      await repository.createStudent(
        name: 'Петров',
        journalNumber: '9',
        groupId: group.id,
      );
      await tester.pumpWidget(StudentRatingApp(repository: repository));
      await tester.pumpAndSettle();
      await _tap(tester, find.text('Петров'));
      expect(find.text('107 гр. · 1 курс · ПЕД'), findsOneWidget);
      expect(find.widgetWithText(Chip, '№ 9'), findsOneWidget);
      await _tap(tester, find.byTooltip('Изменить данные'));
      await _tap(tester, find.byType(DropdownButtonFormField<int?>));
      await _tap(tester, find.text('Без группы').last);
      await _tap(tester, find.text('Сохранить'));
      expect(find.byType(Chip), findsOneWidget);
      expect(find.widgetWithText(Chip, '№ 9'), findsOneWidget);
      final saved = (await repository.listStudents()).single;
      expect(saved.groupId, isNull);
      expect(saved.group, isEmpty);
      expect(saved.faculty, isEmpty);
    },
  );
}
