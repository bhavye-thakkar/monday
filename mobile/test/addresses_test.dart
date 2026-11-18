// Where the phone looks for its PC (docs/adr/0031): the address that paired first, then the PC's own as hello named them (a VPN's
// among them), then the tunnel's; each once, never more than kAddressesMax.
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';

void main() {
  const pc = PcInfo(id: 'p', name: 'MSI', version: '0.3');

  test('the order: typed, the PC\'s own, the tunnel; each once', () {
    const c = Credentials(
        deviceId: '2',
        secret: 's',
        pc: pc,
        fingerprint: 'ab',
        lanUrl: 'https://192.168.29.172:8790',
        lanUrls: ['https://192.168.29.172:8790', 'https://100.101.102.103:8790'],
        publicUrl: 'https://x.ngrok-free.dev');
    expect(c.addresses, ['https://192.168.29.172:8790', 'https://100.101.102.103:8790', 'https://x.ngrok-free.dev']);
    expect(c.withAddresses(lans: const []).addresses, ['https://192.168.29.172:8790', 'https://x.ngrok-free.dev']);
    expect(c.withAddresses(lans: List.generate(9, (i) => 'https://10.0.0.$i:8790')).addresses.length, kAddressesMax);
    expect(c.withSecret('t').addresses, c.addresses);
  });

  test('hello names the PC\'s addresses; an older PC names none', () {
    final h = Hello.fromJson({
      'pc': {'id': 'p', 'name': 'MSI'},
      'state': 'IDLE',
      'tasks_running': 0,
      'capabilities': {'approve': true, 'control': true},
      'time': 1.0,
      'addresses': {'lan': ['https://192.168.29.172:8790', 'https://100.64.0.9:8790'], 'public': null},
    });
    expect(h.lanUrls, ['https://192.168.29.172:8790', 'https://100.64.0.9:8790']);
    expect(h.publicUrl, isNull);
    final old = Hello.fromJson({'pc': {}, 'state': 'IDLE', 'capabilities': {}});
    expect(old.lanUrls, isEmpty);
  });

  test('pairing lists them too, beside the one address older PCs name', () {
    final p = Pairing.fromJson({
      'device_id': '2',
      'secret': 's',
      'pc': {'id': 'p', 'name': 'MSI'},
      'fingerprint': 'AB:CD',
      'addresses': {'lan': 'https://192.168.29.172:8790', 'lans': ['https://192.168.29.172:8790', 'https://10.75.72.43:8790'], 'public': 'https://x.ngrok-free.dev'},
    });
    expect(p.lanUrl, 'https://192.168.29.172:8790');
    expect(p.lanUrls, ['https://192.168.29.172:8790', 'https://10.75.72.43:8790']);
    expect(p.fingerprint, 'abcd');
    expect(Credentials.fromPairing(p).addresses, ['https://192.168.29.172:8790', 'https://10.75.72.43:8790', 'https://x.ngrok-free.dev']);
  });
}
