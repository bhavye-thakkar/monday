// A task's result is Markdown, drawn as the chat draws it (2026-11-23: the news routine's card showed "**Global and National Headlines**").
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/approvals.dart';
import 'package:monday_companion/ui/task_card.dart';
import 'package:monday_companion/ui/tasks_page.dart';

/// A PC that answers an approval when told to: [answer] with null took it, with a reason refused it.
class _SlowPc extends RemoteApi {
  _SlowPc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <(String, bool)>[];
  late Completer<void> answer;
  static final task0 = Task.fromJson({'id': 'T9', 'prompt': 'fix it', 'status': 'done', 'agent': 'claude_code', 'files': ['a/one.py', 'a/two.py', 'b/two.py', 'a/three.py', '.ssh/three.py']});
  @override
  Future<Task> task(String id) async => task0;
  @override
  Future<List<ChangedFile>> changes(String taskId) async =>
      const [ChangedFile(name: 'one.py', added: 3, removed: 1), ChangedFile(name: 'two.py', added: 9, removed: 9), ChangedFile(name: 'two.py', added: 8, removed: 8), ChangedFile(name: 'three.py', added: 7, removed: 7)];
  @override
  Future<void> decide(String approvalId, bool allow) {
    sent.add((approvalId, allow));
    return (answer = Completer<void>()).future;
  }
}

/// Past a new request's guard (approvals.dart guardMs; a Stopwatch: real time, not the test's).
Future<void> guarded(WidgetTester t) => t.runAsync(() => Future.delayed(const Duration(milliseconds: guardMs + 50)));

