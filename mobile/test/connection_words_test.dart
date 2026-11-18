// What the owner reads when the phone can't reach the PC (2026-10-31: on a real phone the raw socket text never named the two things
// that kept it out, Monday's Phone switch and Windows Firewall).
import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';

void main() {
  const base = 'https://192.168.29.172:8790';

  test('a refused connection names the switch on the PC', () {
    final w = offlineWords(base, const SocketException('', osError: OSError('Connection refused', 111)));
    expect(w, contains('Settings → Phone → Phone access must be on'));
  });

  test('a network the phone forbids says so (2026-10-31: the release build had no INTERNET permission)', () {
    final w = offlineWords(base, const SocketException('Connection failed', osError: OSError('Operation not permitted', 1)));
    expect(w, contains('won\'t let Monday use the network'));
  });

  test('no route names the Wi-Fi', () {
    expect(offlineWords(base, const SocketException('', osError: OSError('No route to host', 113))), contains('same Wi-Fi'));
  });

  test('silence names the Wi-Fi and Windows Firewall', () {
    final w = offlineWords(base, TimeoutException('no answer'));
    expect(w, allOf(contains('No answer from $base'), contains('Windows Firewall')));
  });

  test('an empty address is refused in words before any connection (2026-10-31: Enter in the code field spun forever)', () async {
    await expectLater(PairingClient.pair(address: '  ', code: '12345678', deviceName: 'x'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', contains('isn\'t an address'))));
  });

  test('no address answers: says what to do when the phone has no way across networks, and doesn\'t when it has one', () {
    expect(unreachableWords('MSI', hasPublic: false), allOf(contains('MSI isn\'t answering here'), contains('Settings → Across networks'), contains('Wi-Fi once')));
    final w = unreachableWords('MSI', hasPublic: true);
    expect(w, allOf(contains('off, asleep or offline'), isNot(contains('Settings'))));
  });

  test('a typed address: https:// added, the end slash dropped, nonsense refused', () {
    expect(cleanAddress(' viewpoint-quote-bucket.ngrok-free.dev/ '), 'https://viewpoint-quote-bucket.ngrok-free.dev');
    expect(cleanAddress('https://100.101.102.103:8790'), 'https://100.101.102.103:8790');
    expect(cleanAddress('http://plain.example'), isNull, reason: 'the credential never goes over plain HTTP');
    expect(cleanAddress('   '), isNull);
  });

  test('anything else keeps its own words', () {
    expect(offlineWords(base, const SocketException('Weird failure')), 'Unreachable at $base (Weird failure)');
  });
}
