import 'package:flutter_test/flutter_test.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';
import 'package:student_rating/data/app_database.dart';
import 'package:student_rating/data/repository.dart';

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
}
