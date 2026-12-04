// The owner's own choices on this phone (2026-12-02), in the secure storage the pairing uses (no package more). Each key starts with "pref_":
// Forget this PC clears the rest and leaves these (credentials.dart). Whatever can't be read is its default.
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'credentials.dart';

/// Short prompts over the message box. Not "Continue" (Monday takes it as play), not "Commit" (that is asked for in words).
const kQuickReplies = ['What are you doing now?', 'Explain what you changed', 'Run the tests', 'Fix the errors'];
const kQuickMost = 12, kQuickLength = 200;

class Prefs extends ChangeNotifier {
  Prefs([this._s = kStorage]);
  final FlutterSecureStorage _s;

  List<String> quickReplies = kQuickReplies;
  bool lockAllow = false; // the phone's own screen lock before an Allow
  String look = 'dark'; // dark | light | phone (as the phone)

  /// A slow keystore holds the app's start 3 s at most; what it says after that still counts (the lock before Allow is in there).
  Future<void> load() => _read().timeout(const Duration(seconds: 3), onTimeout: () {});

  Future<void> _read() async {
    try {
      final all = await _s.readAll();
      lockAllow = all['pref_lock_allow'] == '1';
      look = all['pref_look'] ?? 'dark';
      final quick = jsonDecode(all['pref_quick_replies'] ?? 'null');
      if (quick is List) quickReplies = quick.whereType<String>().take(kQuickMost).toList(); // (an empty list is the owner's own, too)
    } catch (_) {}
    notifyListeners();
  }

  Future<void> setQuickReplies(List<String> v) => _keep(() => quickReplies = v, 'pref_quick_replies', jsonEncode(v));
  Future<void> setLockAllow(bool v) => _keep(() => lockAllow = v, 'pref_lock_allow', v ? '1' : '0');
  Future<void> setLook(String v) => _keep(() => look = v, 'pref_look', v);

  Future<void> _keep(VoidCallback set, String key, String value) async {
    set();
    notifyListeners();
    try {
      await _s.write(key: key, value: value);
    } catch (_) {} // (it holds until the app closes)
  }
}

final prefs = Prefs();
