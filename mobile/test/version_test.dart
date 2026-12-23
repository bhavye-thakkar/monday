// The app knows its own version (2026-12-23): 0.3.12 called itself 0.3.6, so the PC's older 0.3.7 was offered as an update.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';

void main() {
  test('the version the app names is the one it is built with', () {
    final line = File('pubspec.yaml').readAsLinesSync().firstWhere((l) => l.startsWith('version:'));
    expect(line, 'version: $kAppVersion+$kAppBuild');
  });
}
