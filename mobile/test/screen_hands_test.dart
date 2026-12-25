// The screen view's hands (2026-11-13): a tap clicks on the PC where the finger is (a quick second tap close by on the same point: a
// double-click), one finger dragged scrolls it (the content follows the finger: down is positive), two fingers zoom the picture here
// and send nothing, and a tap on the black bars sends nothing.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/screen_page.dart';
import 'package:provider/provider.dart';

// a real 32 x 18 JPEG (PIL, quality 40): 16:9 like the PC's desktop
final _jpeg = base64.decode('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9lnN+gXz/'
    '2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCAASACADASIAAhEBAxEB/8QAHwAAAQUB'
    'AQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3'
    'ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx'
    '8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLR'
    'ChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK'
    '0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDNooor0DjCiiigAooooAKKKKAP/9k=');

class _FakePc extends RemoteApi {
  _FakePc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <({String kind, double x, double y, double dy})>[];
  final _frames = StreamController<Uint8List>();
  ApiException? away; // it can't be reached

  @override
  Future<bool?> screenInput(String kind, double x, double y, {double dy = 0}) async {
    sent.add((kind: kind, x: x, y: y, dy: dy));
    return null; // (whether a tap landed in a text box: screen_keyboard_test.dart)
  }

  @override
  Future<({Stream<Uint8List> frames, void Function() cancel})> screen({int w = 720, int q = 55, double every = 0.7}) async {
    if (away != null) throw away!;
    _frames.add(Uint8List.fromList(_jpeg));
    return (frames: _frames.stream, cancel: () => _frames.close());
  }
}

void main() {
  // 2026-12-24: one line, off the edge of the phone: only the address could be read
  testWidgets('why there is no picture can be read whole on a small phone with large text; "Live" stays a small chip', (tester) async {
    tester.view.physicalSize = const Size(360, 780);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    const why = 'No answer from https://192.168.1.20:8790 in 12 s. This phone may be on another Wi-Fi, or Windows Firewall on the PC keeps it out.';
    final pc = _FakePc()..away = const ApiException(0, why);
    final session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider.value(
        value: session, child: MaterialApp(home: MediaQuery.withClampedTextScaling(minScaleFactor: 1.5, child: const Scaffold(body: ScreenLive())))));
    await tester.pump();
    final words = tester.getRect(find.text(why));
    expect((words.left >= 0, words.right <= 360, words.bottom <= 780), (true, true, true), reason: '$words');
    pc.away = null;
    await tester.pump(const Duration(seconds: 3)); // (it asks again by itself)
    await tester.pump(const Duration(milliseconds: 50));
    final chip = tester.getRect(find.ancestor(of: find.text('Live'), matching: find.byType(Container)).first);
    expect(chip.width, lessThan(110), reason: '$chip');
    expect((chip.left, chip.bottom), (8, 772), reason: 'where it was');
    await tester.pumpWidget(const SizedBox());
    session.dispose();
  });

  // 2026-12-24: 26 x 26, so a near miss opened the page
  testWidgets('the small window: its ✕ takes a finger, the rest opens the page, and a screen reader hears both', (tester) async {
    final reader = tester.ensureSemantics();
    final session = Session()..api = _FakePc();
    var hidden = 0;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: MaterialApp(home: Scaffold(body: ScreenPip(onHide: () => hidden++)))));
    await tester.pump();
    final close = find.bySemanticsLabel('Hide the screen window');
    expect(tester.getSize(close), const Size(48, 48));
    await tester.tapAt(tester.getBottomLeft(close) + const Offset(2, -2));
    await tester.pump();
    expect((hidden, find.byType(ScreenPage).evaluate().length), (1, 0));
    expect(tester.getSemantics(find.bySemanticsLabel("The PC's screen")), containsSemantics(isButton: true, hasTapAction: true));
    await tester.tapAt(tester.getTopLeft(find.byType(ScreenLive)) + const Offset(40, 60));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect((hidden, find.byType(ScreenPage).evaluate().length), (1, 1));
    reader.dispose();
    await tester.pumpWidget(const SizedBox());
    session.dispose();
  });

  testWidgets('a tap clicks there, a drag scrolls, two fingers only zoom', (tester) async {
    tester.view.physicalSize = const Size(1080, 2400); // the owner's phone
    tester.view.devicePixelRatio = 2.625;
    addTearDown(tester.view.reset);
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (_) async => null); // the tap's haptic
    final pc = _FakePc();
    final session = Session()..api = pc;
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: ScreenPage())));
    await tester.pump();
    await tester.pump();
    final view = tester.getRect(find.byType(ScreenLive));
    final shownH = view.width * 9 / 16; // the picture fills the width; black bars above and below

    await tester.tapAt(view.center);
    expect(pc.sent.single.kind, 'tap');
    expect(pc.sent.single.x, closeTo(0.5, 1e-9));
    expect(pc.sent.single.y, closeTo(0.5, 1e-9));

    await tester.tapAt(view.center + const Offset(10, 6)); // the double-click's second click: the same point
    expect(pc.sent.length, 2);
    expect((pc.sent[1].x, pc.sent[1].y), (pc.sent[0].x, pc.sent[0].y));

    await tester.tapAt(Offset(view.center.dx, view.top + 10));
    expect(pc.sent.length, 2, reason: 'a tap on the black bar above the picture clicks nothing');

    pc.sent.clear();
    await tester.dragFrom(view.center, const Offset(0, 120));
    await tester.pump(const Duration(milliseconds: 200));
    expect(pc.sent, isNotEmpty);
    expect(pc.sent.every((s) => s.kind == 'scroll' && (s.x - 0.5).abs() < 1e-9 && s.y > 0.5 && s.y < 0.7), isTrue, reason: '${pc.sent}');
    final down = pc.sent.fold<double>(0, (a, s) => a + s.dy);
    expect(down, closeTo(100 / shownH, 0.02), reason: 'the travel after the slop, in picture heights, down positive');

    pc.sent.clear();
    await tester.dragFrom(view.center, const Offset(0, -120));
    await tester.pump(const Duration(milliseconds: 200));
    expect(pc.sent.fold<double>(0, (a, s) => a + s.dy), closeTo(-100 / shownH, 0.02), reason: 'finger up: negative');

    pc.sent.clear();
    final a = await tester.startGesture(view.center - const Offset(40, 0), pointer: 7);
    final b = await tester.startGesture(view.center + const Offset(40, 0), pointer: 8);
    for (var i = 0; i < 10; i++) {
      await a.moveBy(const Offset(-8, 0));
      await b.moveBy(const Offset(8, 0));
      await tester.pump();
    }
    await b.up(); // the second finger first: the last finger's lift is no click
    await a.up();
    await tester.pump(const Duration(milliseconds: 200));
    expect(pc.sent, isEmpty, reason: 'two fingers send nothing to the PC');
    final zoom = tester.widget<ScreenLive>(find.byType(ScreenLive)).transform!.getMaxScaleOnAxis();
    expect(zoom, closeTo(3, 0.05), reason: 'fingers 80 apart spread to 240: three times');

    await tester.pump(const Duration(seconds: 1));
    await tester.tapAt(view.center);
    expect(pc.sent.single.x, closeTo(0.5, 1e-6), reason: 'zoomed about the centre, the centre is still the middle of the PC');
    await tester.tapAt(view.centerLeft + const Offset(1, 0));
    expect(pc.sent.last.x, closeTo(0.5 - (view.width / 2 - 1) / (view.width * zoom), 1e-3), reason: 'zoomed, a finger covers less of the PC');

    await tester.pumpWidget(const SizedBox());
    session.dispose();
  });
}
