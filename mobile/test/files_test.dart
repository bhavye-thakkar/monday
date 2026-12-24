// Downloads from the PC (2026-11-30, the owner: "if we want we can download it too from our phone"): the PC's files (where to start, a
// folder, a file kept in Downloads/Monday) and the phone app's own new version from the PC, handed to Android's installer.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/files_page.dart';
import 'package:monday_companion/ui/settings_page.dart';
import 'package:provider/provider.dart';

class _FakePc extends RemoteApi {
  _FakePc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final downloads = <String>[];
  ApiException? away; // the PC isn't there now
  Map<String, dynamic> app = {'version': '0.3.7', 'build': kAppBuild + 1, 'size': 3};
  int appDownloads = 0;

  @override
  Future<Map<String, dynamic>> files([String? path]) async => away != null
      ? throw away!
      : path == null
      ? {
          'roots': [
            {'name': "Monday's files", 'path': r'E:\.monday'},
            {'name': 'E:', 'path': r'E:\'},
          ]
        }
      : {
          'path': path,
          'parent': null,
          'more': 0,
          'entries': [
            {'name': 'documents', 'path': '$path\\documents', 'dir': true, 'size': null, 'modified': 0},
            {'name': 'report.docx', 'path': '$path\\report.docx', 'dir': false, 'size': 2048, 'modified': 0},
          ]
        };

  @override
  Future<void> download(String path, File to, {void Function(int got, int? total)? progress}) async {
    downloads.add(path);
    to.writeAsBytesSync([1, 2, 3, 4]); // (sync: the widget test's clock is a fake one)
    progress?.call(4, 4);
  }

  @override
  Future<Map<String, dynamic>> appOnPc() async => app;

  @override
  Future<void> downloadApp(File to, {void Function(int got, int? total)? progress}) async {
    appDownloads++;
    to.writeAsBytesSync([1, 2, 3]);
  }
}

void main() {
  late Directory tmp;
  final calls = <MethodCall>[];
  var mayInstall = true; // Android's leave for Monday to install apps
  setUp(() {
    tmp = Directory.systemTemp.createTempSync('monday-files-test');
    calls.clear();
    mayInstall = true;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('monday/files'), (c) async {
      calls.add(c);
      return switch (c.method) {
        'cacheDir' => tmp.path,
        'save' => 'content://media/downloads/7',
        'mayInstall' => mayInstall,
        'install' => 'installing',
        _ => null
      };
    });
  });
  tearDown(() => tmp.deleteSync(recursive: true));

  testWidgets("the PC's files: where to start, a folder, a file kept in Downloads/Monday", (tester) async {
    final pc = _FakePc();
    final session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: FilesPage())));
    await tester.pumpAndSettle();
    expect(find.text("Monday's files"), findsOneWidget, reason: 'what Monday made comes first');
    await tester.tap(find.text("Monday's files"));
    await tester.pumpAndSettle();
    expect(find.text('documents'), findsOneWidget);
    await tester.tap(find.text('report.docx'));
    await tester.pumpAndSettle();
    expect(pc.downloads, [r'E:\.monday\report.docx']);
    final save = calls.firstWhere((c) => c.method == 'save');
    expect(save.arguments['name'], 'report.docx');
    expect(save.arguments['mime'], contains('wordprocessingml'), reason: "the phone opens it in its Word app");
    expect(find.text('Saved to Downloads/Monday: report.docx'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 5)); // (the snack bar's timer)
    session.dispose();
  });

  // 2026-12-23: once the PC had been away, its old refusal stayed over the files that came afterwards
  testWidgets("files that come after a refusal take the refusal's place", (tester) async {
    final pc = _FakePc()..away = const ApiException(0, "The PC didn't answer.");
    final session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: FilesPage())));
    await tester.pumpAndSettle();
    expect(find.textContaining("The PC didn't answer."), findsOneWidget);
    pc.away = null;
    await tester.fling(find.byType(Scrollable).first, const Offset(0, 400), 1200);
    await tester.pumpAndSettle();
    expect(find.text("Monday's files"), findsOneWidget);
    expect(find.textContaining("The PC didn't answer."), findsNothing);
    session.dispose();
  });

  testWidgets("a newer app on the PC is downloaded and handed to Android's installer; the same build isn't", (tester) async {
    final pc = _FakePc();
    final session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: Scaffold(body: SettingsPage()))));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Check the PC'), 300);
    await tester.ensureVisible(find.text('Check the PC')); // (built isn't in reach: the list has grown past the screen)
    await tester.pumpAndSettle();
    await tester.tap(find.text('Check the PC'));
    await tester.pumpAndSettle();
    final update = find.text('Update to 0.3.7 (${kAppBuild + 1})'); // the build too: 0.3.6 (6015) over 0.3.6 (6014) read as no change
    expect(update, findsOneWidget);
    await tester.tap(update);
    await tester.pumpAndSettle();
    expect(pc.appDownloads, 1);
    expect(calls.map((c) => c.method), containsAllInOrder(['mayInstall', 'install']));
    expect(find.textContaining('Android is installing 0.3.7'), findsOneWidget);
    pc.app = {'version': '0.3.6', 'build': kAppBuild, 'size': 3};
    await tester.tap(find.text('Check the PC'));
    await tester.pumpAndSettle();
    expect(find.textContaining('This is the newest the PC has'), findsOneWidget);
    expect(find.textContaining('Update to'), findsNothing);
    session.dispose();
  });

  testWidgets("without the leave to install apps, Android is asked first and nothing downloads; allowed, it downloads once", (tester) async {
    final pc = _FakePc();
    final session = Session()..api = pc;
    mayInstall = false;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: Scaffold(body: SettingsPage()))));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text('Check the PC'), 300);
    await tester.ensureVisible(find.text('Check the PC')); // (built isn't in reach: the list has grown past the screen)
    await tester.pumpAndSettle();
    await tester.tap(find.text('Check the PC'));
    await tester.pumpAndSettle();
    final update = find.text('Update to 0.3.7 (${kAppBuild + 1})');
    await tester.tap(update);
    await tester.pumpAndSettle();
    expect(pc.appDownloads, 0, reason: 'the leave is asked before 17 MB comes, not after (the emulator run, 2026-11-30, downloaded it twice)');
    expect(calls.map((c) => c.method), isNot(contains('install')));
    expect(find.textContaining('Allow Monday to install apps'), findsOneWidget);
    mayInstall = true; // the owner allowed it on Android's page
    await tester.tap(update);
    await tester.pumpAndSettle();
    expect(pc.appDownloads, 1);
    expect(calls.where((c) => c.method == 'install'), hasLength(1));
    session.dispose();
  });
}
