import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:student_rating/models/faculty.dart';
import 'package:student_rating/models/student.dart';
import 'package:student_rating/ui/app.dart';

import 'support/fake_repository.dart';

void main() {
  const pediatrics = StudyGroup(
    faculty: 'Педиатрический факультет',
    course: 3,
    number: '1',
    year: '2026/2027',
  );

  test('год поступления и номер группы на курсе', () {
    for (final number in ['1', '01', '301']) {
      final group = pediatrics.copyWith(number: number);
      expect(group.fullName(defaultFaculties), 'сП24-01');
      expect(group.title, number);
    }
    final dentistry = pediatrics.copyWith(
      faculty: 'Стоматологический факультет',
      course: 4,
      number: '11',
    );
    expect(dentistry.fullName(defaultFaculties), 'сСт23-11');
    expect(
      dentistry
          .copyWith(faculty: ' стом ', year: '2025/2026')
          .fullName(defaultFaculties),
      'сСт22-11',
    );
  });

  test('у добавленного факультета используется сокращение из справочника', () {
    const faculty = Faculty('Клиническая психология', 'КлП');
    final group = pediatrics.copyWith(faculty: faculty.name);
    expect(group.fullName([faculty]), 'сКлП24-01');
    expect(group.fullName(defaultFaculties), isNull);
  });

  test(
    'при неполных данных или готовом названии остаётся исходный заголовок',
    () {
      for (final group in [
        pediatrics.copyWith(year: ''),
        pediatrics.copyWith(faculty: ''),
        pediatrics.copyWith(number: 'сП24-01'),
      ]) {
        expect(group.fullName(defaultFaculties), isNull);
        expect(group.title, group.number);
      }
    },
  );

  testWidgets('название рядом с номером группы и поиск по названию', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 720);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final repository = FakeRepository();
    await repository.createGroup(
      faculty: 'Педиатрия',
      course: 3,
      number: '301',
      year: '2026/2027',
    );
    await repository.createGroup(
      faculty: 'Стоматология',
      course: 4,
      number: '411',
      year: '2026/2027',
    );
    await tester.pumpWidget(StudentRatingApp(repository: repository));
    await tester.pumpAndSettle();

    for (final (number, name) in [('301', 'сП24-01'), ('411', 'сСт23-11')]) {
      final title = tester.getRect(find.text(number));
      final label = tester.getRect(find.text(name));
      expect(label.left, greaterThan(title.right));
      expect(label.center.dy, closeTo(title.center.dy, 1));
    }
    await tester.tap(find.text('сСт23-11'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Развернуть группу'), findsOneWidget);
    expect(find.text('сСт23-11'), findsOneWidget);

    await tester.enterText(find.byType(TextField), 'сст23-11');
    await tester.pumpAndSettle();
    expect(find.text('411'), findsOneWidget);
    expect(find.text('301'), findsNothing);
  });
}
