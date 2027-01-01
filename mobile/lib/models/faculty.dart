/// В группах и у студентов хранится полное название факультета.
class Faculty {
  const Faculty(this.name, this.shortName);

  final String name;
  final String shortName;

  // В старых группах могли вручную указать как название, так и сокращение.
  bool matches(String value) {
    final key = value.trim().toLowerCase();
    return key.isNotEmpty &&
        (key == name.toLowerCase() || key == shortName.toLowerCase());
  }
}

const defaultFaculties = [
  Faculty('Лечебное дело', 'ЛЕЧ'),
  Faculty('Педиатрия', 'ПЕД'),
  Faculty('Стоматология', 'Стом'),
  Faculty('Медико-биологический факультет', 'МБФ'),
  Faculty('Медико-профилактическое дело', 'МПД'),
  Faculty('Фармация', 'Фарм'),
];

extension FacultyDirectory on Iterable<Faculty> {
  Faculty? findFaculty(String value) =>
      where((f) => f.matches(value)).firstOrNull;

  String shortNameFor(String value) =>
      findFaculty(value)?.shortName ?? value.trim();

  /// В названиях групп у педиатров и стоматологов свои сокращения.
  String? groupCodeFor(String value) {
    final faculty = findFaculty(value);
    return switch ((faculty?.name ?? value).trim().toLowerCase()) {
      'педиатрия' || 'педиатрический факультет' || 'пед' || 'п' => 'П',
      'стоматология' || 'стоматологический факультет' || 'стом' || 'ст' => 'Ст',
      _ => faculty?.shortName,
    };
  }

  String? validateFaculty(Faculty value, {Faculty? previous}) {
    if (value.name.isEmpty) return 'Введите полное название';
    if (value.shortName.isEmpty) return 'Введите сокращение';
    final others = where((f) => f.name != previous?.name);
    if (others.findFaculty(value.name) != null) {
      return 'Такое название уже есть в справочнике';
    }
    if (others.findFaculty(value.shortName) != null) {
      return 'Это сокращение уже занято';
    }
    return null;
  }
}
