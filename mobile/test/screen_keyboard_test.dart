// Writing to the PC from the phone (2026-11-29). The owner: "I can see it and scroll it, but I also want to write to it from there"; then
// "when I click on something … from which we can write … I'll have the physical keyboard in the phone … and it will be written in the laptop
// too". A tap the PC says landed in a text box opens the keyboard with the focus (the phone's own keyboard up); one that didn't takes it
// away. What is typed goes to the PC as it is typed: the new letters, the ones taken back as Backspaces; the keys below press one key there.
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

// a real 32 x 18 JPEG (PIL, quality 40), as in screen_hands_test.dart
final _jpeg = base64.decode('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9lnN+gXz/'
    '2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCAASACADASIAAhEBAxEB/8QAHwAAAQUB'
    'AQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3'
    'ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx'
    '8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLR'
    'ChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK'
    '0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDNooor0DjCiiigAooooAKKKKAP/9k=');

class _FakePc extends RemoteApi {
  _FakePc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final texts = <(String, bool)>[];
  final keys = <String>[]; // 'backspace x2' (a record holding a List compares by identity)
  final taps = <Offset>[];
  bool? landsInText = true; // what the PC says the next tap landed on
  Completer<void>? hold; // the PC slow to take the letters (the race test)
  final _frames = StreamController<Uint8List>();

  @override
  Future<bool?> screenInput(String kind, double x, double y, {double dy = 0}) async {
    if (kind == 'tap') taps.add(Offset(x, y));
    return kind == 'tap' ? landsInText : null;
  }

  @override
  Future<String?> screenText(String text, {bool live = false}) async {
    texts.add((text, live));
    if (hold != null) await hold!.future;
    return 'Typed';
  }

  @override
  Future<void> screenKey(List<String> keys, {int times = 1}) async => this.keys.add('${keys.join('+')} x$times');

  @override
  Future<({Stream<Uint8List> frames, void Function() cancel})> screen({int w = 720, int q = 55, double every = 0.7}) async {
    _frames.add(Uint8List.fromList(_jpeg));
    return (frames: _frames.stream, cancel: () => _frames.close());
  }
}

Future<(_FakePc, Session)> _page(WidgetTester tester) async {
  tester.view.physicalSize = const Size(1080, 2400); // the owner's phone
  tester.view.devicePixelRatio = 2.625;
  addTearDown(tester.view.reset);
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(SystemChannels.platform, (_) async => null); // the keys' haptic
  final pc = _FakePc();
  final session = Session()..api = pc;
  await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: ScreenPage())));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 50)); // (the first frame: the picture's size)
  return (pc, session);
}

Future<void> _end(WidgetTester tester, Session session) async {
  expect(tester.takeException(), isNull);
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 3)); // (the snack bars' timers)
  session.dispose();
}

bool _focused(WidgetTester tester) => tester.widget<EditableText>(find.byType(EditableText)).focusNode.hasFocus;

void main() {
  testWidgets('what is typed goes to the PC as it is typed: new letters, Backspaces for the ones taken back', (tester) async {
    final (pc, session) = await _page(tester);
    expect(find.byType(TextField), findsNothing, reason: 'closed until the owner asks for it, or taps a text box');
    await tester.tap(find.text('Type on the PC'));
    await tester.pump();
    await tester.pump();
    expect(_focused(tester), isTrue, reason: "the phone's own keyboard comes up");

    await tester.enterText(find.byType(TextField), 'hello');
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.texts, [('hello', true)], reason: 'typed there as typed here, live');
    await tester.enterText(find.byType(TextField), 'help'); // (autocorrect or the owner's Backspace: "lo" taken back, "p" typed)
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.keys, ['backspace x2']);
    expect(pc.texts.last, ('p', true));
    await tester.enterText(find.byType(TextField), 'help 👍\n'); // an emoji whole, a line break as Enter (the PC types it)
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.texts.last, (' 👍\n', true));

    expect(tester.getSize(find.widgetWithText(ActionChip, 'Enter')).height, greaterThanOrEqualTo(48), reason: 'a finger high (2026-12-24: 36)');
    await tester.tap(find.text('Enter'));
    await tester.pump();
    expect(pc.keys.last, 'enter x1');
    expect(tester.widget<TextField>(find.byType(TextField)).controller!.text, isEmpty, reason: "a key moved the PC's cursor: the box starts again");
    await tester.enterText(find.byType(TextField), 'x');
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.texts.last, ('x', true), reason: 'from the new start: no Backspaces for what was before');
    expect(pc.keys.length, 2);
    expect(find.byType(ScreenLive), findsOneWidget, reason: 'the picture stays, the keyboard under it');
    await _end(tester, session);
  });

  testWidgets('a tap that lands in a text box on the PC brings the keyboard up; one that does not, takes it away', (tester) async {
    final (pc, session) = await _page(tester);
    final view = tester.getRect(find.byType(ScreenLive));
    await tester.tapAt(view.center);
    await tester.pump();
    await tester.pump();
    expect(pc.taps, hasLength(1));
    expect(find.byType(TextField), findsOneWidget, reason: 'the PC said: a text box');
    expect(_focused(tester), isTrue, reason: "the phone's own keyboard is up");
    await tester.enterText(find.byType(TextField), 'hi');
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.texts, [('hi', true)]);

    pc.landsInText = false;
    await tester.tapAt(view.center + const Offset(40, 40)); // (no double-click: another point)
    await tester.pump();
    await tester.pump();
    expect(_focused(tester), isFalse, reason: 'not a text box: the keyboard goes down');
    pc.landsInText = true;
    await tester.tapAt(view.center + const Offset(-40, 40));
    await tester.pump();
    await tester.pump();
    expect(_focused(tester), isTrue);
    await tester.enterText(find.byType(TextField), 'yo');
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.texts.last, ('yo', true), reason: 'a new place on the PC: nothing of "hi" taken back');
    expect(pc.keys, isEmpty);
    await _end(tester, session);
  });

  testWidgets('a new start while letters are still on their way never takes them back with Backspaces (review 2026-11-30)', (tester) async {
    final (pc, session) = await _page(tester);
    pc.hold = Completer<void>(); // the PC slow to take the letters
    await tester.tap(find.text('Type on the PC'));
    await tester.pump();
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'abc');
    await tester.pump(const Duration(milliseconds: 150)); // the send starts and waits on the PC
    await tester.tap(find.byTooltip('Close the keyboard')); // a new start meanwhile
    await tester.pump();
    pc.hold!.complete();
    await tester.pump();
    await tester.tap(find.text('Type on the PC'));
    await tester.pump();
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'z');
    await tester.pump(const Duration(milliseconds: 150));
    expect(pc.keys, isEmpty, reason: 'nothing of "abc" taken back: the box was emptied on purpose');
    expect(pc.texts.map((t) => t.$1).toList(), ['abc', 'z']);
    await _end(tester, session);
  });
}