void main() {
  testWidgets('a task card shows its result without the Markdown markers', (tester) async {
    final session = Session();
    addTearDown(session.dispose);
    final task = Task.fromJson({'id': 'T1', 'prompt': 'tell me the news', 'status': 'done', 'agent': 'computer',
                                'result': 'Here are the news:\n\n**Global Headlines**\n- one'});
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: session,
      child: MaterialApp(home: Scaffold(body: TaskCard(task: task))),
    ));
    final shown = tester.widgetList<RichText>(find.byType(RichText)).map((r) => r.text.toPlainText()).join('\n');
    expect(shown, contains('Global Headlines'));
    expect(shown, isNot(contains('**')));
    expect(shown, contains('• one'));
  });

  testWidgets("a task's files with their counts; two files of one name without", (tester) async {
    final session = Session()..api = _SlowPc();
    addTearDown(session.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: const MaterialApp(home: TaskScreen(taskId: 'T9'))));
    await tester.pumpAndSettle();
    expect(find.text('b/two.py'), findsOneWidget);
    expect(find.text('+3 −1', findRichText: true), findsOneWidget);
    expect(find.textContaining('+9', findRichText: true), findsNothing, reason: 'not surely this one\'s');
    expect(find.textContaining('+7', findRichText: true), findsNothing, reason: 'the PC counted one of the two and left the other out: which, nobody here knows');
    expect(find.textContaining('against the last commit'), findsOneWidget);
  });

  testWidgets('a task the owner stopped is grey, a failed one red; one step is "1 step"', (tester) async {
    final session = Session();
    addTearDown(session.dispose);
    Future<void> show(String status, String error) => tester.pumpWidget(ChangeNotifierProvider.value(
        value: session,
        child: MaterialApp(theme: mondayTheme(), home: Scaffold(body: TaskCard(task: Task.fromJson({
          'id': 'T5', 'prompt': 'which apps are open', 'status': status, 'agent': 'hermes', 'error': error, 'progress': {'done': 1, 'total': 1}}))))));
    await show('cancelled', 'You stopped it.');
    expect(tester.widget<Text>(find.text('You stopped it.')).style?.color, Tokens.textMuted);
    expect(find.text('1 of 1 step'), findsOneWidget);
    await show('failed', 'No such window.');
    expect(tester.widget<Text>(find.text('No such window.')).style?.color, Tokens.redText);
  });

  // 2026-12-24: "Done", and nothing of the tests written before the agent began (docs/adr/0064)
  testWidgets("a coding task's tests, in the PC's words; from an older PC, or with no code changed, nothing", (tester) async {
    const line = '✓  Hidden tests passed · 6 of 6, written first by Claude Code';
    Task task(Map<String, dynamic> more) => Task.fromJson({'id': 'T6', 'prompt': 'add VAT to the shop', 'status': 'done', 'agent': 'codex', ...more});
    final session = Session();
    addTearDown(session.dispose);
    Future<void> show(Widget w) => tester.pumpWidget(ChangeNotifierProvider.value(value: session, child: MaterialApp(theme: mondayTheme(), home: w)));
    for (final older in [task({}), task({'tests_line': null}), task({'tests_line': ''})]) {
      await show(Scaffold(body: TaskCard(task: older)));
      expect(find.textContaining('ests'), findsNothing);
    }
    await show(Scaffold(body: TaskCard(task: task({'tests_line': line}))));
    expect(find.text(line), findsOneWidget);
    session.apply(RemoteEvent.fromJson({'type': 'TASK_PROGRESS', 'data': {'id': 'T6', 'prompt': 'add VAT to the shop', 'status': 'running', 'agent': 'codex', 'tests_line': line}}));
    await show(const TaskScreen(taskId: 'T6'));
    await tester.pump();
    expect(find.text(line), findsOneWidget, reason: 'on its own page too, while it runs');
    await tester.pumpWidget(const SizedBox());
  });

  // the owner's 👍 / 👎 (2026-12-01): on finished tasks only, the PC's verdict lit, a failed send said, never a silent "noted"
  testWidgets('a finished task offers thumbs; a running one does not', (tester) async {
    final session = Session();
    addTearDown(session.dispose);
    Widget card(Task t) => ChangeNotifierProvider.value(
        value: session, child: MaterialApp(home: Scaffold(body: TaskCard(task: t))));
    await tester.pumpWidget(card(Task.fromJson({'id': 'T2', 'prompt': 'open notepad', 'status': 'running', 'agent': 'computer'})));
    expect(find.byIcon(Icons.thumb_up_outlined), findsNothing);
    final done = Task.fromJson({'id': 'T3', 'prompt': 'open notepad', 'status': 'done', 'agent': 'computer', 'verdict': 'good'});
    expect(done.verdict, 'good');
    await tester.pumpWidget(card(done));
    expect(find.byIcon(Icons.thumb_up), findsOneWidget, reason: "the PC's verdict lights its thumb");
    expect(find.byIcon(Icons.thumb_down_outlined), findsOneWidget);
    expect(find.text('Thanks, noted'), findsOneWidget);
    final fresh = Task.fromJson({'id': 'T4', 'prompt': 'open notepad', 'status': 'failed', 'agent': 'computer'});
    await tester.pumpWidget(card(fresh));
    expect(find.text('How did it go?'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.thumb_up_outlined));
    await tester.pump();
    expect(find.text('Not saved: Not paired.'), findsOneWidget, reason: 'no PC: said, and the thumb stays dark');
    expect(fresh.verdict, isNull);
    await tester.tap(find.byIcon(Icons.thumb_down_outlined));
    await tester.pumpAndSettle();
    expect(find.text('What went wrong?'), findsOneWidget, reason: '👎 asks what it should have done');
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(find.text('What went wrong?'), findsNothing);
  });

  // the check is the PC's answer, never the tap's (2026-12-02); Deny and Allow send what they always sent
  testWidgets('an approval says Allowed only once the PC took it', (tester) async {
    final pc = _SlowPc();
    final session = Session()
      ..api = pc
      ..hello = Hello.fromJson({'capabilities': {'approve': true}});
    addTearDown(session.dispose);
    for (final (id, what) in [('7', 'npm test'), ('8', 'npm start')]) {
      session.approvals.add(Approval.fromJson({'id': id, 'what': 'Run a command: command: $what', 'risk': 'MEDIUM', 'asked_at': 0}));
    }
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: session,
      child: MaterialApp(home: Scaffold(body: Consumer<Session>(builder: (_, s, __) => ApprovalBanner(session: s)))),
    ));
    await tester.pumpAndSettle();
    expect(find.text('command: npm test'), findsOneWidget, reason: 'exactly what it runs, in full');
    expect(find.text('+1 more'), findsOneWidget);
    await guarded(tester);
    await tester.tap(find.text('Allow'));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('Allowed'), findsNothing, reason: 'no answer yet, so nothing is claimed');
    pc.answer.completeError(const ApiException(409, 'It is no longer waiting.'));
    await tester.pumpAndSettle();
    expect(find.text('Allowed'), findsNothing, reason: 'refused: the card stays');
    expect(find.text('Not answered: It is no longer waiting.'), findsOneWidget);
    await tester.tap(find.text('Deny'));
    await tester.pump(const Duration(milliseconds: 100));
    pc.answer.complete();
    await tester.pump(); // (the answer)
    await tester.pump(); // the next request never waits for a check to play: whole on its first frame, its buttons with it
    expect(find.text('command: npm start'), findsOneWidget);
    expect(find.text('Denied'), findsNothing);
    await guarded(tester);
    await tester.tap(find.text('Allow'));
    await tester.pump(const Duration(milliseconds: 100));
    pc.answer.complete();
    await tester.pump(const Duration(milliseconds: 700));
    expect(find.text('Allowed'), findsOneWidget, reason: 'nothing else asks: the check shows');
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(find.text('Allowed'), findsNothing);
    expect(pc.sent, [('7', true), ('7', false), ('8', true)]);
  });
}
