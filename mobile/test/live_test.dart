// The phone, live (docs/adr/0023): prompts linked to their task and answer by reply_to, what Monday does now, MCP and this phone's
// permissions as they change on the PC, and the Wi-Fi sweep that finds the PC.
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/prompts_page.dart';
import 'package:monday_companion/ui/task_card.dart';

RemoteEvent ev(String type, Map<String, dynamic> data) => RemoteEvent(type: type, ts: 1, data: data);

void main() {
  test('a prompt, its task and its answer, linked by reply_to; the newest prompt first', () {
    final s = Session();
    s.messages.addAll([
      Message(id: 1, role: 'user', text: 'open notepad', ts: 10),
      Message(id: 2, role: 'assistant', text: 'On it', ts: 11, taskId: 'T1', replyTo: 1),
      Message(id: 3, role: 'user', text: 'what is 12 times 12', ts: 20),
    ]);
    s.apply(ev('TASK_PROGRESS', {'id': 'T1', 'prompt': 'open notepad', 'status': 'running', 'now': 'Typing hello'}));
    s.apply(ev('MESSAGE_DELTA', {'message_id': -5, 'delta': '12 × 12 = ', 'reply_to': 3}));
    expect(s.prompts.map((p) => p.id), [3, 1]);
    final (newest, older) = (s.prompts[0], s.prompts[1]);
    expect(s.taskFor(older)!.now, 'Typing hello');
    expect(s.taskFor(newest), isNull);
    expect(s.answersFor(newest).single.text, '12 × 12 = ');
    expect(promptState(s, older), (word: 'RUNNING', color: promptState(s, older).color, line: 'Typing hello'));
    expect(promptState(s, newest).word, 'ANSWERING', reason: 'a reply still streaming');
  });

  // 2026-12-24: both have negative ids, so they stood before the oldest message: at the very top of the chat
  test('a reply being written and words not sent yet stand after everything the PC keeps, in the order they came', () {
    final s = Session();
    s.messages.addAll([
      Message(id: 900, role: 'assistant', text: 'earlier', ts: 900),
      Message(id: -1, role: 'user', text: 'not sent', ts: 910, source: 'phone'),
      Message(id: -2, role: 'user', text: 'not sent either', ts: 910, source: 'phone'),
    ]);
    s.apply(ev('MESSAGE_CREATED', {'id': 901, 'role': 'user', 'text': 'why is the sky blue', 'ts': 920}));
    s.apply(RemoteEvent(type: 'MESSAGE_DELTA', ts: 921, data: {'message_id': -777, 'delta': 'Because', 'reply_to': 901}));
    expect(s.shown.map((m) => m.id), [900, 901, -1, -2, -777]);
    s.apply(ev('MESSAGE_CREATED', {'id': 902, 'role': 'assistant', 'text': 'Because of the air.', 'ts': 930, 'reply_to': 901, 'replaces': -777}));
    expect(s.shown.map((m) => m.id), [900, 901, 902, -1, -2]);
  });

  test('another AI takes the reply over: its words alone, as in the PC\'s window', () {
    final s = Session();
    void piece(String words, String? by) => s.apply(ev('MESSAGE_DELTA', {'message_id': -5, 'delta': words, 'model': by, 'reply_to': 3}));
    piece('The sky ', 'one');
    piece('is', 'one');
    expect(s.messages.single.text, 'The sky is');
    piece('Light ', 'two');
    piece('scatters.', 'two');
    expect(s.messages.single.text, 'Light scatters.');
  });

  test('MCP changes and this phone\'s permissions arrive live', () {
    final s = Session();
    s.hello = Hello.fromJson({'pc': {'name': 'MSI'}, 'state': 'IDLE', 'capabilities': {'approve': true, 'control': true}});
    final v = s.mcpVersion;
    s.apply(ev('MCP_CHANGED', {'id': 'fc', 'state': 'connected', 'tools': 31}));
    s.apply(ev('CAPABILITIES', {'capabilities': {'approve': false, 'control': true}}));
    expect(s.mcpVersion, v + 1);
    expect((s.hello!.canApprove, s.hello!.canControl), (false, true));
  });

  test('the sweep covers the phone\'s own /24 but itself, and only private addresses count', () {
    final hosts = sweepHosts('192.168.29.189');
    expect(hosts.length, 253);
    expect(hosts, allOf(contains('192.168.29.172'), isNot(contains('192.168.29.189'))));
    expect([isPrivate('192.168.29.1'), isPrivate('10.2.3.4'), isPrivate('172.20.0.1'), isPrivate('8.8.8.8')], [true, true, true, false]);
  });

  test("the PC took a prompt up: WORKING from its word, not a timer; then the task's own states, CHECKING among them (2026-11-12)", () {
    final s = Session();
    final now = DateTime.now().millisecondsSinceEpoch / 1000;
    s.messages.add(Message(id: 7, role: 'user', text: 'research the tides', ts: now - 120)); // two minutes ago: a timer here said NO REPLY
    expect(promptState(s, s.messages.single).word, 'NO REPLY');
    s.apply(ev('PROMPT_ROUTED', {'message_id': 7, 'intent': 'RESEARCH'}));
    expect(promptState(s, s.messages.single), (word: 'WORKING', color: promptState(s, s.messages.single).color, line: 'Looking it up…'));
    s.messages.add(Message(id: 8, role: 'user', text: 'old one', ts: now - 3600, intent: 'CHAT')); // taken up an hour ago, nothing since
    expect(promptState(s, s.messages.last).word, 'NO ANSWER', reason: 'never WORKING for ever');
    final t = Task.fromJson({'id': 'T9', 'status': 'verifying', 'files': ['E:/proj/a.py', 'E:/proj/b.py']});
    expect((t.live, TaskCard.word(t.status), t.files.length), (true, 'CHECKING', 2));
  });
}
