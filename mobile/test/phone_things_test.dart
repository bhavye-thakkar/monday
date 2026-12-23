// The phone's own things of 2026-12-23 (docs/adr/0058): the pairing picture's link, talking (tap, hold, too short, the minute, put away,
// cancelled, tried again), and a note changed on the PC meanwhile. No camera, no microphone and no PC: stand-ins.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/notes_page.dart';
import 'package:monday_companion/ui/talk.dart';
import 'package:provider/provider.dart';

const _half = '0123456789abcdef0123456789abcdef';

class _FakePc extends RemoteApi {
  _FakePc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final saved = <String>[];
  bool stale = false;

  @override
  Future<Map<String, dynamic>> note(String id) async => {'id': id, 'title': 'Shop', 'body': stale ? 'milk, bread' : 'milk', 'updated_at': stale ? 2.0 : 1.0};

  @override
  Future<Map<String, dynamic>> newNote(String title, String body) async {
    saved.add('new $title: $body');
    return {'id': 'n2', 'title': title, 'body': body, 'updated_at': 3.0};
  }

  @override
  Future<Map<String, dynamic>> saveNote(String id, num base, {String? title, String? body}) async {
    if (stale) throw const ApiException(409, 'This note changed on the PC meanwhile.');
    saved.add('$id @$base $title: $body');
    return {'id': id, 'title': title ?? 'Shop', 'body': body ?? 'milk', 'updated_at': 2.0};
  }
}

void main() {
  test("the pairing picture's link: Monday's own only, whole", () {
    final good = parsePairLink('monday://pair?c=123456789012&f=$_half&a=192.168.1.4:8790&a=owner.ngrok.app');
    expect(good?.code, '123456789012');
    expect(good?.half, _half);
    expect(good?.addresses, ['https://192.168.1.4:8790', 'https://owner.ngrok.app']);
    for (final bad in [
      'https://pair?c=123456789012&f=$_half&a=1.2.3.4', // another scheme
      'monday://pair?c=12345678901&f=$_half&a=1.2.3.4', // 11 digits
      'monday://pair?c=123456789012&f=XYZ&a=1.2.3.4',
      'monday://pair?c=123456789012&f=$_half', // nowhere to go
      'monday://pair?c=123456789012&f=$_half&a=evil.example/path',
      'monday://pair?c=123456789012&f=$_half&a=user@evil.example',
      'WIFI:S:home;;',
    ]) {
      expect(parsePairLink(bad), isNull, reason: bad);
    }
  });

  group('talking', () {
    final calls = <String>[], heard = <String>[];
    late File sound;
    var start = 'recording';
    Completer<Heard>? wait;
    Object? fails;

    Talk make() => Talk(
        read: (f) {
          calls.add('read');
          if (fails != null) return Future.error(fails!);
          return wait?.future ?? Future.value((text: 'open Chrome', reader: 'google', note: null));
        },
        onWords: (h, {required byOwner}) => heard.add('${h.text} ${byOwner ? 'sent' : 'in the box'}'));

    setUp(() {
      calls.clear();
      heard.clear();
      start = 'recording';
      wait = null;
      fails = null;
      sound = File('${Directory.systemTemp.createTempSync('talk').path}/talk.m4a')..writeAsBytesSync([1, 2, 3]);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('monday/files'), (c) async {
        if (c.method != 'recordLevel') calls.add(c.method);
        return switch (c.method) {
          'recordStart' => start,
          'recordLevel' => 6000,
          'recordStop' => sound.existsSync() ? sound.path : null,
          _ => null,
        };
      });
    });

    testWidgets('a tap starts it, the next one ends and sends it; held, letting go does', (tester) async {
      final talk = make();
      talk.press();
      await tester.pump(const Duration(milliseconds: 100));
      talk.release();
      expect(talk.state, TalkState.recording);
      await tester.pump(const Duration(seconds: 2));
      expect(talk.seconds, greaterThan(0));
      expect(talk.level, 0.5);
      talk.press();
      talk.release();
      await tester.pump();
      expect(heard, ['open Chrome sent']);
      expect(sound.existsSync(), false, reason: 'the recording goes once its words came');
      sound.writeAsBytesSync([1]);
      talk.press();
      await tester.pump(const Duration(milliseconds: 600));
      talk.release();
      await tester.pump();
      expect(heard.length, 2);
      expect(talk.state, TalkState.idle);
      talk.dispose();
    });

    testWidgets("the minute is up, or the app is put away: the words wait in the box, and nothing goes on listening", (tester) async {
      final talk = make();
      talk.toggle();
      await tester.pump();
      await tester.pump(const Duration(seconds: kTalkSeconds, milliseconds: 200));
      await tester.pump();
      expect(heard, ['open Chrome in the box']);
      sound.writeAsBytesSync([1]);
      talk.toggle();
      await tester.pump(const Duration(milliseconds: 200));
      talk.didChangeAppLifecycleState(AppLifecycleState.paused);
      await tester.pump();
      expect(heard.length, 2);
      expect(calls.where((c) => c == 'recordStop').length, 2);
      talk.dispose();
    });

    testWidgets('no microphone, too short, not read (kept, tried again), cancelled', (tester) async {
      final talk = make();
      start = 'denied';
      talk.toggle();
      await tester.pump();
      expect(talk.error, "Allow the microphone for Monday in the phone's settings.");
      expect(talk.canRetry, false);
      start = 'recording';
      sound.deleteSync();
      talk.toggle();
      await tester.pump();
      talk.toggle();
      await tester.pump();
      expect(talk.error, 'Hold it while you speak, or tap once to start.');
      sound.writeAsBytesSync([1]);
      fails = const ApiException(503, "Your PC's ear is still starting. Try again in a moment.");
      talk.toggle();
      await tester.pump();
      talk.toggle();
      await tester.pump();
      expect(talk.error, startsWith("Your PC's ear"));
      expect(talk.canRetry && sound.existsSync(), true, reason: 'the recording is kept');
      fails = null;
      unawaited(talk.retry());
      await tester.pump();
      expect(heard, ['open Chrome sent']);
      sound.writeAsBytesSync([1]);
      wait = Completer();
      talk.toggle();
      await tester.pump();
      talk.toggle();
      await tester.pump();
      talk.cancel();
      wait!.complete((text: 'too late', reader: 'google', note: null));
      await tester.pump();
      expect(heard.length, 1, reason: 'cancelled: its words are dropped');
      expect(sound.existsSync(), false);
      talk.dispose();
    });
  });

  testWidgets('a note changed on the PC meanwhile: both are offered, the words here are never lost', (tester) async {
    final pc = _FakePc(), session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider<Session>.value(value: session, child: const MaterialApp(home: NoteScreen(id: 'n1'))));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Edit'));
    await tester.pump();
    await tester.enterText(find.widgetWithText(TextField, 'milk'), 'milk and eggs');
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(pc.saved, ['n1 @1.0 null: milk and eggs'], reason: 'only what changed, on the copy it was read from');
    pc.stale = true;
    await tester.tap(find.text('Edit'));
    await tester.pump();
    await tester.enterText(find.widgetWithText(TextField, 'milk and eggs'), 'my words');
    await tester.pump();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(find.textContaining('changed on the PC meanwhile'), findsOneWidget);
    expect(find.widgetWithText(TextField, 'my words'), findsOneWidget);
    await tester.tap(find.text('Keep mine as a new note'));
    await tester.pumpAndSettle();
    expect(pc.saved.last, 'new Shop (from the phone): my words');
  });
}
