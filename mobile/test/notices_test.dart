// What the PC tells rings the phone (2026-12-22, core/notices.py): over the live stream only while Monday is out of sight, and by Android's check
// (Notes.kt) with the app closed. A prompt written while the PC is away is kept on the phone and sent when it is back.
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/notices.dart';
import 'package:monday_companion/core/session.dart';

const _creds = Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'p', name: 'PC', version: '1'), fingerprint: 'f', lanUrl: 'https://10.0.0.1:8790');

class _Pc extends RemoteApi {
  _Pc({this.there = true, this.refuse = false}) : super(_creds);
  final bool there, refuse;
  final sent = <String>[];
  int? asked;

  @override
  Future<bool> pick() async => there;
  @override
  Future<({int messageId, String? taskId, bool duplicate})> command(String text, String clientId, {int? editOf}) async {
    if (refuse) throw const ApiException(403, 'not allowed');
    if (!there) throw const ApiException(0, 'unreachable');
    sent.add(text);
    return (messageId: 5, taskId: null, duplicate: false);
  }

  @override
  Future<({int latest, List<Map<String, dynamic>> notices})> notices({int? since}) async {
    asked = since;
    return (latest: 42, notices: [if (since != null) {'key': 'online', 'kind': 'online', 'title': 'Your laptop is online', 'text': 'Monday is ready.', 'id': 42}]);
  }
}

void main() {
  final rung = <Map>[];
  setUp(() {
    rung.clear();
    FlutterSecureStorage.setMockInitialValues({});
    TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('monday/files'), (call) async {
      if (call.method == 'notice') rung.add(call.arguments as Map);
      return null;
    });
  });

  testWidgets('a notice on the stream rings out of sight only, and counts as seen either way', (tester) async {
    final s = Session();
    addTearDown(s.dispose);
    RemoteEvent ev(int id, String key) => RemoteEvent.fromJson({
          'type': 'NOTICE', 'id': id, 'data': {'key': key, 'kind': 'task', 'title': 'Done: $key', 'text': 'Saved.'}});

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    s.apply(ev(7, 'T-1'));
    await tester.pump();
    expect(rung, isEmpty, reason: 'in sight, the page says it');
    expect(await CredentialStore().seen(), 7);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    s.apply(ev(8, 'T-2'));
    await tester.pump();
    expect(rung.map((r) => (r['key'], r['title'], r['text'], r['page'])), [('T-2', 'Done: T-2', 'Saved.', 'tasks')]);
    expect(await CredentialStore().seen(), 8);
    s.apply(ev(8, 'T-2'));  // (2026-12-25: rung by the 15-minute check already, brought again by the stream)
    s.apply(ev(5, 'T-0'));
    await tester.pump();
    expect((rung.length, await CredentialStore().seen()), (1, 8));
  });

  test('the check: the first one only learns where the list stands, the next rings for what came after', () async {
    final store = CredentialStore();
    await checkPc(store, _Pc());
    expect(rung, isEmpty);
    expect(await store.seen(), 42);
    final pc = _Pc();
    await checkPc(store, pc);
    expect((pc.asked, rung.single['title'], rung.single['page']), (42, 'Your laptop is online', 'chat'));
  });

  test('a prompt that waited is sent once by the check; refused or too old, it is told and not sent', () async {
    final store = CredentialStore();
    final now = DateTime.now().millisecondsSinceEpoch / 1000;
    await store.setWaiting([PendingSend('a', 'make the report', -1), PendingSend('b', 'shut it down', -2, at: now - 13 * 3600)]);
    await checkPc(store, _Pc(there: false));
    expect((await store.waiting()).length, 2, reason: 'the PC is away: both stay');
    final pc = _Pc();
    await checkPc(store, pc);
    expect(pc.sent, ['make the report']);
    expect(await store.waiting(), isEmpty);
    expect(rung.map((r) => (r['title'], r['text'])), [('shut it down', kStaleWords)]);
    await store.setWaiting([PendingSend('c', 'hello', -3)]);
    await checkPc(store, _Pc(refuse: true));
    expect(await store.waiting(), isEmpty, reason: 'a refusal is final');
    expect(rung.map((r) => r['key']), contains('c'));
  });

  test('a prompt sent while the PC is away is on the phone, not only in the app', () async {
    final s = Session()..api = _Pc(there: false);
    await s.send('open my notes');
    final kept = await CredentialStore().waiting();
    expect((kept.single.text, kept.single.clientId), ('open my notes', s.pending.single.clientId));
    expect(jsonEncode(kept.single.toJson()), contains('open my notes'));
    s.api = _Pc();
    s.dispose();
  });
}
