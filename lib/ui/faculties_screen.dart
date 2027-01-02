import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../data/repository.dart';
import '../models/faculty.dart';
import 'theme.dart';

class FacultiesScreen extends StatefulWidget {
  const FacultiesScreen({super.key, required this.repository});

  final Repository repository;

  @override
  State<FacultiesScreen> createState() => _FacultiesScreenState();
}

class _FacultiesScreenState extends State<FacultiesScreen> {
  List<Faculty>? _faculties;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final faculties = await widget.repository.listFaculties();
    if (mounted) setState(() => _faculties = faculties);
  }

  Future<void> _edit([Faculty? faculty]) async {
    final draft = await showDialog<Faculty>(
      context: context,
      builder: (_) => _FacultyDialog(faculties: _faculties!, faculty: faculty),
    );
    if (draft == null || !mounted) return;
    await widget.repository.saveFaculty(draft, previous: faculty);
    if (mounted) await _load();
  }

  Future<void> _delete(Faculty faculty) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        scrollable: true,
        title: const Text('Удалить факультет?'),
        content: Text(
          '«${faculty.name}» исчезнет из списка при создании группы.',
        ),
        actions: [
          DialogActions(
            children: [
              TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Отменить'),
              ),
              FilledButton(
                onPressed: () => Navigator.pop(context, true),
                child: const Text('Удалить'),
              ),
            ],
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final deleted = await widget.repository.deleteFaculty(faculty);
    if (!mounted) return;
    if (deleted) {
      await _load();
    } else {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            'Сначала замените «${faculty.shortName}» в данных групп и студентов.',
          ),
        ),
      );
    }
  }

  Widget _facultyTile(Faculty faculty) {
    final theme = Theme.of(context);
    return ListTile(
      title: Text(
        faculty.shortName,
        style: theme.textTheme.titleMedium?.copyWith(
          color: theme.colorScheme.primary,
          fontWeight: FontWeight.w600,
        ),
      ),
      subtitle: Text(faculty.name),
      onTap: () => _edit(faculty),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          IconButton(
            tooltip: 'Изменить ${faculty.shortName}',
            icon: const Icon(Icons.edit_outlined),
            onPressed: () => _edit(faculty),
          ),
          IconButton(
            tooltip: 'Удалить ${faculty.shortName}',
            icon: const Icon(Icons.delete_outline),
            onPressed: () => _delete(faculty),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final faculties = _faculties;
    return Scaffold(
      appBar: AppBar(title: const Text('Факультеты')),
      floatingActionButton: faculties == null
          ? null
          : FloatingActionButton.extended(
              onPressed: _edit,
              icon: const Icon(Icons.add),
              label: const Text('Добавить факультет'),
            ),
      body: faculties == null
          ? const Center(child: CircularProgressIndicator())
          : faculties.isEmpty
          ? const Center(child: Text('В справочнике пока нет факультетов.'))
          : ListView(
              padding: const EdgeInsets.fromLTRB(
                screenPadding,
                cardGap,
                screenPadding,
                96,
              ),
              children: [
                Card(
                  clipBehavior: Clip.antiAlias,
                  child: Column(
                    children: [
                      for (final faculty in faculties) ...[
                        if (faculty != faculties.first)
                          const Divider(height: 1),
                        _facultyTile(faculty),
                      ],
                    ],
                  ),
                ),
              ],
            ),
    );
  }
}

class _FacultyDialog extends StatefulWidget {
  const _FacultyDialog({required this.faculties, this.faculty});

  final List<Faculty> faculties;
  final Faculty? faculty;

  @override
  State<_FacultyDialog> createState() => _FacultyDialogState();
}

class _FacultyDialogState extends State<_FacultyDialog> {
  late final _name = TextEditingController(text: widget.faculty?.name);
  late final _shortName = TextEditingController(
    text: widget.faculty?.shortName,
  );
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _shortName.dispose();
    super.dispose();
  }

  void _submit() {
    final faculty = Faculty(_name.text.trim(), _shortName.text.trim());
    final error = widget.faculties.validateFaculty(
      faculty,
      previous: widget.faculty,
    );
    if (error != null) {
      setState(() => _error = error);
      return;
    }
    Navigator.pop(context, faculty);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      scrollable: true,
      insetPadding: const EdgeInsets.all(screenPadding),
      title: Text(
        widget.faculty == null ? 'Новый факультет' : 'Изменить факультет',
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          TextField(
            controller: _name,
            autofocus: widget.faculty == null,
            minLines: 1,
            maxLines: 3,
            inputFormatters: [FilteringTextInputFormatter.singleLineFormatter],
            textCapitalization: TextCapitalization.sentences,
            textInputAction: TextInputAction.next,
            decoration: const InputDecoration(labelText: 'Полное название'),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _shortName,
            textCapitalization: TextCapitalization.sentences,
            decoration: const InputDecoration(
              labelText: 'Сокращение',
              hintText: 'Например, ЛЕЧ',
            ),
            onSubmitted: (_) => _submit(),
          ),
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(
              _error!,
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ],
        ],
      ),
      actions: [
        DialogActions(
          children: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('Отменить'),
            ),
            FilledButton(onPressed: _submit, child: const Text('Сохранить')),
          ],
        ),
      ],
    );
  }
}
