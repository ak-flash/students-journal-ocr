import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import 'settings_screen.dart';
import 'students_screen.dart';
import 'summary_screen.dart';
import 'theme.dart';

class StudentRatingApp extends StatelessWidget {
  const StudentRatingApp({super.key, required this.repository});

  final Repository repository;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Рейтинг студента',
      debugShowCheckedModeBanner: false,
      theme: buildTheme(Brightness.light),
      darkTheme: buildTheme(Brightness.dark),
      home: HomeShell(repository: repository),
    );
  }
}

class HomeShell extends StatefulWidget {
  const HomeShell({super.key, required this.repository});

  final Repository repository;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _index = 0;
  int _revision = 0;

  void _bumpRevision() {
    if (!mounted) return;
    setState(() => _revision++);
  }

  @override
  Widget build(BuildContext context) {
    final screens = [
      StudentsScreen(
        repository: widget.repository,
        onChanged: _bumpRevision,
        refreshToken: _revision,
      ),
      SummaryScreen(
        key: ValueKey('summary-$_revision'),
        repository: widget.repository,
      ),
      SettingsScreen(repository: widget.repository, onChanged: _bumpRevision),
    ];

    return Scaffold(
      body: IndexedStack(index: _index, children: screens),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: (index) {
          setState(() => _index = index);
          if (index != 0) _bumpRevision();
        },
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.people_outline),
            selectedIcon: Icon(Icons.people),
            label: 'Студенты',
          ),
          NavigationDestination(
            icon: Icon(Icons.table_chart_outlined),
            selectedIcon: Icon(Icons.table_chart),
            label: 'Сводка',
          ),
          NavigationDestination(
            icon: Icon(Icons.settings_outlined),
            selectedIcon: Icon(Icons.settings),
            label: 'Настройки',
          ),
        ],
      ),
    );
  }
}
