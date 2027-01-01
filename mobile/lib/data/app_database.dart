import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';

/// Локальная база приложения (SQLite, офлайн).
class AppDatabase {
  AppDatabase._();

  static final AppDatabase instance = AppDatabase._();

  Database? _database;

  Future<Database> get database async {
    final existing = _database;
    if (existing != null) return existing;
    final path = p.join(await getDatabasesPath(), 'student_rating.db');
    final db = await openDatabase(
      path,
      version: 5,
      onConfigure: (db) async {
        await db.execute('PRAGMA foreign_keys = ON');
      },
      onUpgrade: (db, oldVersion, newVersion) async {
        if (oldVersion < 2) {
          await db.execute(
            'ALTER TABLE semesters ADD COLUMN has_nb INTEGER NOT NULL DEFAULT 0',
          );
        }
        if (oldVersion < 3) {
          await db.delete(
            'settings',
            where: 'key IN (?, ?)',
            whereArgs: ['bonus_limit_h', 'penalty_limit_h'],
          );
        }
        if (oldVersion < 4) {
          await db.execute('''
            CREATE TABLE study_groups (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              faculty TEXT NOT NULL DEFAULT '',
              course INTEGER NOT NULL DEFAULT 1,
              number TEXT NOT NULL DEFAULT '',
              year TEXT NOT NULL DEFAULT '',
              created_at INTEGER NOT NULL
            )
          ''');
          await db.execute('ALTER TABLE students ADD COLUMN group_id INTEGER');
          await db.execute(
            'ALTER TABLE semesters ADD COLUMN updated_at INTEGER',
          );
          // Переносим старые текстовые группы в справочник.
          final names = await db.rawQuery(
            "SELECT DISTINCT group_name, faculty FROM students "
            "WHERE TRIM(group_name) <> ''",
          );
          for (final row in names) {
            final number = (row['group_name'] as String).trim();
            final faculty = (row['faculty'] as String? ?? '').trim();
            final groupId = await db.insert('study_groups', {
              'faculty': faculty,
              'course': 1,
              'number': number,
              'year': '',
              'created_at': DateTime.now().millisecondsSinceEpoch,
            });
            await db.update(
              'students',
              {'group_id': groupId},
              where: 'group_name = ? AND faculty = ?',
              whereArgs: [row['group_name'], row['faculty']],
            );
          }
        }
        if (oldVersion < 5) {
          await db.execute(
            "ALTER TABLE students ADD COLUMN journal_number TEXT NOT NULL DEFAULT ''",
          );
        }
      },
      onCreate: (db, version) async {
        await db.execute('''
          CREATE TABLE study_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            faculty TEXT NOT NULL DEFAULT '',
            course INTEGER NOT NULL DEFAULT 1,
            number TEXT NOT NULL DEFAULT '',
            year TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL
          )
        ''');
        await db.execute('''
          CREATE TABLE students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            journal_number TEXT NOT NULL DEFAULT '',
            group_name TEXT NOT NULL DEFAULT '',
            faculty TEXT NOT NULL DEFAULT '',
            group_id INTEGER,
            created_at INTEGER NOT NULL
          )
        ''');
        await db.execute('''
          CREATE TABLE semesters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            is_current INTEGER NOT NULL DEFAULT 0,
            reg2 INTEGER NOT NULL DEFAULT 0,
            reg3 INTEGER NOT NULL DEFAULT 0,
            reg4 INTEGER NOT NULL DEFAULT 0,
            reg5 INTEGER NOT NULL DEFAULT 0,
            fin2 INTEGER NOT NULL DEFAULT 0,
            fin3 INTEGER NOT NULL DEFAULT 0,
            fin4 INTEGER NOT NULL DEFAULT 0,
            fin5 INTEGER NOT NULL DEFAULT 0,
            base_override_h INTEGER,
            credit INTEGER,
            bonus_h INTEGER NOT NULL DEFAULT 0,
            penalty_h INTEGER NOT NULL DEFAULT 0,
            final_h INTEGER,
            has_nb INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER,
            FOREIGN KEY (student_id) REFERENCES students (id) ON DELETE CASCADE
          )
        ''');
        await db.execute(
          'CREATE INDEX idx_semesters_student ON semesters (student_id)',
        );
        await db.execute('''
          CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
          )
        ''');
      },
    );
    _database = db;
    return db;
  }

  Future<void> close() async {
    await _database?.close();
    _database = null;
  }
}
