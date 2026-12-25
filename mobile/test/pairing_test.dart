// The pairing order (docs/adr/0033), over real TLS on this machine: the phone learns which certificate answers and checks it against
// the code's last six digits BEFORE the secret goes out. A relay with another certificate never receives the secret, whatever it
// names, and a certificate swapped in between the check and the send is refused. Run: flutter test test/pairing_test.dart
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';

// Two throwaway self-signed certificates (made for this test only): Monday's on the PC, and someone in between.
const _pcCert = '''-----BEGIN CERTIFICATE-----
MIIBOTCB36ADAgECAhQIl9JUqLqxglvn3VMhP3HaIrJkWzAKBggqhkjOPQQDAjAR
MQ8wDQYDVQQDDAZNb25kYXkwIBcNMjYxMTExMTY0MjMxWhgPMjEyNjEwMTkxNjQy
MzFaMBExDzANBgNVBAMMBk1vbmRheTBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IA
BCUhIHBlIYMO7YXBe8LNlk1/OSRGpUij8SGj21AtY4ygj/VAAiT5DWL70rr8pfDL
Dj8cV01ybhursjIkTGIuOUGjEzARMA8GA1UdEQQIMAaHBH8AAAEwCgYIKoZIzj0E
AwIDSQAwRgIhAPKoPjQtUw1oJpD4Ba1vIHoZ+SKt5f5mY0u5MNaggKl5AiEA5N+r
MK6ZUPQbpEiIzAFizaT6HcWgU0WuGDf3WrkBqNs=
-----END CERTIFICATE-----''';
const _pcKey = '''-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgcNM47Yguf+TTFzen
uJw1xcJ6SsIZCfvg0yZMrffEgK+hRANCAAQlISBwZSGDDu2FwXvCzZZNfzkkRqVI
o/Eho9tQLWOMoI/1QAIk+Q1i+9K6/KXwyw4/HFdNcm4bq7IyJExiLjlB
-----END PRIVATE KEY-----''';
const _relayCert = '''-----BEGIN CERTIFICATE-----
MIIBNzCB36ADAgECAhQ4gCNVAG4vwXQguBn+n3HY5ne+vDAKBggqhkjOPQQDAjAR
MQ8wDQYDVQQDDAZNb25kYXkwIBcNMjYxMTExMTY0MjMxWhgPMjEyNjEwMTkxNjQy
MzFaMBExDzANBgNVBAMMBk1vbmRheTBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IA
BPtHWRaAKZ+SNGUb97FaIwyxupj+OsppfFt2yGNwUm2t0nVTLybBZKkXSvC/lo2y
3ANCRrpMwhtHipwt5xk/vvmjEzARMA8GA1UdEQQIMAaHBH8AAAEwCgYIKoZIzj0E
AwIDRwAwRAIgFFMAhz43uRg+bxhPQtjJT9w3JJngmKNquzKtCNDkHAICIDGc33Ql
/yUCGJjocJtWODCvL1jU6JXvGSu7k7ZN2znn
-----END CERTIFICATE-----''';
const _relayKey = '''-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgpyGc9N/nZz+gy9EM
CexglJOFf1J4GVvD1fj7yG/NDiuhRANCAAT7R1kWgCmfkjRlG/exWiMMsbqY/jrK
aXxbdshjcFJtrdJ1Uy8mwWSpF0rwv5aNstwDQka6TMIbR4qcLecZP775
-----END PRIVATE KEY-----''';

String _fp(String pem) =>
    sha256.convert(base64.decode(pem.split('\n').where((l) => !l.startsWith('-----')).join())).toString();

/// A stand-in listener with [cert]: /remote/identity names [names]; /remote/pair answers like the PC. Every request is recorded.
class _Listener {
  _Listener(this._server, this.names);
  final HttpServer _server;
  final String names;
  final seen = <String>[]; // "METHOD path body"
  int get port => _server.port;
  String get address => 'https://127.0.0.1:$port';
  bool get gotPair => seen.any((s) => s.startsWith('POST /remote/pair'));

  static Future<_Listener> start(String cert, String key, {required String names, bool old = false}) async {
    final ctx = SecurityContext()
      ..useCertificateChainBytes(utf8.encode(cert))
      ..usePrivateKeyBytes(utf8.encode(key));
    final l = _Listener(await HttpServer.bindSecure('127.0.0.1', 0, ctx), names);
    l._server.listen((req) async {
      final body = await utf8.decoder.bind(req).join();
      l.seen.add('${req.method} ${req.uri.path} $body');
      final res = req.response..headers.contentType = ContentType.json;
      if (req.uri.path == '/remote/identity' && !old) {
        res.write(jsonEncode({'fingerprint': l.names, 'pairing': 2}));
      } else if (req.uri.path == '/remote/pair' && req.method == 'POST') {
        res.write(jsonEncode({
          'device_id': '7',
          'secret': 'credential-from-the-pc',
          'pc': {'id': 'p1', 'name': 'MSI', 'version': 'test'},
          'fingerprint': l.names,
          'addresses': {'lan': null, 'lans': <String>[], 'public': null},
          'capabilities': {'approve': true, 'control': true},
        }));
      } else {
        res.statusCode = 404;
        res.write('{"detail": "Not Found"}');
      }
      await res.close();
    });
    return l;
  }

