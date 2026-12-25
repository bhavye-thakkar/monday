// An answer's own files in the chat (2026-12-24): a small picture is fetched by itself and once, a big one and a document wait for a tap, and what
// goes wrong is said.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/chat_page.dart';
import 'package:provider/provider.dart';

final _png = base64Decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==');

class _Pc extends RemoteApi {
  _Pc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final asked = <String>[];
  ApiException? refuse;
  List<int> sends = _png;
  Completer<void>? hold; // the download, until the test lets it go on
  @override
  Future<void> download(String path, File to, {void Function(int got, int? total)? progress}) async {
    asked.add(path);
    await hold?.future;
    if (refuse != null) throw refuse!;
    to.writeAsBytesSync(sends);
  }
}

void main() {
  late Directory cache;
  final calls = <String>[];
  const files = MethodChannel('monday/files');
  setUp(() => cache = Directory.systemTemp.createTempSync('monday-chat'));
  tearDown(() {
    if (cache.existsSync()) cache.deleteSync(recursive: true);
  });

  Future<_Pc> pump(WidgetTester tester, PcFile file, {bool control = true, ApiException? refuse, List<int>? sends}) async {
    final phone = tester.binding.defaultBinaryMessenger;
    phone.setMockMethodCallHandler(files, (c) async {
      calls.add(c.method);
      return switch (c.method) { 'cacheDir' => cache.path, 'save' => 'content://kept', _ => null };
    });
    addTearDown(() => phone.setMockMethodCallHandler(files, null));
    final pc = _Pc()
      ..refuse = refuse
      ..sends = sends ?? _png;
    final s = Session()
      ..api = pc
      ..creds = pc.creds
      ..state = Connection.connected
      ..hello = Hello.fromJson({'capabilities': {'approve': true, 'control': control}});
    addTearDown(s.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(
        value: s, child: MaterialApp(theme: mondayTheme(), home: Scaffold(body: ChatFile(file)))));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    // (step by step until it is painted or refused: the file is let go before its folder is deleted)
    for (var i = 0; i < 40 && find.byType(RawImage).evaluate().isNotEmpty && tester.widget<RawImage>(find.byType(RawImage)).image == null; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 25)));
      await tester.pump();
    }
    return pc;
  }

  test('the files of an answer are read, anything else in their place is not', () {
    final m = Message.fromJson({
      'id': 1, 'role': 'assistant', 'text': 'Here', 'ts': 1,
      'files': [{'name': 's.png', 'path': r'C:\s.png', 'size': 5, 'mime': 'image/png'}, {'name': 'no path'}, 'x']
    });
    expect(m.files, [(name: 's.png', path: r'C:\s.png', size: 5, mime: 'image/png')]);
    expect(Message.fromJson({'id': 1, 'role': 'assistant', 'text': '', 'ts': 1}).files, isEmpty);
  });

  testWidgets('a small picture comes by itself, and only once', (tester) async {
    final p = (name: 's.png', path: r'C:\s.png', size: _png.length, mime: 'image/png');
    final pc = await pump(tester, p);
    expect(pc.asked, [r'C:\s.png']);
    expect(tester.widget<RawImage>(find.byType(RawImage)).image, isNotNull, reason: 'painted');
    await tester.pumpWidget(const SizedBox());
    final again = await pump(tester, p);
    expect(again.asked, isEmpty, reason: 'kept from the first time');
    expect(tester.widget<RawImage>(find.byType(RawImage)).image, isNotNull, reason: 'painted');
  });

  testWidgets('what this phone cannot draw is said, and can still be saved', (tester) async {
    await pump(tester, (name: 'p.heic', path: r'C:\p.heic', size: 4, mime: 'image/heic'), sends: [1, 2, 3, 4]);
    expect(find.textContaining("p.heic can't be shown here. Tap to save it"), findsOneWidget);
  });

  testWidgets('a document waits for a tap, is kept, and then opens', (tester) async {
    final pc = await pump(tester, (name: 'plan.pptx', path: r'E:\plan.pptx', size: 45000, mime: 'application/vnd.openxmlformats-officedocument.presentationml.presentation'));
    expect(pc.asked, isEmpty);
    calls.clear();
    pc.hold = Completer<void>();
    await tester.tap(find.text('Get plan.pptx (44 KB)'));
    await tester.pump();
    expect(find.textContaining('Getting plan.pptx'), findsOneWidget);
    pc.hold!.complete();
    await tester.pump();
    await tester.pump();
    expect(pc.asked, [r'E:\plan.pptx']);
    expect(calls, contains('save'));
    expect(calls, isNot(contains('open')));
    await tester.tap(find.text('Open plan.pptx'));
    await tester.pump();
    expect(calls.where((c) => c == 'save').length, 1, reason: 'kept once');
    expect(calls, contains('open'));
  });

  testWidgets('a big one waits for a tap, and so does a phone that may not read the files', (tester) async {
    final big = await pump(tester, (name: 'b.jpg', path: r'C:\b.jpg', size: 9 * 1024 * 1024, mime: 'image/jpeg'));
    expect(big.asked, isEmpty);
    expect(find.text('Show b.jpg (9.0 MB)'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    final no = await pump(tester, (name: 's.png', path: r'C:\s.png', size: 5, mime: 'image/png'),
        control: false, refuse: const ApiException(403, "this phone may not read the PC's files"));
    expect(no.asked, isEmpty);
    await tester.tap(find.textContaining('Show s.png'));
    await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 100)));
    await tester.pump();
    expect(find.textContaining('may not read'), findsOneWidget);
    expect(find.textContaining('Try s.png'), findsOneWidget);
  });
}
