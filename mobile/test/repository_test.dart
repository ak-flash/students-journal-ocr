import 'package:flutter_test/flutter_test.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:student_rating/data/app_database.dart';
import 'package:student_rating/data/repository.dart';
import 'package:student_rating/models/faculty.dart';

void main() {
  setUpAll(() {
    sqfliteFfiInit();
    databaseFactory = databaseFactoryFfi;
  });

  setUp(() async {
    await AppDatabase.instance.close();
    final path = p.join(await getDatabasesPath(), 'student_rating.db');
    await databaseFactory.deleteDatabase(path);
  });

  test('экспорт и импорт JSON сохраняет данные', () async {
    final repository = Repository(AppDatabase.instance);
    final created = await repository.createStudent(
      name: 'Петров Пётр',
      journalNumber: '15',
      group: '202',
    );
    final current = await repository.currentSemester(created.id!);
    await repository.saveCurrentSemester(
      current!.copyWith(reg5: 3, credit: 80, bonusH: 250, hasNb: true),
    );
    await repository.addPreviousSemester(created.id!, 'Прошлый', 7500);

    final backup = await repository.exportData();
    await repository.clearAll();
    expect(await repository.listStudents(), isEmpty);

    await repository.importData(backup);
    final students = await repository.listStudents();
    expect(students, hasLength(1));
    expect(students.single.name, 'Петров Пётр');
    expect(students.single.journalNumber, '15');

    final semesters = await repository.semesters(students.single.id!);
    expect(semesters, hasLength(2));
    final restored = semesters.firstWhere((s) => s.isCurrent);
    expect(restored.reg5, 3);
    expect(restored.credit, 80);
    expect(restored.bonusH, 250);
    expect(restored.hasNb, isTrue);
  });

  test('справочник сохраняется при перезапуске и переносе данных', () async {
    final repository = Repository(AppDatabase.instance);
    final faculties = await repository.listFaculties();
    final pediatrics = faculties.findFaculty('пед')!;
    expect(pediatrics.name, 'Педиатрия');
    await repository.setSettingInt('threshold', 75);
    await expectLater(
      repository.saveFaculty(const Faculty('Клиническая психология', '  ')),
      throwsArgumentError,
    );
    await repository.saveFaculty(
      const Faculty('Клиническая психология', 'КлП'),
    );
    expect(await repository.deleteFaculty(pediatrics), isTrue);
    await AppDatabase.instance.close();
    final backup = await repository.exportData();

    await repository.clearAll();
    expect((await repository.listFaculties()).findFaculty('ПЕД'), isNotNull);
    await repository.importData(backup);
    final restored = await repository.listFaculties();
    expect(restored.findFaculty('ПЕД'), isNull);
    expect(restored.shortNameFor('Клиническая психология'), 'КлП');
    expect(await repository.getSettingInt('threshold', 61), 75);
  });

  test('старые названия и сокращения учитываются при переименовании', () async {
    final repository = Repository(AppDatabase.instance);
    final group = await repository.createGroup(
      number: '305',
      faculty: ' стом ',
    );
    await repository.createStudent(name: 'Иванов', groupId: group.id);
    await repository.createStudent(name: 'Петров', faculty: 'СТОМАТОЛОГИЯ');
    await repository.createGroup(number: '306', faculty: 'Сестринское дело');
    final legacyBackup = await repository.exportData();
    await repository.importData(legacyBackup);

    final faculties = await repository.listFaculties();
    expect(faculties, hasLength(defaultFaculties.length));
    expect(faculties.findFaculty('Сестринское дело'), isNull);
    final dentistry = faculties.findFaculty('Стоматология')!;
    expect(dentistry.shortName, 'Стом');
    expect(await repository.deleteFaculty(dentistry), isFalse);
    const renamed = Faculty('Стоматологический факультет', 'СТ');
    await repository.saveFaculty(renamed, previous: dentistry);
    final groups = await repository.listGroups();
    expect(groups.first.faculty, renamed.name);
    expect(groups.last.faculty, 'Сестринское дело');
    final students = await repository.listStudents();
    expect(students.map((s) => s.faculty), everyElement(renamed.name));

    const custom = Faculty('Сестринское дело', 'СД');
    expect(faculties.shortNameFor(custom.name), custom.name);
    await repository.saveFaculty(custom);
    final saved = await repository.listFaculties();
    expect(saved.shortNameFor(custom.name), 'СД');
    expect(saved.shortNameFor(renamed.name), 'СТ');
    expect(saved.findFaculty('Стом'), isNull);
  });

  test('ошибка в справочнике при импорте не стирает данные', () async {
    final repository = Repository(AppDatabase.instance);
    await repository.createGroup(number: '115');
    await expectLater(
      repository.importData({
        'settings': [
          {'key': 'faculties', 'value': '{"А":"ЛЕЧ","Б":"леч"}'},
        ],
      }),
      throwsFormatException,
    );
    expect((await repository.listGroups()).single.number, '115');
  });
}
