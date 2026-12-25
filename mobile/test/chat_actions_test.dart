// Chat's own buttons (2026-12-02): Copy and Share under a finished reply only, New chat only for a phone that may send, and words shared from
// another app or an icon's shortcut: they land in the box or show a page, and nothing is sent.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/device.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/chat_page.dart';
import 'package:monday_companion/ui/home_page.dart';
import 'package:monday_companion/ui/prompts_page.dart';
import 'package:monday_companion/ui/shell.dart';
import 'package:provider/provider.dart';

class _Pc extends RemoteApi {
  _Pc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <String>[];
  ApiException? refuse;
  int hellos = 0;
  @override
  Future<bool> pick() async => true;

  @override
  Future<Hello> hello() async {
    hellos++;
    await Future<void>.delayed(const Duration(milliseconds: 50));
    throw const ApiException(0, "The PC didn't answer.");
  }

  @override
  Future<List<Message>> messages({int? after, int? before, int limit = 50}) async => throw const ApiException(0, "The PC didn't answer.");
  @override
  Future<({int messageId, String? taskId, bool duplicate})> command(String text, String clientId, {int? editOf}) async {
    if (refuse != null) throw refuse!;
    sent.add(text);
    return (messageId: 900, taskId: null, duplicate: false);
  }

  @override
  Future<void> newChat() async {
    sent.add('new chat');
    throw const ApiException(404, 'Not Found');
  }
}

/// The PC back after a break: all a connection asks for, and a stream that stays open and says nothing.
class _Back extends _Pc {
  String state = 'IDLE';
  @override
  Future<Hello> hello() async => Hello.fromJson({'state': state, 'capabilities': {'approve': true, 'control': true}});
  @override
  Future<List<Message>> messages({int? after, int? before, int limit = 50}) async => [Message(id: 7, role: 'user', text: 'why is the sky blue', ts: 7)];
  @override
  Future<List<Task>> tasks({int limit = 30}) async => [];
  @override
  Future<List<Approval>> approvals() async => [];
  @override
  Future<List<Approval>> asks() async => [];
  @override
  Future<List<AgentRow>> agents() async => [];
  @override
  Future<({Stream<String> lines, void Function() cancel})> events({int? lastEventId}) async => (lines: StreamController<String>().stream, cancel: () {});
}

Future<(Session, _Pc)> _pump(WidgetTester tester, Widget page, {bool control = true}) async {
  final pc = _Pc();
  final s = Session()
    ..api = pc
    ..creds = pc.creds
    ..state = Connection.connected
    ..hello = Hello.fromJson({'capabilities': {'approve': true, 'control': control}});
  addTearDown(s.dispose);
  await tester.pumpWidget(ChangeNotifierProvider.value(value: s, child: MaterialApp(theme: mondayTheme(), home: page)));
  await tester.pump();
  return (s, pc);
}

