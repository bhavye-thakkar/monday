// The look (2026-12-02): Monday's pal wears the real state and stands still when asked to; the request over every page keeps Deny and Allow in
// reach on a small phone with big text and the keyboard open; the lock is drawn on Allow only where it will be asked for.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/prefs.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/agents_page.dart';
import 'package:monday_companion/ui/pet.dart';
import 'package:monday_companion/ui/shell.dart';
import 'package:monday_companion/ui/tasks_page.dart';
import 'package:provider/provider.dart';

Session _session({Connection state = Connection.connected}) {
  final s = Session()
    ..creds = const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: '')
    ..state = state
    ..hello = Hello.fromJson({'capabilities': {'approve': true, 'control': true}})
    ..agents = [
      AgentRow.fromJson({'id': 'a', 'name': 'Codex the second one', 'kind': 'coder', 'task_id': 'TASK-1', 'state': 'waiting', 'waiting': true, 'step': 'npm test', 'tool': 'terminal'}),
      AgentRow.fromJson({'id': 'b', 'name': 'Computer', 'kind': 'computer', 'state': 'working', 'step': 'Typing', 'progress': {'done': 2, 'total': 5}}),
    ];
  s.tasks['TASK-1'] = Task.fromJson({
    'id': 'TASK-1', 'prompt': 'Run the tests', 'status': 'done', 'agent': 'codex', 'started': 1.0, 'ended': 2.0, 'source': 'window', 'result': 'Done.',
    'steps': [{'n': 1, 'tool': 'terminal', 'action': 'run', 'target': 'pytest', 'status': 'done', 'verified': true, 'took': 3.1}],
  });
  s.approvals.addAll([
    Approval.fromJson({'id': '1', 'task_id': 'TASK-1', 'what': 'Run a command: command: npm test -- --watch=false', 'risk': 'MEDIUM', 'asked_at': 1, 'agent': 'Codex'}),
    Approval.fromJson({'id': '2', 'what': 'Delete a file', 'risk': 'HIGH', 'asked_at': 1}),
  ]);
  addTearDown(s.dispose);
  return s;
}

Future<void> _pump(WidgetTester tester, Session s, Widget page, {double text = 1, double keyboard = 0}) async {
  tester.view
    ..devicePixelRatio = 1
    ..physicalSize = const Size(320, 640)
    ..padding = FakeViewPadding(top: 24, bottom: keyboard > 0 ? 0 : 16)
    ..viewInsets = FakeViewPadding(bottom: keyboard);
  tester.platformDispatcher.textScaleFactorTestValue = text;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  await tester.pumpWidget(ChangeNotifierProvider.value(value: s, child: MaterialApp(theme: mondayTheme(), home: page)));
  await tester.pump(const Duration(milliseconds: 400));
}

Future<void> _end(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(seconds: 1));
}

void main() {
  tearDown(() => Tokens.light = false);

  test("the pal's face is the state's", () {
    for (final light in [false, true]) {
      Tokens.light = light;
      expect([for (final w in ['working', 'running', 'waiting', 'done', 'failed', 'idle', 'something new']) moodOf(w)],
          [Mood.working, Mood.working, Mood.asking, Mood.done, Mood.failed, Mood.idle, Mood.idle]);
    }
  });

  testWidgets('the pal moves only in sight and with motion on', (tester) async {
    Widget pal({bool off = false, bool seen = true}) =>
        MediaQuery(data: MediaQueryData(disableAnimations: off), child: TickerMode(enabled: seen, child: const Pal(Mood.working)));
    await tester.pumpWidget(pal());
    expect(beat.runs, isTrue);
    await tester.pumpWidget(pal(off: true));
    expect(beat.runs, isFalse, reason: 'motion is off');
    await tester.pumpWidget(pal(seen: false));
    expect(beat.runs, isFalse, reason: 'its page is out of sight');
    await tester.pumpWidget(pal());
    expect(beat.runs, isTrue);
    await tester.pumpWidget(const SizedBox());
    expect(beat.runs, isFalse, reason: 'nobody draws it');
  });

  for (final text in [1.0, 1.3, 2.0]) {
    for (final keyboard in [0.0, 260.0]) {
      testWidgets('320 x 640, text $text, keyboard $keyboard: nothing runs over, Deny and Allow stay in reach', (tester) async {
        for (final state in [Connection.connected, Connection.disconnected]) {
          final s = _session(state: state);
          for (final tab in ['Home', 'Chat', 'Tasks']) {
            await _pump(tester, s, const Shell(), text: text);
            await tester.tap(find.text(tab).last);
            tester.view.viewInsets = FakeViewPadding(bottom: keyboard);
            await tester.pump(const Duration(milliseconds: 600));
            await tester.pump(const Duration(milliseconds: 600));
            expect(tester.takeException(), isNull, reason: '$tab, $state');
            for (final word in ['Deny', 'Allow']) {
              final at = tester.getRect(find.text(word));
              expect(at.top >= 24 && at.bottom <= 640 - keyboard, isTrue, reason: '$word at $at on $tab, $state');
            }
            await _end(tester);
          }
        }
      });
    }
    testWidgets("320 x 640, text $text: a task's page and the agents", (tester) async {
      for (final page in const [TaskScreen(taskId: 'TASK-1'), AgentsPage()]) {
        await _pump(tester, _session(), page, text: text);
        expect(tester.takeException(), isNull);
        await _end(tester);
      }
    });
  }

  testWidgets('the lock is on Allow only while it will be asked for', (tester) async {
    addTearDown(() => prefs.lockAllow = false);
    await _pump(tester, _session(), const Shell());
    expect(find.byIcon(Icons.lock_outline_rounded), findsNothing);
    await _end(tester);
    prefs.lockAllow = true;
    await _pump(tester, _session(), const Shell());
    expect(find.descendant(of: find.byType(FilledButton), matching: find.byIcon(Icons.lock_outline_rounded)), findsOneWidget);
    await _end(tester);
  });

  test('words on the light of a state can be read', () {
    double ratio(Color a, Color b) {
      final l = [a.computeLuminance(), b.computeLuminance()]..sort();
      return (l[1] + 0.05) / (l[0] + 0.05);
    }

    for (final light in [false, true]) {
      Tokens.light = light;
      for (final tint in [Tokens.tintAsk, Tokens.tintDone, Tokens.tintFailed, Tokens.tintRunning, Tokens.tintRest]) {
        expect(ratio(Tokens.text, Color.alphaBlend(tint.withValues(alpha: light ? 0.28 : 0.5), Tokens.card)), greaterThanOrEqualTo(4.5), reason: '$tint at its strongest, light: $light');
      }
      // (a request's quieter words, at its card's foot: the light's middle lies under it)
      expect(ratio(Tokens.textNav, Color.alphaBlend(Tokens.tintAsk.withValues(alpha: light ? 0.28 : 0.4), Tokens.card)), greaterThanOrEqualTo(4.5));
      expect(ratio(Tokens.text, Tokens.own), greaterThanOrEqualTo(4.5));
    }
  });
}
