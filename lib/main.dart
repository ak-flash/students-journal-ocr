import 'package:material_ui/material_ui.dart';

import 'data/app_database.dart';
import 'data/repository.dart';
import 'ui/app.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final repository = Repository(AppDatabase.instance);
  runApp(StudentRatingApp(repository: repository));
}