  Future<void> close() => _server.close(force: true);
}

/// A TCP relay that sends its first connection to [first] and every later one to [then]: a certificate swapped in after the check.
Future<ServerSocket> _switcher(int first, int then) async {
  final s = await ServerSocket.bind('127.0.0.1', 0);
  var n = 0;
  s.listen((c) async {
    final up = await Socket.connect('127.0.0.1', n++ == 0 ? first : then);
    c.listen(up.add, onDone: up.destroy, onError: (_) => up.destroy());
    up.listen(c.add, onDone: c.destroy, onError: (_) => c.destroy());
  });
  return s;
}

void main() {
  final pcFp = _fp(_pcCert), relayFp = _fp(_relayCert);
  const secret = '482109';
  final code = secret + pairCheck(secret, pcFp); // what Monday's window shows for this PC

  test('the check digits: the same vector as core/remote.py pair_check, case-blind; the test certificates as Python hashed them', () {
    expect(pairCheck('482109', 'ab' * 32), '144352');
    expect(pairCheck('482109', 'AB' * 32), '144352');
    expect(pcFp, 'e6f825ca51a1aaa6d1416a21a9975388fbcb229283ccc299740ef96fac457e65');
    expect(relayFp, '827ee56417b8b6c1cdf7fbd04063da0792a71118bb23d722b4ebedfa0b1845f4');
    expect(pairCheck(secret, relayFp), isNot(pairCheck(secret, pcFp)));
  });

  test('a code is 12 digits, the secret then the check; spaces and dashes are fine; anything else is no code', () {
    expect(splitPairingCode('4821 0914-4352'), (secret: '482109', check: '144352'));
    expect(splitPairingCode('48210937'), isNull, reason: 'an old 8-digit code');
    expect(splitPairingCode('4821091443521'), isNull);
    expect(splitPairingCode(''), isNull);
  });

  test('the PC itself: its certificate first with nothing secret, then the secret alone, and that certificate pinned', () async {
    final pc = await _Listener.start(_pcCert, _pcKey, names: pcFp);
    addTearDown(pc.close);
    final p = await PairingClient.pair(address: pc.address, code: code, deviceName: 'Test');
    expect(p.fingerprint, pcFp);
    expect(p.secret, 'credential-from-the-pc');
    expect(pc.seen.first, startsWith('GET /remote/identity'));
    final post = pc.seen.singleWhere((s) => s.startsWith('POST /remote/pair'));
    expect(jsonDecode(post.substring('POST /remote/pair '.length))['code'], secret, reason: 'the secret alone, never the check');
  });

  test('a relay with its own certificate that names the PC\'s: refused, and it never receives the secret', () async {
    final relay = await _Listener.start(_relayCert, _relayKey, names: pcFp);
    addTearDown(relay.close);
    await expectLater(PairingClient.pair(address: relay.address, code: code, deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', kNotThePc)));
    expect(relay.gotPair, isFalse);
    expect(relay.seen.join('\n'), isNot(contains(secret)));
  });

  test('a relay that names its own certificate honestly: the check digits fail, nothing is sent', () async {
    final relay = await _Listener.start(_relayCert, _relayKey, names: relayFp);
    addTearDown(relay.close);
    await expectLater(PairingClient.pair(address: relay.address, code: code, deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', kNotThePc)));
    expect(relay.gotPair, isFalse);
  });

  test('a certificate swapped in after the check: the send is refused at the handshake, the secret never leaves', () async {
    final pc = await _Listener.start(_pcCert, _pcKey, names: pcFp);
    final relay = await _Listener.start(_relayCert, _relayKey, names: pcFp);
    final sw = await _switcher(pc.port, relay.port);
    addTearDown(() async {
      await sw.close();
      await pc.close();
      await relay.close();
    });
    await expectLater(PairingClient.pair(address: 'https://127.0.0.1:${sw.port}', code: code, deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', startsWith('TLS failed'))));
    expect(pc.seen.single, startsWith('GET /remote/identity'));
    expect(relay.gotPair, isFalse);
    expect(relay.seen, isEmpty, reason: 'the handshake failed before any request');
  });

  test('scanned: someone in between whose six digits happen to fit is refused by the picture\'s half of the certificate', () async {
    final relay = await _Listener.start(_relayCert, _relayKey, names: relayFp);
    addTearDown(relay.close);
    final fits = secret + pairCheck(secret, relayFp);
    await expectLater(PairingClient.pair(address: relay.address, code: fits, half: pcFp.substring(0, 32), deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', kNotThePc)));
    expect(relay.gotPair, isFalse);
  });

  test('a mistyped check digit at the real PC: refused, nothing sent', () async {
    final pc = await _Listener.start(_pcCert, _pcKey, names: pcFp);
    addTearDown(pc.close);
    final wrong = code.substring(0, 11) + (code.endsWith('0') ? '1' : '0');
    await expectLater(PairingClient.pair(address: pc.address, code: wrong, deviceName: 'Test'), throwsA(isA<ApiException>()));
    expect(pc.gotPair, isFalse);
  });

  test('an older Monday on the PC (no /remote/identity): it says to update it, and nothing is sent', () async {
    final old = await _Listener.start(_pcCert, _pcKey, names: pcFp, old: true);
    addTearDown(old.close);
    await expectLater(PairingClient.pair(address: old.address, code: code, deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', contains('update Monday on the PC'))));
    expect(old.gotPair, isFalse);
  });

  // (2026-12-23) away from home with the laptop asleep, ngrok answers with a page of its own: that was "The PC refused it", and the message was gone
  test('an answer that is not the PC\'s own words is no answer: the message can wait', () async {
    final ctx = SecurityContext()
      ..useCertificateChainBytes(utf8.encode(_pcCert))
      ..usePrivateKeyBytes(utf8.encode(_pcKey));
    var status = 502, body = '<html>ERR_NGROK_8012</html>';
    final server = await HttpServer.bindSecure('127.0.0.1', 0, ctx);
    server.listen((req) async {
      await req.drain<void>();
      req.response.statusCode = status;
      req.response.write(body);
      await req.response.close();
    });
    addTearDown(() => server.close(force: true));
    final api = RemoteApi(Credentials(
        deviceId: '1',
        secret: 's',
        pc: const PcInfo(id: 'pc', name: 'Test PC', version: 't'),
        fingerprint: _fp(_pcCert),
        publicUrl: 'https://127.0.0.1:${server.port}'));
    addTearDown(api.close);
    Future<ApiException> asked() async {
      try {
        await api.command('hello', 'c1');
      } on ApiException catch (e) {
        return e;
      }
      throw 'it was taken';
    }

    expect((await asked()).unreachable, isTrue);
    status = 404;
    expect((await asked()).unreachable, isTrue, reason: 'ngrok: the tunnel is offline');
    (status, body) = (403, '{"detail": "this phone may not send commands"}');
    final no = await asked();
    expect((no.status, no.reason, no.waits), (403, 'this phone may not send commands', false));
    (status, body) = (429, '{"detail": "Too many requests"}');
    expect((await asked()).waits, isTrue);
  });

  // 2026-12-24: the update page went on saying "Downloading", and Files showed "ClientException" with the PC's address
  test('a download whose connection is lost, or goes quiet, says so in words without the address', () async {
    final ctx = SecurityContext()
      ..useCertificateChainBytes(utf8.encode(_pcCert))
      ..usePrivateKeyBytes(utf8.encode(_pcKey));
    var quiet = false;
    final open = <Socket>[];
    final server = await HttpServer.bindSecure('127.0.0.1', 0, ctx);
    server.listen((req) async {
      req.response.contentLength = 100;
      final s = await req.response.detachSocket();
      s.add(List.filled(10, 1)); // 10 of the 100 it promised
      await s.flush();
      quiet ? open.add(s) : s.destroy();
    });
    final dir = Directory.systemTemp.createTempSync('monday-lost-test');
    addTearDown(() async {
      for (final s in open) {
        s.destroy();
      }
      await server.close(force: true);
      dir.deleteSync(recursive: true);
    });
    final api = RemoteApi(Credentials(
        deviceId: '1',
        secret: 's',
        pc: const PcInfo(id: 'pc', name: 'Test PC', version: 't'),
        fingerprint: _fp(_pcCert),
        lanUrl: 'https://127.0.0.1:${server.port}'))
      ..stall = const Duration(milliseconds: 300);
    addTearDown(api.close);
    final told = throwsA(isA<ApiException>().having((e) => e.reason, 'reason', allOf(contains('connection to the PC was lost'), isNot(contains('127.0.0.1')))));
    await expectLater(api.downloadApp(File('${dir.path}/app.apk')).timeout(const Duration(seconds: 5)), told);
    quiet = true;
    await expectLater(api.download('a.txt', File('${dir.path}/a.txt')).timeout(const Duration(seconds: 5)), told, reason: 'no byte and no error: it ends by itself');
  });

  test('11 digits: refused before any connection', () async {
    await expectLater(PairingClient.pair(address: 'https://127.0.0.1:9', code: code.substring(1), deviceName: 'Test'),
        throwsA(isA<ApiException>().having((e) => e.reason, 'reason', contains('12 digits'))));
  });
}
