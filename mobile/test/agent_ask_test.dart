// One of the owner's own agents (Claude Code, Codex) asks through the PC (docs/adr/0055): it is answered on its own route, with the same guard.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/approvals.dart';
import 'package:monday_companion/ui/ask_parts.dart';
import 'package:provider/provider.dart';

class _Pc extends RemoteApi {
  _Pc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <(String, bool, Map<String, String>?, String)>[];
  String? why;
  @override
  Future<void> decide(String approvalId, bool allow) async => fail('an agent\'s ask never goes to Monday\'s own approvals');
  @override
  Future<String?> answerAsk(String id, bool allow, {Map<String, String>? answers, String note = ''}) async {
    sent.add((id, allow, answers, note));
    return why;
  }
}

Map<String, dynamic> _json(String id, {List? questions, bool canNote = false, bool plan = false}) => {
      'id': id, 'agent': 'Codex', 'place': 'in a terminal', 'project': 'shop', 'what': 'Wants to run a command: git push origin $id', 'risk': 'MEDIUM',
      'asked_at': 0, 'flags': ['it leaves this PC'], 'questions': questions, 'can_note': canNote, 'plan': plan,
    };
final _questions = [
  {'question': 'Which port?', 'multiSelect': false, 'options': [{'label': '3000', 'description': 'the usual one'}, {'label': '8080', 'description': ''}]},
  {'question': 'Which parts?', 'multiSelect': true, 'options': [{'label': 'Cart', 'description': ''}, {'label': 'Search', 'description': ''}]},
];

void main() {
  Future<(Session, _Pc)> show(WidgetTester tester, Map<String, dynamic> ask) async {
    tester.view.physicalSize = const Size(1080, 3600);
    tester.view.devicePixelRatio = 2.5;
    addTearDown(tester.view.reset);
    final pc = _Pc();
    final s = Session()
      ..api = pc
      ..hello = Hello.fromJson({'capabilities': {'approve': true}});
    addTearDown(s.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: s,
      child: MaterialApp(home: Scaffold(body: Consumer<Session>(builder: (_, s, __) => ApprovalBanner(session: s)))),
    ));
    s.apply(RemoteEvent.fromJson({'type': 'ASK', 'data': ask}));
    await tester.pump();
    return (s, pc);
  }

  var now = 0; // the guard's clock
  setUp(() => AnswerGuard.now = () => now);
  Future<void> later(WidgetTester t) {
    now += guardMs + 50;
    return t.runAsync(() => Future.delayed(Duration.zero));
  }

  Future<void> end(WidgetTester t) async {
    await t.pump(const Duration(seconds: 2));
    await t.pumpAndSettle();
  }

  testWidgets('an agent asks by name, on its own route, behind the same guard, and its note goes along', (tester) async {
    final (s, pc) = await show(tester, _json('a1'));
    expect(find.text('Codex asks'), findsOneWidget);
    expect(find.textContaining('git push origin a1'), findsOneWidget);
    expect(find.text('Worth a second look: it leaves this PC'), findsOneWidget);
    expect(find.text('in a terminal · shop'), findsOneWidget);
    await tester.tap(find.text('Allow'));
    expect(pc.sent, isEmpty, reason: 'the first 600 ms');
    await later(tester);
    await tester.tap(find.text('Add a note'));
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'use a branch');
    await tester.pump();
    await tester.tap(find.text('Allow'));
    await tester.pump();
    expect(pc.sent, isEmpty, reason: 'a yes cannot carry a note to this session');
    s.apply(RemoteEvent.fromJson({'type': 'ASK', 'data': _json('b2')})); // another one behind it: the note stays
    await tester.pump();
    expect(find.text('use a branch'), findsOneWidget);
    await tester.tap(find.text('Deny'));
    await tester.pump();
    expect(pc.sent, [('a1', false, null, 'use a branch')]);
    await tester.pump();
    expect(find.textContaining('git push origin b2'), findsOneWidget);
    expect(find.text('use a branch'), findsNothing, reason: 'the next ask starts empty');
    s.apply(RemoteEvent.fromJson({'type': 'ASK_DONE', 'data': {'id': 'b2'}}));
    await end(tester);
    expect(find.textContaining('git push'), findsNothing, reason: 'answered on the PC: the card goes');
  });

  testWidgets('a question is sent once every one has an answer', (tester) async {
    final (_, pc) = await show(tester, _json('q1', questions: _questions));
    await later(tester);
    await tester.tap(find.text('3000'));
    await tester.pump();
    await tester.tap(find.text('Send'));
    await tester.pump();
    expect(pc.sent, isEmpty, reason: 'one question is still open');
    await tester.tap(find.text('8080')); // one choice: it takes the other's place
    await tester.tap(find.text('Cart'));
    await tester.enterText(find.byType(TextField).last, 'and the footer');
    await tester.pump();
    await tester.tap(find.text('Send'));
    await tester.pump();
    expect(pc.sent.single.$3, {'Which port?': '8080', 'Which parts?': 'Cart, and the footer'});
    expect((pc.sent.single.$1, pc.sent.single.$2, pc.sent.single.$4), ('q1', true, ''));
    await end(tester);
  });

  testWidgets('a plan is changed, not denied, and a note that could not go is said', (tester) async {
    final (_, pc) = await show(tester, _json('p1', plan: true, canNote: true));
    pc.why = 'the session had just stopped';
    await later(tester);
    expect(find.text('Change plan'), findsOneWidget);
    await tester.tap(find.text('Add a note'));
    await tester.pump();
    await tester.enterText(find.byType(TextField), 'tests first');
    await tester.pump();
    await tester.tap(find.text('Allow'));
    await tester.pump();
    await tester.pump();
    expect(pc.sent.single, ('p1', true, null, 'tests first'));
    expect(find.textContaining('the session had just stopped'), findsOneWidget);
    await end(tester);
  });

  test('own words take a single choice\'s place, and nothing is sent half answered', () {
    final qs = [for (final q in _questions) AskQuestion.fromJson(Map<String, dynamic>.from(q))];
    final d = AskDraft();
    expect(askAnswers(qs, d), isNull);
    d.ownFor('Which port?').text = ' 9000 ';
    d.picks['Which parts?'] = {'Search', 'Cart'};
    expect(askAnswers(qs, d), {'Which port?': '9000', 'Which parts?': 'Cart, Search'});
    expect(askAnswers(qs, null), isNull);
    d.dispose();
  });
}
