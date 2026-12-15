// A task finished on the PC rings the phone, once, only while Monday is out of sight (2026-12-05, Notes.kt): Monday's own tasks
// (TASK_COMPLETED / TASK_FAILED) and the owner's Claude Code / Codex sessions the PC watches (an AGENTS row going working -> done).
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';

RemoteEvent _ev(String type, Map<String, dynamic> data) => RemoteEvent.fromJson({'type': type, 'data': data});
Map<String, dynamic> _watched(String state) =>
    {'id': 'watched:abc', 'name': 'Fix the login', 'kind': 'watched', 'state': state, 'step': 'All tests pass', 'tool': 'claude_code'};

void main() {
  testWidgets('finished tasks notify once, out of sight only', (tester) async {
    final rung = <Map>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('monday/files'), (call) async {
      if (call.method == 'notifyTask') rung.add(call.arguments as Map);
      return null;
    });
    final s = Session();
    addTearDown(s.dispose);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    s.apply(_ev('TASK_COMPLETED', {'id': 'T-1', 'prompt': 'seen on screen', 'status': 'done'}));
    expect(rung, isEmpty, reason: 'in sight, the card says it');

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    s.apply(_ev('TASK_COMPLETED', {'id': 'T-2', 'prompt': 'make the report', 'status': 'done', 'result': 'Saved report.md'}));
    s.apply(_ev('TASK_COMPLETED', {'id': 'T-2', 'prompt': 'make the report', 'status': 'done'})); // a replay after a reconnect
    s.apply(_ev('TASK_FAILED', {'id': 'T-3', 'prompt': 'open the site', 'status': 'failed', 'error': 'No network'}));
    expect(rung.map((r) => (r['id'], r['title'], r['text'])), [
      ('T-2', 'Done: make the report', 'Saved report.md'),
      ('T-3', 'Failed: open the site', 'No network'),
    ]);

    rung.clear();
    s.apply(_ev('AGENTS', {'agents': [_watched('working')]}));
    s.apply(_ev('AGENTS', {'agents': [_watched('working')]}));
    expect(rung, isEmpty);
    s.apply(_ev('AGENTS', {'agents': [_watched('done')]}));
    s.apply(_ev('AGENTS', {'agents': [_watched('done')]})); // still done: no second ring
    expect(rung.map((r) => (r['id'], r['title'], r['text'])), [('watched:abc', 'Done: Fix the login', 'All tests pass')]);
  });
}
