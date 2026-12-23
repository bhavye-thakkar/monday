// An edited or regenerated message (2026-12-18, Phase 6): the chat shows its newest version and only Monday's replies to that one; Edit and
// Regenerate make a new version of the owner's newest message; a reaction the PC kept shows on its message.
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';

Message _m(int id, String role, String text, {int? replyTo, int? editOf}) =>
    Message.fromJson({'id': id, 'role': role, 'text': text, 'ts': id, 'reply_to': replyTo, 'edit_of': editOf});

void main() {
  test('only the newest version of an edited message and its replies are shown', () {
    final s = Session();
    addTearDown(s.dispose);
    s.messages.addAll([
      _m(1, 'user', 'hi'),
      _m(2, 'assistant', 'Hello!', replyTo: 1),
      _m(3, 'user', "what's 2+2"),
      _m(4, 'assistant', '5', replyTo: 3),
      _m(5, 'user', "what's 2+2?", editOf: 3),
      _m(6, 'assistant', '4', replyTo: 5),
      _m(7, 'user', "what's 2+2??", editOf: 3),
    ]);
    expect(s.shown.map((m) => m.id), [1, 2, 7]);
    expect(s.lastOwnId, 7);
    s.messages.add(_m(8, 'assistant', 'Four.', replyTo: 7));
    expect(s.shown.map((m) => m.id), [1, 2, 7, 8]);
  });

  test('an earlier message edited: what was said after the old version goes with it (2026-12-20)', () {
    final s = Session();
    addTearDown(s.dispose);
    s.messages.addAll([
      _m(1, 'user', 'hi'),
      _m(2, 'assistant', 'Hello!', replyTo: 1),
      _m(3, 'user', 'and you?'),
      _m(4, 'assistant', 'Fine.', replyTo: 3),
      Message.fromJson({'id': 5, 'role': 'user', 'text': 'hello', 'ts': 5, 'edit_of': 1, 'hides': [2, 3, 4]}),
      _m(6, 'assistant', 'Hey!', replyTo: 5),
    ]);
    expect(s.shown.map((m) => m.id), [5, 6]);
    expect(s.lastOwnId, 5);
  });

  test('a thread with no edits is shown as it is', () {
    final s = Session();
    addTearDown(s.dispose);
    s.messages.addAll([_m(1, 'user', 'hi'), _m(2, 'assistant', 'Hello!', replyTo: 1)]);
    expect(identical(s.shown, s.messages), isTrue);
    expect(s.lastOwnId, 1);
  });

  test('reactions and versions come from the PC', () {
    final m = Message.fromJson({'id': 9, 'role': 'user', 'text': 'x', 'ts': 1, 'reactions': ['👍', '🎉'], 'edit_of': 3});
    expect(m.reactions, ['👍', '🎉']);
    expect(m.editOf, 3);
    expect(Message.fromJson({'id': 1, 'role': 'user', 'text': 'x', 'ts': 1}).reactions, isEmpty);
    expect(Message.fromJson({'id': 2, 'role': 'assistant', 'text': 'x', 'ts': 1, 'bot': 'Scout'}).bot, 'Scout');
  });
}