void main() {
  // 2026-12-23: the app coming back, the retry's own clock and "Retry" could each open a stream of their own
  testWidgets('one connection at a time, however many ask for it', (tester) async {
    final (s, pc) = await _pump(tester, const SizedBox());
    await tester.runAsync(() => Future.wait([s.connect(), s.connect(quiet: true), s.connect()]));
    expect(pc.hellos, 1);
    await tester.runAsync(() => s.connect());
    expect(pc.hellos, 2, reason: 'the next one asks again');
  });

  // 2026-12-23: the PC away just then, "loading" stayed for good and the older messages could never be asked for again
  testWidgets('older messages that do not come can be asked for again', (tester) async {
    final (s, _) = await _pump(tester, const Scaffold(body: ChatPage()));
    s.messages.addAll([for (var i = 1; i < 60; i++) Message(id: i, role: 'assistant', text: 'Turn $i. ' * 20, ts: 1.0 * i)]);
    s.apply(RemoteEvent.fromJson({'type': 'MCP_CHANGED', 'data': <String, dynamic>{}}));
    await tester.pump(const Duration(seconds: 1));
    final list = tester.state<ScrollableState>(find.byType(Scrollable).first).position;
    list.jumpTo(list.maxScrollExtent);
    await tester.pump(const Duration(seconds: 1));
    expect(tester.takeException(), isNull);
    expect(find.byType(CircularProgressIndicator), findsNothing);
  });

  // 2026-12-23: a long answer read aloud could not be stopped
  testWidgets('Read aloud, tapped again while it reads, stops', (tester) async {
    final calls = <String>[];
    final phone = tester.binding.defaultBinaryMessenger;
    phone.setMockMethodCallHandler(const MethodChannel('monday/files'), (c) async {
      calls.add(c.method);
      return c.method == 'speaking' ? calls.where((m) => m == 'speak').length > calls.where((m) => m == 'hush').length : null;
    });
    addTearDown(() => phone.setMockMethodCallHandler(const MethodChannel('monday/files'), null));
    final (s, _) = await _pump(tester, const Scaffold(body: ChatPage()));
    s.messages.add(Message(id: 3, role: 'assistant', text: 'A long answer.', ts: 3));
    s.apply(RemoteEvent.fromJson({'type': 'MCP_CHANGED', 'data': <String, dynamic>{}}));
    await tester.pump(const Duration(seconds: 1));
    for (var i = 0; i < 3; i++) {
      await tester.tap(find.byTooltip('Read aloud, or stop'));
      await tester.pump(const Duration(milliseconds: 50));
    }
    expect(calls.where((m) => m == 'speak' || m == 'hush'), ['speak', 'hush', 'speak']);
  });

  testWidgets('Copy and Share: a finished reply only', (tester) async {
    final calls = <MethodCall>[];
    final phone = tester.binding.defaultBinaryMessenger;
    phone.setMockMethodCallHandler(SystemChannels.platform, (c) async {
      calls.add(c);
      return null;
    });
    phone.setMockMethodCallHandler(const MethodChannel('monday/files'), (c) async {
      calls.add(c);
      return null;
    });
    addTearDown(() => phone.setMockMethodCallHandler(SystemChannels.platform, null));
    addTearDown(() => phone.setMockMethodCallHandler(const MethodChannel('monday/files'), null));
    final (s, _) = await _pump(tester, const Scaffold(body: ChatPage()));
    final long = 'x' * (kShareMost + 1);
    s.messages.addAll([
      Message(id: 1, role: 'user', text: 'mine', ts: 1),
      Message(id: 2, role: 'system', text: 'New chat', ts: 2),
      Message(id: 3, role: 'assistant', text: '**Done** and tested', ts: 3),
      Message(id: 4, role: 'assistant', text: 'still writ', ts: 4)..streaming = true,
    ]);
    s.apply(RemoteEvent.fromJson({'type': 'MCP_CHANGED', 'data': <String, dynamic>{}}));
    await tester.pump(const Duration(seconds: 1));
    expect(find.byTooltip('Copy'), findsOneWidget);
    await tester.tap(find.byTooltip('Copy'));
    await tester.pump();
    expect(calls.singleWhere((c) => c.method == 'Clipboard.setData').arguments['text'], '**Done** and tested');
    await tester.tap(find.byTooltip('Share'));
    await tester.pump();
    expect(calls.singleWhere((c) => c.method == 'share').arguments, {'text': '**Done** and tested'});
    expect(await Device.share(long), contains('first $kShareMost'));
    expect((calls.last.arguments['text'] as String).length, kShareMost + 1, reason: 'cut, and the … says so');
  });

  testWidgets('words the PC refused are said to be, and are not sent again by themselves', (tester) async {
    final (s, pc) = await _pump(tester, const Scaffold(body: ChatPage()));
    pc.refuse = const ApiException(403, 'this phone may not send commands');
    await s.send('fix the login test');
    await tester.pump(const Duration(seconds: 1));
    expect(find.textContaining('The PC refused it: this phone may not send commands'), findsOneWidget);
    expect(promptState(s, s.messages.single).word, 'NOT SENT');
    expect(s.pending.where((p) => !p.refused), isEmpty, reason: 'nothing of it waits for the PC');
  });

  // 2026-12-24: the reply was drawn at the far end of the thread, and so was "Not sent" once anything else came
  testWidgets('a reply being written stands under its question, and words not sent stay in sight', (tester) async {
    final (s, pc) = await _pump(tester, const Scaffold(body: ChatPage()));
    double top(String words) => tester.getTopLeft(find.textContaining(words, findRichText: true).first).dy;
    s.messages.add(Message(id: 7, role: 'user', text: 'why is the sky blue', ts: 7));
    s.apply(RemoteEvent(type: 'MESSAGE_DELTA', ts: 8, data: {'message_id': -777, 'delta': 'Because of the air', 'reply_to': 7}));
    await tester.pump(const Duration(seconds: 3));
    expect(top('Because of the air'), greaterThan(top('why is the sky blue')));
    pc.refuse = const ApiException(403, 'this phone may not send commands');
    await s.send('fix the login test');
    pc.refuse = null;
    await s.send('and the other one'); // (taken: the PC gives it number 900)
    await tester.pump(const Duration(seconds: 1));
    expect(top('The PC refused it'), greaterThan(top('and the other one')));
  });

  // 2026-12-24: the pieces of a reply aren't kept, so one the PC never finished stayed "Answering" until the app was started anew
  test('the PC restarted under a reply: it is not being written any more; one still being written stays', () async {
    final pc = _Back()..state = 'THINKING';
    final s = Session()
      ..api = pc
      ..creds = pc.creds
      ..state = Connection.connected;
    addTearDown(s.dispose);
    s.messages.add(Message(id: 7, role: 'user', text: 'why is the sky blue', ts: 7));
    s.apply(RemoteEvent(type: 'MESSAGE_DELTA', ts: 8, data: {'message_id': -777, 'delta': 'Because of', 'reply_to': 7}));
    await s.connect(quiet: true);
    expect(s.messages.map((m) => m.text), ['why is the sky blue', 'Because of'], reason: 'the PC says it is thinking');
    pc.state = 'IDLE';
    await s.connect(quiet: true);
    expect(s.messages.map((m) => m.text), ['why is the sky blue']);
    expect(promptState(s, s.messages.single).word, isNot('ANSWERING'));
  });

  testWidgets('a PC that is busy, or stumbled, takes the words a little later (2026-12-23)', (tester) async {
    final (s, pc) = await _pump(tester, const Scaffold(body: ChatPage()));
    pc.refuse = const ApiException(429, 'Too many requests');
    await s.send('fix the login test');
    await tester.pump(const Duration(seconds: 1));
    expect(find.textContaining('refused'), findsNothing);
    expect(s.pending.single.refused, isFalse, reason: 'it waits');
    pc.refuse = null;
    await tester.pump(const Duration(seconds: 30));
    expect(pc.sent, ['fix the login test']);
    expect(s.pending, isEmpty);
  });

  testWidgets('New chat: only for a phone that may send; an older PC is said', (tester) async {
    await _pump(tester, const Scaffold(body: ChatPage()), control: false);
    expect(find.byTooltip('New chat'), findsNothing);
    final (_, pc) = await _pump(tester, const Scaffold(body: ChatPage(key: Key('2'))));
    await tester.tap(find.byTooltip('New chat'));
    await tester.pump();
    await tester.pump();
    expect(pc.sent, ['new chat']);
    expect(find.text('The PC needs an update for this.'), findsOneWidget);
  });

  testWidgets('shared words go after the written ones and are not sent; a shortcut shows its page', (tester) async {
    Map<String, String?>? opened = {'text': 'a link'};
    final phone = tester.binding.defaultBinaryMessenger;
    const files = MethodChannel('monday/files');
    phone.setMockMethodCallHandler(files, (c) async {
      if (c.method != 'takeOpened') return null;
      final o = opened;
      opened = null; // (once)
      return o;
    });
    addTearDown(() => phone.setMockMethodCallHandler(files, null));
    Future<void> open(Map<String, String?> what) async {
      opened = what;
      await phone.handlePlatformMessage(files.name, files.codec.encodeMethodCall(const MethodCall('opened')), (_) {});
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
    }

    final (s, pc) = await _pump(tester, const Shell());
    await tester.pump();
    await tester.pump();
    final box = find.descendant(of: find.byType(ChatPage), matching: find.byType(TextField));
    expect(box, findsOneWidget, reason: 'Chat is the page shown');
    expect(tester.widget<TextField>(box).controller!.text, 'a link');
    expect(tester.widget<TextField>(box).focusNode!.hasFocus, isTrue);
    expect(find.text('Shared text is in the box. Nothing is sent yet.'), findsOneWidget);
    await tester.enterText(box, 'look at');
    await open({'text': 'another link', 'page': null});
    expect(tester.widget<TextField>(box).controller!.text, 'look at\nanother link');
    await open({'page': 'tasks'});
    expect(box, findsNothing, reason: 'Tasks now');
    await open({'page': 'keys'});
    expect(find.byType(HomePage), findsNothing, reason: 'a page that is not on the list: nothing');
    s.state = Connection.disconnected;
    await open({'page': 'screen'});
    expect(find.byType(HomePage), findsOneWidget, reason: 'no PC, no screen');
    await open({'page': 'chat'});
    expect(tester.widget<TextField>(box).controller!.text, 'look at\nanother link', reason: 'what is written stays');
    expect(pc.sent, isEmpty);
    await tester.pump(const Duration(seconds: 10));
  });
}
