import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import 'scale_table_screen.dart';
import 'settings_screen.dart';
import 'students_screen.dart';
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
      StudentsScreen(repository: widget.repository, refreshToken: _revision),
      const ScaleTableScreen(),
      SettingsScreen(repository: widget.repository, onChanged: _bumpRevision),
    ];

    return Scaffold(
      body: IndexedStack(index: _index, children: screens),
      bottomNavigationBar: LayoutBuilder(builder: _buildNavigationBar),
    );
  }

  Widget _buildNavigationBar(BuildContext context, BoxConstraints constraints) {
    const destinations = [
      NavigationDestination(
        icon: Icon(Icons.people_outline),
        selectedIcon: Icon(Icons.people),
        label: 'Студенты',
      ),
      NavigationDestination(
        icon: Icon(Icons.table_chart_outlined),
        selectedIcon: Icon(Icons.table_chart),
        label: 'Табл. 5-100',
        tooltip: 'Перевод 5 → 100',
      ),
      NavigationDestination(
        icon: Icon(Icons.settings_outlined),
        selectedIcon: Icon(Icons.settings),
        label: 'Настройки',
      ),
    ];

    // Общий размер подписей ограничиваем по самой широкой строке.
    final style = Theme.of(context).textTheme.labelMedium!;
    final labelWidth = TextPainter.computeWidth(
      text: TextSpan(
        text: destinations.map((d) => d.label).join('\n'),
        style: MediaQuery.boldTextOf(context)
            ? style.copyWith(fontWeight: FontWeight.bold)
            : style,
      ),
      textDirection: Directionality.of(context),
    );
    final safeArea = constraints.deflate(MediaQuery.paddingOf(context));
    final tabWidth = safeArea.maxWidth / destinations.length;
    const labelGap = 4.0;
    return MediaQuery.withClampedTextScaling(
      maxScaleFactor: (tabWidth - labelGap).clamp(0.0, tabWidth) / labelWidth,
      child: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: (index) {
          if (_index == index) return;
          FocusScope.of(context).unfocus();
          setState(() => _index = index);
        },
        destinations: destinations,
      ),
    );
  }
}
