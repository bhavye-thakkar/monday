// Pairing against a real Monday Core (docs/adr/0033), only when asked; skipped otherwise.
//   MONDAY_LIVE_ADDRESS  the listener, e.g. https://127.0.0.1:8791 (a test Core's MONDAY_REMOTE_PORT)
//   MONDAY_LIVE_CODE     a fresh 12-digit code (the window's Show a pairing code, or POST /api/remote/pairing on a test Core)
//   MONDAY_LIVE_RELAY    optional: an address in between with another certificate; it must be refused before the code goes out
// flutter test test/live_pairing_test.dart   (the relay check runs first, while the code is still unused)
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';

void main() {
  final env = Platform.environment;
  final address = env['MONDAY_LIVE_ADDRESS'], code = env['MONDAY_LIVE_CODE'], relay = env['MONDAY_LIVE_RELAY'];

  test('through a relay with another certificate: refused before the code goes out', () async {
    await expectLater(PairingClient.pair(address: relay!, code: code!, deviceName: 'Live check (relay)'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', kNotThePc)));
  }, skip: relay == null || code == null ? 'set MONDAY_LIVE_RELAY and MONDAY_LIVE_CODE' : false);

  test('the real listener: the check matches its certificate, it pairs, and the code works once', () async {
    final p = await PairingClient.pair(address: address!, code: code!, deviceName: 'Live check');
    expect(p.fingerprint, hasLength(64));
    expect(p.secret, isNotEmpty);
    await expectLater(PairingClient.pair(address: address, code: code, deviceName: 'Live check again'),
        throwsA(isA<ApiException>().having((e) => e.status, 'status', 401)));
    // ignore: avoid_print
    print('paired as device ${p.deviceId}; certificate ${p.fingerprint.substring(0, 16)}…');
  }, skip: address == null || code == null ? 'set MONDAY_LIVE_ADDRESS and MONDAY_LIVE_CODE' : false);
}
