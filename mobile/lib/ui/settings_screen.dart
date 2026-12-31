import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';

import '../calc/scale.dart';
import '../data/repository.dart';
import '../util/format.dart';
import 'theme.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({
    super.key,
    required this.repository,
    required this.onChanged,
  });

  final Repository repository;
  final VoidCallback onChanged;

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  static const _thresholdKey = 'threshold';

  final _threshold = TextEditingController();
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _threshold.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final threshold = await widget.repository.getSettingInt(_thresholdKey, 61);
    if (!mounted) return;
    setState(() {
      _threshold.text = '$threshold';
      _loading = false;
    });
  }

  Future<void> _save() async {
    final threshold = int.tryParse(_threshold.text.trim());
    if (threshold == null || threshold < 1 || threshold > 100) {
      setState(() => _error = 'Порог зачёта: целое число от 1 до 100');
      return;
    }
    await widget.repository.setSettingInt(_thresholdKey, threshold);
    if (!mounted) return;
    setState(() => _error = null);
    widget.onChanged();
    ScaffoldMessenger.of(context)
        .showSnackBar(const SnackBar(content: Text('Настройки сохранены')));
  }

  Future<void> _importData() async {
    final files = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['json'],
    );
    if (files.isEmpty) return;
    final file = files.single;

    late List<int> bytes;
    try {
      bytes = await file.readAsBytes();
    } catch (_) {
      _showMessage(
        'Не удалось прочитать файл. Проверьте, что это экспорт приложения.',
      );
      return;
    }

    Map<String, Object?> data;
    try {
      final decoded = jsonDecode(utf8.decode(bytes));
      if (decoded is! Map) throw const FormatException();
      data = Map<String, Object?>.from(decoded);
    } catch (_) {
      _showMessage(
        'Не удалось прочитать файл. Проверьте, что это экспорт приложения.',
      );
      return;
    }

    if (!mounted) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Заменить данные?'),
        content: const Text(
          'Текущие студенты и семестры будут заменены данными из файла.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Отменить'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Заменить'),
          ),
        ],
      ),
    );
    if (confirmed != true) return;

    try {
      await widget.repository.importData(data);
      widget.onChanged();
      await _load();
      _showMessage('Данные импортированы');
    } catch (_) {
      _showMessage('Не удалось импортировать данные. Файл повреждён.');
    }
  }

  void _showMessage(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  void _showScaleTable() {
    final entries = scaleTable.entries.toList()
      ..sort((a, b) => b.key.compareTo(a.key));
    showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Перевод 5 → 100'),
        content: SizedBox(
          width: double.maxFinite,
          height: 420,
          child: ListView.builder(
            itemCount: entries.length,
            itemBuilder: (context, index) {
              final entry = entries[index];
              return Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Row(
                  children: [
                    Expanded(child: Text(formatHundredths(entry.key))),
                    Text('${entry.value}'),
                  ],
                ),
              );
            },
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Закрыть'),
          ),
        ],
      ),
    );
  }

  void _showAbout() {
    showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('О приложении'),
        content: const Text(
          'Рейтинг студента, версия 1.0.\n\n'
          'Среднее по 5-балльной шкале переводится в 100-балльную по '
          'таблице, затем учитывается зачёт и бонусы/штрафы. '
          'Все данные хранятся только на устройстве.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Закрыть'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Настройки')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.fromLTRB(
                screenPadding,
                cardGap,
                screenPadding,
                32,
              ),
              children: [
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Правила', style: theme.textTheme.titleMedium),
                        const SizedBox(height: 12),
                        TextField(
                          controller: _threshold,
                          keyboardType: TextInputType.number,
                          inputFormatters: [
                            FilteringTextInputFormatter.digitsOnly,
                          ],
                          decoration: const InputDecoration(
                            labelText: 'Порог зачёта',
                            helperText:
                                'Зачёт учитывается при балле не меньше порога',
                          ),
                        ),
                        if (_error != null) ...[
                          const SizedBox(height: 8),
                          Text(
                            _error!,
                            style: TextStyle(color: theme.colorScheme.error),
                          ),
                        ],
                        const SizedBox(height: 16),
                        FilledButton(
                          onPressed: _save,
                          child: const Text('Сохранить'),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: cardGap),
                Card(
                  child: Column(
                    children: [
                      ListTile(
                        leading: const Icon(Icons.table_chart_outlined),
                        title: const Text('Таблица 5 → 100'),
                        subtitle: const Text('Посмотреть значения перевода'),
                        onTap: _showScaleTable,
                      ),
                      const Divider(height: 1),
                      ListTile(
                        leading: const Icon(Icons.upload_file_outlined),
                        title: const Text('Импорт данных'),
                        subtitle: const Text('Заменить данные из JSON-файла'),
                        onTap: _importData,
                      ),
                      const Divider(height: 1),
                      ListTile(
                        leading: const Icon(Icons.info_outline),
                        title: const Text('О приложении'),
                        onTap: _showAbout,
                      ),
                    ],
                  ),
                ),
              ],
            ),
    );
  }
}
