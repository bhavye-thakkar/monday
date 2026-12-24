// Monday's notices while the app is closed (2026-12-22): Android's scheduler starts [checkNotices] about every 15 minutes, without a screen
// (Notes.kt Check). It sends the prompts that waited for the PC and rings for what the PC told meanwhile. With the app running, the same notices
// come over its live stream (session.dart NOTICE); one notice, seen twice, rings once.
import 'package:flutter/widgets.dart';

import 'api.dart';
import 'credentials.dart';
import 'device.dart';
import 'models.dart';

Future<void> ring(Map<String, dynamic> n) =>
    Device.notice('${n['key']}', '${n['title']}', '${n['text']}', page: n['kind'] == 'task' ? 'tasks' : 'chat');

/// main.dart noticesMain, Android's way in, runs this.
Future<void> checkNotices() async {
  WidgetsFlutterBinding.ensureInitialized();
  try {
    final store = CredentialStore();
    final c = await store.load();
    if (c != null) await checkPc(store, RemoteApi(c));
  } catch (_) {
    // (the PC away, or an answer not understood: the next check looks again)
  } finally {
    await Device.checked();
  }
}

Future<void> checkPc(CredentialStore store, RemoteApi api) async {
  try {
    if (!await api.pick()) return;
    for (final p in await store.waiting()) {
      String? no = p.stale ? kStaleWords : null;
      if (no == null) {
        try {
          await api.command(p.text, p.clientId, editOf: p.editOf);
        } on ApiException catch (e) {
          if (e.waits) return; // (gone again, or too busy: it stays for the next check)
          no = 'The PC refused it: ${e.reason}';
        }
      }
      // read again: the app may have written another one meanwhile
      await store.setWaiting((await store.waiting()).where((x) => x.clientId != p.clientId).toList());
      if (no != null) await Device.notice(p.clientId, p.text, no);
    }
    final got = await api.notices(since: await store.seen());
    for (final n in got.notices) {
      await ring(n);
    }
    await store.setSeen(got.latest);
  } finally {
    api.close();
  }
}
