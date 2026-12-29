// The chips over the message box (2026-12-02): a tap fills and never sends, Keep and a long press change the list, and Forget this PC clears
// the pairing but not the owner's own choices.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/prefs.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/quick_replies.dart';

class _Slow implements FlutterSecureStorage {
  final answer = Completer<Map<String, String>>();
  @override
  dynamic noSuchMethod(Invocation i) => i.memberName == #readAll ? answer.future : super.noSuchMethod(i);
}

void main() {
  testWidgets('the answers to a question are buttons, and a tap sends that one', (tester) async {
    final m = Message.fromJson({'id': 1, 'role': 'assistant', 'text': 'Which one?', 'ts': 1.0, 'options': ['Detailed', 3, 'Regular']});
    expect(m.options, ['Detailed', 'Regular']);
    expect(Message.fromJson({'id': 2}).options, isEmpty);
    final sent = <String>[];
    await tester.pumpWidget(MaterialApp(theme: mondayTheme(), home: Scaffold(body: AnswerChips(options: m.options, onPick: sent.add))));
    await tester.tap(find.text('Regular'));
    expect(sent, ['Regular']);
    expect(tester.getSize(find.ancestor(of: find.text('Regular'), matching: find.byType(GestureDetector)).first).height, greaterThanOrEqualTo(48));
  });

  testWidgets('a tap fills; Keep, remove, Undo; twelve at most', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    final box = TextEditingController(), focus = FocusNode();
    await tester.pumpWidget(MaterialApp(
      theme: mondayTheme(),
      home: Scaffold(body: Column(children: [QuickReplies(box: box, focus: focus), TextField(controller: box, focusNode: focus)])),
    ));
    expect(find.text('Keep'), findsNothing, reason: 'nothing written yet');
    await tester.tap(find.text('Run the tests'));
    await tester.pump();
    expect((box.text, box.selection.baseOffset, focus.hasFocus), ('Run the tests', 13, true));
    expect(find.text('Keep'), findsNothing, reason: 'it is a chip already');
    await tester.tap(find.text('What are you doing now?'));
    await tester.pump();
    expect(box.text, 'Run the tests\nWhat are you doing now?', reason: 'after what is written');
    box.text = ' ship it ';
    await tester.pump();
    await tester.tap(find.text('Keep'));
    await tester.pump();
    expect(prefs.quickReplies, ['ship it', ...kQuickReplies]);
    focus.unfocus();
    await tester.pump();
    expect(find.text('ship it'), findsNothing, reason: 'written and not in the box: no chips');
    box.clear();
    await tester.pump();
    await tester.longPress(find.text('ship it'));
    await tester.pumpAndSettle();
    expect(prefs.quickReplies, kQuickReplies);
    expect(box.text, '', reason: 'a long press only removes');
    await tester.tap(find.text('Undo'));
    await tester.pump();
    expect(prefs.quickReplies.first, 'ship it');
    final again = Prefs();
    await again.load();
    expect(again.quickReplies, prefs.quickReplies, reason: 'kept on the phone');
    await prefs.setQuickReplies([for (var i = 0; i < kQuickMost; i++) 'q$i']);
    focus.requestFocus();
    box.text = 'one more';
    await tester.pump();
    expect(find.text('Keep'), findsNothing);
    await prefs.setQuickReplies(const []);
    await again.load();
    expect(again.quickReplies, isEmpty, reason: 'none is a choice too, not the defaults');
    await tester.pumpAndSettle();
  });

  testWidgets('a slow keystore holds the start 3 s, and the screen lock before Allow still counts when it answers', (tester) async {
    final slow = _Slow(), p = Prefs(slow);
    var up = false;
    unawaited(p.load().then((_) => up = true));
    await tester.pump(const Duration(seconds: 4));
    expect((up, p.lockAllow), (true, false));
    slow.answer.complete({'pref_lock_allow': '1'});
    await tester.pump();
    expect(p.lockAllow, isTrue);
  });

  test('forgetting the PC keeps the owner\'s choices', () async {
    FlutterSecureStorage.setMockInitialValues({'device_id': '1', 'secret': 's', 'pref_look': 'light', 'pref_lock_allow': '1'});
    final store = CredentialStore();
    expect((await store.load())!.deviceId, '1');
    await store.clear();
    expect(await store.load(), isNull);
    final p = Prefs();
    await p.load();
    expect((p.look, p.lockAllow), ('light', true));
    FlutterSecureStorage.setMockInitialValues({'pref_quick_replies': 'not json', 'pref_look': 'light'});
    await p.load();
    expect(p.look, 'light', reason: 'one broken value spoils nothing else');
  });
}
