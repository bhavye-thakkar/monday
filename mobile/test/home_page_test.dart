// Home, History and Services (2026-12-02): the app opens on Home with the most urgent agent on top, shows only numbers the PC gave, and a new
// task sends exactly the sentence it showed; History is the prompts by day, its search asks the PC once and drops an older answer.
import 'dart:async';

import 'package:flutter/material.dart' hide Step;
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/decisions_page.dart';
import 'package:monday_companion/ui/home_page.dart';
import 'package:monday_companion/ui/mcp_page.dart';
import 'package:monday_companion/ui/new_task_sheet.dart';
import 'package:monday_companion/ui/prompts_page.dart';
import 'package:monday_companion/ui/shell.dart';
import 'package:provider/provider.dart';

class _Pc extends RemoteApi {
  _Pc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <String>[];
  final searches = <String, Completer<({List<Message> messages, List<Task> tasks})>>{};
  @override
  Future<({int messageId, String? taskId, bool duplicate})> command(String text, String clientId, {int? editOf}) async {
    sent.add(text);
    return (messageId: 900, taskId: null, duplicate: false);
  }

  @override
  Future<List<String>> projects() async => ['Shop'];
  @override
  Future<HomeInfo> home() async => throw const ApiException(404, 'Not Found');
  @override
  Future<List<Decision>> decisions({String? before}) async => fail ? throw const ApiException(0, 'The PC is unreachable.') : [_decision('3', 'EXPIRED')];
  bool fail = false;
  @override
  Future<({List<Message> messages, List<Task> tasks})> search(String words) => (searches[words] = Completer()).future;
  @override
  Future<({McpSummary summary, List<McpServer> servers})> mcp() async => (
        summary: McpSummary.fromJson({'servers': 1, 'enabled': 1, 'connected': 1, 'tools': 31}),
        servers: [McpServer.fromJson({'id': 'fc', 'name': 'Firecrawl', 'enabled': true, 'state': 'connected', 'counts': {'tools': 31, 'usable': 12}})],
      );
}

Decision _decision(String id, String status) =>
    Decision.fromJson({'id': id, 'what': 'Run a command: npm test $id', 'risk': 'LOW', 'asked_at': 1, 'decided_at': 2, 'status': status, 'by': 'desktop'});
AgentRow _agent(String id, String state, {bool waiting = false, String? task}) =>
    AgentRow.fromJson({'id': id, 'name': id, 'kind': 'coder', 'state': state, 'waiting': waiting, 'task_id': task, 'step': 'step of $id'});

Future<(Session, _Pc)> _pump(WidgetTester tester, Widget page, {void Function(Session)? set}) async {
  tester.view.physicalSize = const Size(1080, 4000);
  tester.view.devicePixelRatio = 2.5;
  addTearDown(tester.view.reset);
  final pc = _Pc();
  final s = Session()
    ..api = pc
    ..state = Connection.connected
    ..hello = Hello.fromJson({'capabilities': {'approve': true, 'control': true}});
  addTearDown(s.dispose);
  set?.call(s);
  await tester.pumpWidget(ChangeNotifierProvider.value(value: s, child: MaterialApp(theme: mondayTheme(), home: page)));
  await tester.pump();
  return (s, pc);
}

