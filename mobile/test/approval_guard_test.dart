// A request that just came up can't be answered by a tap meant for what was there before it (approvals.dart AnswerGuard, 2026-12-02): nothing
// is sent in its first 600 ms, a deliberate press after that always is, once; the next request is guarded by itself.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/prefs.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/approvals.dart';
import 'package:provider/provider.dart';

class _Pc extends RemoteApi {
  _Pc() : super(const Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: ''));
  final sent = <(String, bool)>[];
  Completer<void>? hold;
  @override
  Future<void> decide(String approvalId, bool allow) async {
    sent.add((approvalId, allow));
    await hold?.future;
  }
}

Approval _ask(String id) => Approval.fromJson({'id': id, 'what': 'Run a command: command: npm test $id', 'risk': 'LOW', 'asked_at': 0});
int _now = 0; // the guard's clock
Future<void> _later(WidgetTester t, int ms) {
  _now += ms;
  return t.runAsync(() => Future.delayed(Duration.zero));
}

void main() {
  setUp(() => AnswerGuard.now = () => _now);
  testWidgets('a tap in the first 600 ms sends nothing, the next press sends once', (tester) async {
    final pc = _Pc();
    final s = Session()
      ..api = pc
      ..hello = Hello.fromJson({'capabilities': {'approve': true}});
    addTearDown(s.dispose);
    s.approvals.addAll([_ask('7'), _ask('8')]);
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: s,
      child: MaterialApp(home: Scaffold(body: Consumer<Session>(builder: (_, s, __) => ApprovalBanner(session: s)))),
    ));
    await tester.tap(find.text('Allow'));
    await tester.tap(find.text('Deny'));
    final slow = await tester.startGesture(tester.getCenter(find.text('Allow'))); // begun too soon, let go late
    await _later(tester, 300);
    s.apply(RemoteEvent.fromJson({'type': 'MCP_CHANGED', 'data': <String, dynamic>{}}));
    await tester.pump(); // the same request drawn again: its time goes on
    await _later(tester, guardMs - 250);
    await slow.up();
    await tester.pump();
    expect(pc.sent, isEmpty, reason: 'a press that began too soon stays nothing');
    pc.hold = Completer();
    await tester.tap(find.text('Allow'));
    await tester.tap(find.text('Allow'));
    await tester.pump();
    expect(pc.sent, [('7', true)], reason: 'a double tap is one answer');
    pc.hold!.complete();
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('npm test 8'), findsOneWidget, reason: 'the next one shows at once');
    await tester.tap(find.text('Allow'));
    expect(pc.sent, hasLength(1), reason: 'and has a guard of its own');
    await _later(tester, guardMs + 50);
    await tester.tap(find.text('Deny'));
    await tester.pump();
    expect(pc.sent, [('7', true), ('8', false)]);
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
  });

  Future<(Session, _Pc)> show(WidgetTester tester, List<String> ids) async {
    final pc = _Pc();
    final s = Session()
      ..api = pc
      ..hello = Hello.fromJson({'capabilities': {'approve': true}});
    addTearDown(s.dispose);
    s.approvals.addAll(ids.map(_ask));
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: s,
      child: MaterialApp(home: Scaffold(body: Consumer<Session>(builder: (_, s, __) => ApprovalBanner(session: s)))),
    ));
    return (s, pc);
  }

  testWidgets('a second finger does not free a press that began too soon', (tester) async {
    final (s, pc) = await show(tester, ['6', '7']);
    final gone = await tester.startGesture(tester.getCenter(find.text('Allow')), pointer: 5);
    s.apply(RemoteEvent.fromJson({'type': 'PERMISSION_EXPIRED', 'data': {'id': '6'}}));
    await tester.pump();
    await gone.up(); // (its card went under the finger: it blocks nothing after it)
    await tester.pump();
    final soon = await tester.startGesture(tester.getCenter(find.text('Allow')), pointer: 1);
    await _later(tester, guardMs + 50);
    final other = await tester.startGesture(tester.getCenter(find.text('Deny')), pointer: 2);
    await other.cancel();
    await soon.up();
    await tester.pump();
    expect(pc.sent, isEmpty);
    await tester.tap(find.text('Allow'));
    await tester.pump();
    expect(pc.sent, [('7', true)], reason: 'the next press counts');
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
  });

  testWidgets('a request that came up under another page is new when that page goes', (tester) async {
    final (s, pc) = await show(tester, []);
    final nav = tester.state<NavigatorState>(find.byType(Navigator));
    unawaited(nav.push(MaterialPageRoute<void>(builder: (_) => const Scaffold())));
    await tester.pumpAndSettle();
    s.apply(RemoteEvent.fromJson({'type': 'PERMISSION_REQUIRED', 'data': {'id': '7', 'what': 'Run a command: command: rm x', 'risk': 'HIGH'}}));
    await tester.pump();
    await _later(tester, guardMs + 50);
    nav.pop();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    await tester.tap(find.text('Allow'));
    await tester.pump();
    expect(pc.sent, isEmpty, reason: 'nobody saw it before');
    await _later(tester, guardMs + 50);
    await tester.tap(find.text('Allow'));
    await tester.pump();
    expect(pc.sent, [('7', true)]);
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
  });

  testWidgets("the phone's lock before Allow: asked only when switched on, never for Deny, and only a yes sends", (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    const files = MethodChannel('monday/files');
    final phone = tester.binding.defaultBinaryMessenger;
    final asked = <dynamic>[];
    Future<String?> Function() lock = () async => 'no';
    phone.setMockMethodCallHandler(files, (c) {
      asked.add(c.arguments);
      return lock();
    });
    addTearDown(() => phone.setMockMethodCallHandler(files, null));
    addTearDown(() => prefs.setLockAllow(false));
    final pc = _Pc();
    final s = Session()
      ..api = pc
      ..hello = Hello.fromJson({'capabilities': {'approve': true}});
    addTearDown(s.dispose);
    s.approvals.addAll([for (var i = 1; i < 6; i++) _ask('$i')]);
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: s,
      child: MaterialApp(home: Scaffold(body: Consumer<Session>(builder: (_, s, __) => ApprovalBanner(session: s)))),
    ));
    Future<void> press(String what) async {
      await _later(tester, guardMs + 50);
      await tester.tap(find.text(what));
      await tester.pump();
      await tester.pump();
    }

    await press('Allow');
    expect(pc.sent, [('1', true)]);
    expect(asked, isEmpty, reason: 'off: never asked');
    await prefs.setLockAllow(true);
    await press('Deny');
    expect(pc.sent.last, ('2', false));
    expect(asked, isEmpty, reason: 'a Deny needs no lock');
    await press('Allow');
    expect(asked.single['detail'], 'Run a command: command: npm test 3');
    lock = () async => 'busy';
    await press('Allow');
    lock = () async => throw PlatformException(code: 'files');
    await press('Allow');
    expect(pc.sent, hasLength(2), reason: 'no, busy and an error send nothing');
    lock = () async => 'none';
    await press('Allow');
    expect(pc.sent, hasLength(2));
    expect(find.textContaining('has no screen lock'), findsOneWidget);
    lock = () async => 'yes';
    await press('Allow');
    expect(pc.sent.last, ('3', true));
    final open = Completer<String?>();
    lock = () => open.future;
    await press('Allow');
    s.approvals.removeWhere((a) => a.id == '4'); // answered on the PC meanwhile
    open.complete('yes');
    await tester.pump();
    await tester.pump();
    expect(pc.sent, hasLength(3), reason: 'a request that is gone is not answered');
    await tester.pump(const Duration(seconds: 12));
    await tester.pumpAndSettle();
  });
}