void main() {
  test("who does a task is the PC's name for it, its key kept for the colour; an older PC's key as it came", () {
    final t = Task.fromJson({'agent': 'hermes', 'who': "Monday's agent"});
    expect([t.agent, t.who, Task.fromJson({'agent': 'codex'}).who], ['hermes', "Monday's agent", 'codex']);
  });

  test("a step is told in the PC's words, a bare tool name as words, an older PC's step as before", () {
    String say(Map<String, dynamic> j) => Step.fromJson({'n': 2, ...j}).words;
    expect([
      say({'tool': 'computer', 'action': 'windows', 'label': 'List the open windows'}),
      say({'tool': 'agent', 'action': 'other', 'target': 'mcp__computer__launch_app', 'label': 'mcp__computer__launch_app'}),
      say({'label': 'glob'}), say({'label': r'$ npm test'}), say({'tool': 'computer', 'action': 'open', 'target': 'Notepad'}), say({}),
    ], ['List the open windows', 'Launch app', 'Glob', r'$ npm test', 'computer › open › Notepad', 'step 2']);
  });

  test('where a prompt or a task came from is told in words, never by its inner name', () {
    expect(['phone:Pixel', 'window', 'desktop', 'voice', 'routine'].map(fromWords), ['from a phone', 'on the PC', 'on the PC', 'spoken', 'by a routine']);
  });

  test('the hero is the one picked, else the most urgent', () {
    final rows = [_agent('idle', 'idle'), _agent('done', 'done'), _agent('failed', 'failed'), _agent('work', 'working'), _agent('ask', 'working', waiting: true)];
    expect(heroOf(rows, null)!.id, 'ask');
    expect(heroOf(rows, 'done')!.id, 'done');
    expect(heroOf(rows, 'gone')!.id, 'ask', reason: 'picked, but no longer there');
    expect([for (var n = 4; n > 0; n--) heroOf(rows.sublist(0, n), null)!.id], ['work', 'failed', 'done', 'idle']);
    expect(heroOf(const [], 'x'), isNull);
  });

  test('the sentence of a new task', () {
    expect(taskPrompt(null, false, 'fix it'), 'fix it');
    expect(taskPrompt('Shop', false, 'fix it'), 'In the project Shop: fix it');
    expect(taskPrompt(null, true, 'fix it'), 'Ask Claude Code to do this: fix it');
    expect(taskPrompt('Shop', true, 'fix it'), 'Ask Claude Code to work on Shop: fix it');
  });

  test('days', () {
    double at(int y, int m, int d, int h) => DateTime(y, m, d, h).millisecondsSinceEpoch / 1000;
    final now = DateTime(2026, 12, 2, 0, 30);
    expect([for (final t in [at(2026, 12, 2, 0), at(2026, 12, 1, 23), at(2026, 11, 30, 5), at(2025, 12, 2, 5)]) dayWords(t, now)],
        ['Today', 'Yesterday', 'Monday 30 November', 'Tuesday 2 December 2025']);
  });

  testWidgets('a locked PC: "Unlock my PC" stands on Home only then, and nothing is sent before the yes', (tester) async {
    final opened = <String>[];
    final (s, pc) = await _pump(tester, Scaffold(body: HomePage(open: opened.add)), set: (s) => s.home = HomeInfo.fromJson({'at': 1, 'can_unlock': true}));
    await tester.tap(find.text('Unlock my PC'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect([pc.sent, opened], [isEmpty, isEmpty]);
    await tester.tap(find.text('Unlock my PC'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Unlock'));
    await tester.pumpAndSettle();
    expect(pc.sent, ['unlock my PC']);
    expect(opened, ['Chat']);
    s.home = HomeInfo.fromJson({'at': 2});
    s.notifyListeners();
    await tester.pump();
    expect(find.text('Unlock my PC'), findsNothing, reason: 'open again, or not set up');
  });

  testWidgets('the app opens on Home; a tap makes another agent the hero; Agents and Services open from it', (tester) async {
    await _pump(tester, const Shell(), set: (s) => s.agents = [_agent('one', 'working'), _agent('two', 'idle')]);
    expect(find.widgetWithText(Semantics, 'Home'), findsWidgets);
    expect(find.byType(HomePage), findsOneWidget);
    expect(find.textContaining('running'), findsNothing, reason: 'no "0 running"');
    expect(find.text('Details'), findsNothing, reason: 'a row without a task has none');
    expect(find.text('Plan limits'), findsNothing, reason: 'a PC not updated yet: the part is not there');
    await tester.tap(find.text('two'));
    await tester.pumpAndSettle();
    expect(tester.widget<Text>(find.text('two')).style!.fontSize, 20, reason: 'the hero now');
    expect(tester.widget<Text>(find.text('one')).style!.fontSize, 15);
    await tester.tap(find.text('Agents'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('Back'), findsOneWidget);
    await tester.tap(find.byTooltip('Back'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Services'));
    await tester.pumpAndSettle();
    expect(find.byType(McpPage), findsOneWidget);
    expect(find.text('Firecrawl'), findsOneWidget);
    expect(find.text('31, 12 usable'), findsOneWidget);
    expect(find.textContaining('AI tools'), findsNothing, reason: 'Core has not looked: no list');
  });

  testWidgets('Home shows only the numbers the PC gave', (tester) async {
    await _pump(tester, Scaffold(body: HomePage(open: (_) {})), set: (s) {
      s.home = HomeInfo.fromJson({
        'at': 1, 'week': {'requests': 9, 'done': 3}, 'today': {'requests': 2}, 'decisions': [_json('5', 'GRANTED')],
        'usage': [
          {'name': 'Claude Code', 'status': 'stale', 'words': 'Last known', 'age': '7 h ago', 'windows': [
            {'name': '5 hours', 'used': 93, 'value': '93% used', 'heat': 'high', 'resets': 'Resets 15:00'},
            {'name': 'This week', 'used': null, 'value': 'Not given', 'heat': null, 'resets': 'Reset time not given'},
          ]},
        ],
      });
    });
    expect(find.byType(LinearProgressIndicator), findsOneWidget, reason: 'no %: no bar');
    expect(find.text('Last known · 7 h ago'), findsOneWidget);
    expect(find.text('Tasks failed'), findsNothing, reason: 'not given: not shown, not 0');
    expect(find.text('0'), findsNothing);
    await tester.tap(find.text('See all'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Expired'), findsOneWidget);
    expect(find.textContaining('no answer'), findsNothing);
  });

  testWidgets('a new task sends exactly the sentence shown, once', (tester) async {
    var opened = '';
    final (_, pc) = await _pump(tester, Scaffold(body: HomePage(open: (p) => opened = p)));
    await tester.tap(find.text('New task'));
    await tester.pumpAndSettle();
    expect(tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Send')).onPressed, isNull, reason: 'nothing to send');
    await tester.tap(find.text('Shop'));
    await tester.tap(find.text('Claude Code'));
    await tester.enterText(find.byType(TextField), ' fix the login test ');
    await tester.pump();
    expect(find.text('Ask Claude Code to work on Shop: fix the login test'), findsOneWidget);
    expect(pc.sent, isEmpty);
    await tester.tap(find.text('Send'));
    await tester.pumpAndSettle();
    expect(pc.sent, ['Ask Claude Code to work on Shop: fix the login test']);
    expect(opened, 'Chat');
    // half-written words outlive a sheet that something else closed (a share, a shortcut); Cancel lets them go
    String words() => tester.widget<TextField>(find.byType(TextField)).controller!.text;
    await tester.tap(find.text('New task'));
    await tester.pumpAndSettle();
    expect(words(), '', reason: 'sent: gone');
    await tester.enterText(find.byType(TextField), 'half a thought');
    tester.state<NavigatorState>(find.byType(Navigator)).popUntil((r) => r.isFirst);
    await tester.pumpAndSettle();
    await tester.tap(find.text('New task'));
    await tester.pumpAndSettle();
    expect(words(), 'half a thought');
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('New task'));
    await tester.pumpAndSettle();
    expect(words(), '');
    expect(pc.sent, hasLength(1));
  });

  testWidgets('a narrow phone with big text: nothing runs over, and an agent keeps its name', (tester) async {
    // (the test's font is as wide as it is high, twice the phone's: big text without a scale)
    final (s, _) = await _pump(tester, Scaffold(body: HomePage(open: (_) {})), set: (s) {
      s.agents = [_agent('Codex', 'working', waiting: true), _agent('Hermes', 'working', waiting: true)];
      s.home = HomeInfo.fromJson({
        'at': 1, 'week': {'requests': 12345, 'worked_s': 360000}, 'today': {'requests': 2345}, 'decisions': [_json('5', 'GRANTED')],
        'usage': [{'name': 'Claude Code', 'status': 'stale', 'words': 'Last known', 'age': '13 hr 22 min ago', 'windows': [
          {'name': 'Current 5-hour session', 'used': 93, 'value': '93%', 'heat': 'high', 'resets': 'Resets 11:01 · in 1 hr 20 min'}]}],
      });
    });
    tester.view.devicePixelRatio = 1080 / 320; // 320 wide
    tester.view.physicalSize = const Size(1080, 9000);
    s.apply(RemoteEvent.fromJson({'type': 'MCP_CHANGED', 'data': <String, dynamic>{}}));
    await tester.pump();
    expect(tester.takeException(), isNull);
    expect(tester.getSize(find.text('Hermes')).width, greaterThan(60));
  });

  testWidgets('Decisions: a page that could not be read is said and asked again, never "nothing was asked"', (tester) async {
    final (_, pc) = await _pump(tester, const Scaffold());
    pc.fail = true;
    unawaited(tester.state<NavigatorState>(find.byType(Navigator)).push(MaterialPageRoute<void>(builder: (_) => const DecisionsPage())));
    await tester.pumpAndSettle();
    expect(find.text('Nothing was asked yet.'), findsNothing);
    pc.fail = false;
    await tester.tap(find.text('Try again'));
    await tester.pumpAndSettle();
    expect(find.textContaining('npm test 3'), findsOneWidget);
    expect(find.text('Try again'), findsNothing);
  });

  testWidgets('History: by day, the search here first, then one question to the PC, an old answer dropped', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch / 1000;
    final (_, pc) = await _pump(tester, const Scaffold(body: HistoryPage()), set: (s) {
      s.messages.addAll([
        Message(id: 1, role: 'user', text: 'old one', ts: now - 3 * 86400),
        Message(id: 2, role: 'user', text: 'open notepad', ts: now),
        Message(id: 3, role: 'assistant', text: 'Opened.', ts: now, replyTo: 2),
      ]);
    });
    expect(find.text('Today'), findsOneWidget);
    expect(find.text('old one'), findsOneWidget);
    expect(find.byTooltip('Send again'), findsNWidgets(2));
    await tester.enterText(find.byType(TextField), 'ope');
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('old one'), findsNothing);
    expect(pc.searches, isEmpty, reason: 'still typing');
    await tester.enterText(find.byType(TextField), 'opened');
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 450));
    expect(pc.searches.keys, ['opened'], reason: 'one question for all the letters');
    expect(find.text('open notepad'), findsOneWidget, reason: 'its answer has the word');
    await tester.enterText(find.byType(TextField), 'report');
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 450));
    pc.searches['report']!.complete((messages: [Message(id: 77, role: 'user', text: 'the report of May', ts: 5)], tasks: <Task>[]));
    await tester.pump();
    pc.searches['opened']!.complete((messages: [Message(id: 78, role: 'user', text: 'too late', ts: 5)], tasks: <Task>[]));
    await tester.pump();
    expect(find.text('the report of May'), findsOneWidget);
    expect(find.text('too late'), findsNothing);
    await tester.tap(find.byTooltip('Clear the search'));
    await tester.pump();
    expect(find.text('old one'), findsOneWidget);
  });
}

Map<String, dynamic> _json(String id, String status) => {'id': id, 'what': 'Run npm test', 'risk': 'LOW', 'asked_at': 1, 'decided_at': 2, 'status': status, 'by': 'desktop'};
