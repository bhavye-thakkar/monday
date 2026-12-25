// The one client of the PC's remote API (core/remote.py): HTTPS pinned to the certificate learned at pairing on the LAN, ngrok's
// own certificate on the public address, the device credential on every call, the LAN address tried before the public one.
// Every failure is typed so the UI can say what happened in words: unreachable, refused, revoked, rate-limited, a PC error.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';

import 'credentials.dart';
import 'mjpeg.dart';
import 'models.dart';

const kRequestTimeout = Duration(seconds: 12);
// this app's version and build number: the PC offers a newer build to install (2026-11-30). The same as pubspec.yaml's, or
// test/version_test.dart fails (2026-12-23: given by build flags until then, and 0.3.12, built without them, called itself 0.3.6)
const kAppVersion = '0.4.1';
const kAppBuild = 6031;
const kNearWait = Duration(
    milliseconds:
        2500); // the PC's own addresses, tried together, get this long before ngrok

class ApiException implements Exception {
  final int status; // 0 = no connection
  final String reason; // a short word or sentence from the PC, or ours
  const ApiException(this.status, this.reason);
  bool get unreachable => status == 0;
  bool get unauthorized => status == 401;
  /// Not a refusal: a message that met this can go again later (no connection, too many at once, the PC stumbled over it).
  bool get waits => status == 0 || status == 429 || status >= 500;
  @override
  String toString() => status == 0 ? reason : '$status: $reason';
}

const kPairSecretDigits = 6, kPairCheckDigits = 6; // the code the PC shows: the secret, then the check (docs/adr/0033)

/// The code's check digits for [secret] and a certificate's hex SHA-256: HMAC-SHA256(secret, "monday-pair-v2|" + fingerprint), its
/// first 6 bytes mod 10^6. The PC made the ones it shows from its own certificate (core/remote.py pair_check); a relay's certificate
/// gives other digits, and without the secret no one can make them.
String pairCheck(String secret, String fingerprint) {
  final mac = Hmac(sha256, utf8.encode(secret))
      .convert(utf8.encode('monday-pair-v2|${fingerprint.toLowerCase()}'))
      .bytes;
  var n = 0;
  for (final b in mac.take(6)) {
    n = n * 256 + b; // 48 bits: an exact int on every platform
  }
  return (n % 1000000).toString().padLeft(kPairCheckDigits, '0');
}

/// The 12 digits typed (spaces and dashes allowed): the secret and the check, or null.
({String secret, String check})? splitPairingCode(String typed) {
  final d = typed.replaceAll(RegExp(r'\D'), '');
  if (d.length != kPairSecretDigits + kPairCheckDigits) return null;
  return (
    secret: d.substring(0, kPairSecretDigits),
    check: d.substring(kPairSecretDigits)
  );
}

/// What the PC's pairing picture says (2026-12-23, docs/adr/0058; core/remote.py start_pairing's `link`): the twelve digits, the first half of the
/// certificate's SHA-256, and where the PC answers.
typedef PairLink = ({String code, String half, List<String> addresses});

/// monday://pair?c=<12 digits>&f=<32 hex>&a=<host:port>&a=…, or null for any other code.
PairLink? parsePairLink(String text) {
  final u = Uri.tryParse(text.trim());
  if (u == null || u.scheme != 'monday' || u.host != 'pair') return null;
  final Map<String, List<String>> q;
  try {
    q = u.queryParametersAll;
  } catch (_) {
    return null; // (a % that means nothing)
  }
  String one(String k) => q[k]?.length == 1 ? q[k]!.single : '';
  final code = one('c'), half = one('f'), at = q['a'] ?? const <String>[];
  if (!RegExp(r'^\d{12}$').hasMatch(code) || !RegExp(r'^[0-9a-f]{32}$').hasMatch(half) || at.isEmpty || at.length > 4) return null;
  // a host and a port and nothing else: no path, no user, no other scheme
  if (!at.every((a) => RegExp(r'^[A-Za-z0-9.-]+(:\d{1,5})?$').hasMatch(a))) return null;
  return (code: code, half: half, addresses: [for (final a in at) 'https://$a']);
}

const kNotThePc =
    'This code doesn\'t match the PC that answered at that address, so nothing was sent. Check the code you typed; if it is right, '
    'something on this network is between the phone and the PC. Show a new code on the PC and try again on a network you trust.';

/// A client without a pairing yet: only pairing itself (docs/adr/0033). First it learns which certificate answers, with no secret
/// sent: the one on the wire, and the one the PC names at /remote/identity (through ngrok the wire shows ngrok's). The code's check
/// digits must match that certificate; only then does the secret go out, over a connection that accepts that certificate alone.
class PairingClient {
  static Future<Pairing> pair(
      {required String address,
      required String code,
      required String deviceName,
      String? half}) async {
    final base = _clean(address);
    final uri = Uri.tryParse('$base/remote/pair');
    if (uri == null || uri.host.isEmpty) {
      // (2026-10-31: an empty address raised an error nothing caught: the spinner never ended)
      throw const ApiException(0,
          'That isn\'t an address: type the one Monday shows on the PC in Settings → Phone, like https://192.168.1.20:8790.');
    }
    final parts = splitPairingCode(code);
    if (parts == null) {
      throw const ApiException(0,
          'The code is 12 digits: type all of what Monday shows on the PC.');
    }
    try {
      final fingerprint = await _identity(base);
      if (pairCheck(parts.secret, fingerprint) != parts.check ||
          (half != null && !fingerprint.startsWith(half))) {
        // (half: 128 bits of the certificate, from the scanned picture: a stronger proof than the typed code's six digits)
        throw const ApiException(0, kNotThePc);
      }
      return await _send(uri, fingerprint, parts.secret, deviceName);
    } on SocketException catch (e) {
      throw ApiException(0, offlineWords(address.trim(), e));
    } on TimeoutException catch (e) {
      throw ApiException(0, offlineWords(address.trim(), e));
    } on HandshakeException catch (e) {
      throw ApiException(0, 'TLS failed: ${e.message}');
    } on http.ClientException catch (e) {
      throw ApiException(0, offlineWords(address.trim(), e));
    }
  }

  /// Which of the scanned addresses to pair at: all asked together who they are (nothing secret is sent), the first in the picture's order that
  /// answers with its certificate, so the PC's own Wi-Fi goes before ngrok. null: none does.
  static Future<String?> nearest(PairLink link) async {
    final names = await Future.wait(link.addresses.map((a) =>
        _identity(a).timeout(const Duration(seconds: 4)).then<String?>((fp) => fp, onError: (_) => null)));
    final i = names.indexWhere((fp) => fp?.startsWith(link.half) ?? false);
    return i < 0 ? null : link.addresses[i];
  }

  /// The certificate that answers at [base]: seen on the wire (Monday's own, self-signed) and named by the PC, which must agree;
  /// through a CA-valid certificate (ngrok's) the name alone, which the check digits then prove. Nothing secret is sent.
  static Future<String> _identity(String base) async {
    String? seen;
    final io = HttpClient()
      ..connectionTimeout = kRequestTimeout
      ..badCertificateCallback = (cert, host, port) {
        seen = _fingerprint(cert);
        return true; // (only for this GET: no code, no credential)
      };
    final client = IOClient(io);
    try {
      final r = await client
          .get(Uri.parse('$base/remote/identity'), headers: RemoteApi._ngrokHeader)
          .timeout(kRequestTimeout);
      if (r.statusCode == 404) {
        throw const ApiException(404,
            'Monday on the PC is older than this app and can\'t prove who it is: update Monday on the PC, then pair.');
      }
      final named =
          (_decode(r)['fingerprint'] ?? '').toString().toLowerCase().replaceAll(':', '');
      if (seen != null && named != seen) {
        throw const ApiException(0, kNotThePc);
      }
      final fp = seen ?? named;
      if (!RegExp(r'^[0-9a-f]{64}$').hasMatch(fp)) {
        throw const ApiException(0, 'The PC named no certificate. Nothing was sent.');
      }
      return fp;
    } finally {
      client.close();
    }
  }

  /// The secret, once, to a connection that accepts only [fingerprint] (or a CA-valid certificate: ngrok's address).
  static Future<Pairing> _send(
      Uri uri, String fingerprint, String secret, String deviceName) async {
    final io = HttpClient()
      ..connectionTimeout = kRequestTimeout
      ..badCertificateCallback =
          (cert, host, port) => _fingerprint(cert) == fingerprint;
    final client = IOClient(io);
    try {
      final r = await client
          .post(uri,
              headers: {'content-type': 'application/json', ...RemoteApi._ngrokHeader},
              body: jsonEncode({
                'code': secret,
                'name': deviceName,
                'platform': Platform.operatingSystem,
                'app_version': kAppVersion,
              }))
          .timeout(kRequestTimeout);
      final p = Pairing.fromJson(_decode(r));
      if (p.fingerprint.isNotEmpty && p.fingerprint != fingerprint) {
        throw const ApiException(0,
            'The PC named another certificate in its answer than the one checked. Not paired.');
      }
      return p.pinned(fingerprint);
    } finally {
      client.close();
    }
  }
}

class RemoteApi {
  RemoteApi(this.creds) {
    final io = HttpClient()
      ..connectionTimeout = kRequestTimeout
      // below the PC listener's 5 s keep-alive (uvicorn's): a connection idle longer was reused after the PC had closed it, and the
      // first call after a pause failed with "Connection closed before full header was received" (2026-11-01, the MCP page)
      ..idleTimeout = const Duration(seconds: 4)
      ..badCertificateCallback =
          (cert, host, port) => _fingerprint(cert) == creds.fingerprint;
    _client = IOClient(io);
  }

  Credentials creds;
  late final IOClient _client;
  String? _good; // the address that answered last
  Duration stall = const Duration(seconds: 30); // no byte of a download for this long: its connection is gone (a test waits less)

  void close() => _client.close();

  Map<String, String> get _headers => {
        'authorization': 'Bearer ${creds.bearer}',
        'content-type': 'application/json',
        'x-monday-app': '$kAppVersion+$kAppBuild', // what Settings → Phone on the PC shows, after an update too
        ..._ngrokHeader
      };
  static const _ngrokHeader = {
    'ngrok-skip-browser-warning': '1'
  }; // (its free plan's warning page is for browsers; said anyway)

  /// Reached over the public address now: ngrok's metered path (docs/adr/0031).
  bool get viaPublic => _good != null && _good == creds.publicUrl;

  /// Where to talk to the PC now, at every (re)connect: the first of its own addresses that answers within [kNearWait], all tried together, else
  /// the public one. -> false when none answers. Back on the PC's Wi-Fi the phone leaves ngrok's metered path; away from it, no 12 s per dead address.
  Future<bool> pick() async {
    final public = creds.publicUrl;
    final hasPublic = public != null && public.isNotEmpty;
    final near = creds.addresses.where((a) => a != public).toList();
    final hits = await Future.wait(
        near.map((a) => _answers(a, hasPublic ? kNearWait : kRequestTimeout)));
    final i = hits.indexOf(true);
    if (i >= 0) {
      _good = near[i];
      return true;
    }
    if (hasPublic && await _answers(public, kRequestTimeout)) {
      _good = public;
      return true;
    }
    return false;
  }

  Future<bool> _answers(String base, Duration wait) async {
    try {
      final r = await _client
          .get(Uri.parse('${_clean(base)}/remote/ping'), headers: _ngrokHeader)
          .timeout(wait);
      return r.statusCode ==
          204; // (the PC's own answer: ngrok's error pages when its agent is down are 4xx, 5xx)
    } catch (_) {
      return false;
    }
  }

  /// Try the LAN address, then the public one. Only connection failures move on to the next address; an answer, any status,
  /// is the PC's and is returned as it is.
  Future<Map<String, dynamic>> _call(String method, String path,
      {Object? body, List<int>? sound, Duration wait = kRequestTimeout}) async {
    final order = [
      if (_good != null) _good!,
      ...creds.addresses.where((a) => a != _good)
    ];
    if (order.isEmpty) {
      throw const ApiException(0, 'No address for this PC. Pair again.');
    }
    ApiException? last;
    for (final base in order) {
      try {
        final uri = Uri.parse('${_clean(base)}$path');
        final req = http.Request(method, uri)..headers.addAll(_headers);
        if (body != null) req.body = jsonEncode(body);
        if (sound != null) {
          req
            ..headers['content-type'] = 'audio/mp4'
            ..bodyBytes = sound;
        }
        final r = await http.Response.fromStream(
            await _client.send(req).timeout(wait));
        final j = _decode(r);
        _good = base;
        return j;
      } on SocketException catch (e) {
        last = ApiException(0, offlineWords(base, e));
      } on TimeoutException catch (e) {
        last = ApiException(0, offlineWords(base, e));
        if (method != 'GET') break; // the PC may have done it already: a POST is never sent twice (review 2026-11-30: typed twice)
      } on HandshakeException catch (e) {
        last = ApiException(0, _changedCert(base, e));
      } on http.ClientException catch (e) {
        last = ApiException(0, offlineWords(base, e));
      }
    }
    throw last ?? const ApiException(0, 'Unreachable');
  }

  Future<Hello> hello() async =>
      Hello.fromJson(await _call('GET', '/remote/hello'));

  /// Monday Core's current model options and its actual first candidate (including offline fallback).
  Future<ModelRegistry> models() async =>
      ModelRegistry.fromJson(await _call('GET', '/remote/models'));

  /// Change only the chat-model preference. Core validates the id and checks this phone's control capability.
  Future<String> selectModel(String id) async {
    final j = await _call('POST', '/remote/models/select', body: {'id': id});
    return j['text']?.toString() ?? 'The model was selected.';
  }

  /// A prompt for the PC. `clientId` makes a retried send idempotent: the PC answers the same message id, `duplicate: true`.
  Future<({int messageId, String? taskId, bool duplicate})> command(
      String text, String clientId, {int? editOf}) async {
    final j = await _call('POST', '/remote/command',
        body: {'text': text, 'client_id': clientId, if (editOf != null) 'edit_of': editOf});
    return (
      messageId: (j['message_id'] as num?)?.toInt() ?? 0,
      taskId: j['task_id'] as String?,
      duplicate: j['duplicate'] == true
    );
  }

  /// What the PC told since the notice `since`, oldest first; without it, only where its list stands.
  Future<({int latest, List<Map<String, dynamic>> notices})> notices({int? since}) async {
    final j = await _call('GET', '/remote/notices${since == null ? '' : '?since=$since'}');
    return (latest: (j['latest'] as num?)?.toInt() ?? 0, notices: [for (final n in j['notices'] as List? ?? const []) Map<String, dynamic>.from(n as Map)]);
  }

  /// The thread: the newest page, or the page after `after`, or the page before `before` (older history).
  Future<List<Message>> messages(
      {int? after, int? before, int limit = 50}) async {
    final q = [
      'limit=$limit',
      if (after != null) 'after=$after',
      if (before != null) 'before=$before',
    ].join('&');
    final j = await _call('GET', '/remote/messages?$q');
    return (j['messages'] as List? ?? const [])
        .map((m) => Message.fromJson(Map<String, dynamic>.from(m)))
        .toList();
  }

  Future<List<Task>> tasks({int limit = 30}) async {
    final j = await _call('GET', '/remote/tasks?limit=$limit');
    return (j['tasks'] as List? ?? const [])
        .map((t) => Task.fromJson(Map<String, dynamic>.from(t)))
        .toList();
  }

  Future<Task> task(String id) async =>
      Task.fromJson(await _call('GET', '/remote/tasks/$id'));

  Future<void> stop(String id) => _call('POST', '/remote/tasks/$id/stop');

  /// The owner's 👍 / 👎 on a finished task (2026-12-01): evidence for Monday's learning; a 👎's words reach that project's agents.
  Future<void> verdict(String id, bool good, {String note = ''}) => _call('POST', '/remote/tasks/$id/verdict',
      body: {'verdict': good ? 'good' : 'bad', if (note.isNotEmpty) 'note': note});

  /// One prompt's work stopped by its message id (2026-11-30): the answer being written for it and the tasks it started (Monday.stop_request).
  Future<void> stopPrompt(int id) => _call('POST', '/remote/messages/$id/stop');

  /// A reaction on a message, on or off again (2026-12-18): its reactions as the PC keeps them.
  Future<List<String>> react(int id, String emoji) async {
    final j = await _call('POST', '/remote/messages/$id/react', body: {'emoji': emoji});
    return [for (final e in ((j['message'] as Map?)?['reactions'] as List? ?? const [])) e.toString()];
  }

  Future<List<Approval>> approvals() async {
    final j = await _call('GET', '/remote/approvals');
    return (j['pending'] as List? ?? const [])
        .map((a) => Approval.fromJson(Map<String, dynamic>.from(a)))
        .toList();
  }

  Future<void> decide(String approvalId, bool allow) => _call(
      'POST', '/remote/approvals/$approvalId/${allow ? 'allow' : 'deny'}');

  /// What the owner's own agents ask now (docs/adr/0055); a PC not updated yet has none.
  Future<List<Approval>> asks() async {
    try {
      final j = await _call('GET', '/remote/asks');
      return (j['pending'] as List? ?? const []).map((a) => Approval.fromAsk(Map<String, dynamic>.from(a))).toList();
    } on ApiException catch (e) {
      if (e.status == 404) return const [];
      rethrow;
    }
  }

  /// Why the note couldn't go along, or null (it went, or there was none).
  Future<String?> answerAsk(String id, bool allow, {Map<String, String>? answers, String note = ''}) async {
    final j = await _call('POST', '/remote/asks/${Uri.encodeComponent(id)}',
        body: {'decision': allow ? 'allow' : 'deny', if (answers != null) 'answers': answers, 'note': note});
    final n = j['note'];
    return n is Map && n['queued'] != true ? '${n['why'] ?? 'the session took no note'}' : null;
  }

  // Home, History and Services (2026-12-02). A PC not updated yet answers 404 (ApiException.status): that part is left out.
  Future<HomeInfo> home() async => HomeInfo.fromJson(await _call('GET', '/remote/home'));

  Future<List<Decision>> decisions({String? before}) async {
    final j = await _call('GET', '/remote/decisions?limit=50${before == null ? '' : '&before=$before'}');
    return (j['decisions'] as List? ?? const []).map((d) => Decision.fromJson(Map<String, dynamic>.from(d))).toList();
  }

  Future<List<String>> projects() async => ((await _call('GET', '/remote/projects'))['projects'] as List? ?? const []).map((p) => '$p').toList();

  Future<({List<Message> messages, List<Task> tasks})> search(String words) async {
    final j = await _call('GET', '/remote/search?q=${Uri.encodeQueryComponent(words)}');
    return (
      messages: (j['messages'] as List? ?? const []).map((m) => Message.fromJson(Map<String, dynamic>.from(m))).toList(),
      tasks: (j['tasks'] as List? ?? const []).map((t) => Task.fromJson(Map<String, dynamic>.from(t))).toList(),
    );
  }

  Future<List<ChangedFile>> changes(String taskId) async => ((await _call('GET', '/remote/tasks/$taskId/changes'))['files'] as List? ?? const [])
      .map((f) => ChangedFile.fromJson(Map<String, dynamic>.from(f)))
      .toList();

  /// The window's "New chat": a line in the thread from which the chat starts afresh; nothing is deleted.
  Future<void> newChat() => _call('POST', '/remote/chats/new');

  /// The PC's MCP servers (docs/adr/0016): states and counts, never a command, address or secret.
  Future<({McpSummary summary, List<McpServer> servers})> mcp() async {
    final j = await _call('GET', '/remote/mcp');
    return (
      summary: McpSummary.fromJson(
          Map<String, dynamic>.from(j['summary'] as Map? ?? const {})),
      servers: (j['servers'] as List? ?? const [])
          .map((x) => McpServer.fromJson(Map<String, dynamic>.from(x)))
          .toList()
    );
  }

  Future<McpServerDetail> mcpServer(String id) async =>
      McpServerDetail.fromJson(
          await _call('GET', '/remote/mcp/${Uri.encodeComponent(id)}'));

  /// Needs this phone's control (the PC refuses otherwise).
  Future<void> setMcpEnabled(String id, bool on) =>
      _call('POST', '/remote/mcp/${Uri.encodeComponent(id)}/enabled',
          body: {'enabled': on});

  Future<List<AgentRow>> agents() async {
    final j = await _call('GET', '/remote/agents');
    return (j['agents'] as List? ?? const [])
        .map((a) => AgentRow.fromJson(Map<String, dynamic>.from(a)))
        .toList();
  }

  /// A new secret from the PC; the old one stays good for a short while on the PC's side, so a lost answer strands nobody.
  Future<String> rotate() async {
    final j = await _call('POST', '/remote/rotate');
    final s = j['secret'] as String?;
    if (s == null || s.isEmpty) {
      throw const ApiException(
          500, 'The PC answered rotation without a secret.');
    }
    return s;
  }

  Future<void> forget() => _call('DELETE', '/remote/devices/me');

  /// One long request (the event stream, the screen): the first address that answers 200; the caller owns the body.
  Future<http.StreamedResponse> _open(
      String path, Map<String, String> headers) async {
    final order = [
      if (_good != null) _good!,
      ...creds.addresses.where((a) => a != _good)
    ];
    if (order.isEmpty) {
      throw const ApiException(0, 'No address for this PC. Pair again.');
    }
    ApiException? last;
    for (final base in order) {
      try {
        final req = http.Request('GET', Uri.parse('${_clean(base)}$path'))
          ..headers.addAll({..._headers, ...headers});
        final r = await _client.send(req).timeout(kRequestTimeout);
        if (r.statusCode != 200) {
          final body = await r.stream.bytesToString();
          throw _fault(r.statusCode, body);
        }
        _good = base;
        return r;
      } on SocketException catch (e) {
        last = ApiException(0, offlineWords(base, e));
      } on TimeoutException catch (e) {
        last = ApiException(0, offlineWords(base, e));
      } on HandshakeException catch (e) {
        last = ApiException(0, _changedCert(base, e));
      } on http.ClientException catch (e) {
        last = ApiException(0, offlineWords(base, e));
      }
    }
    throw last ?? const ApiException(0, 'Unreachable');
  }

  /// The live stream: one long request whose body is server-sent events. The caller owns the subscription; `lastEventId`
  /// asks the PC to replay what was missed while the phone was away.
  Future<({Stream<String> lines, void Function() cancel})> events(
      {int? lastEventId}) async {
    final r = await _open('/remote/events', {
      'accept': 'text/event-stream',
      if (lastEventId != null) 'last-event-id': '$lastEventId'
    });
    final controller = StreamController<String>();
    final sub =
        r.stream.transform(utf8.decoder).transform(const LineSplitter()).listen(
              controller.add,
              onError: controller.addError,
              onDone: controller.close,
              cancelOnError: true,
            );
    return (lines: controller.stream, cancel: () => sub.cancel());
  }

  /// The owner's hands on the PC from the screen view (2026-11-13): `tap` clicks at (x, y), `scroll` turns the wheel there by the finger's
  /// travel `dy` (a fraction of the picture's height, down positive). x and y are fractions of the picture: the PC's whole desktop.
  /// A tap answers whether it landed where typing writes (2026-11-29): true, false, or null when Windows couldn't say.
  Future<bool?> screenInput(String kind, double x, double y, {double dy = 0}) async {
    final r = await _call('POST', '/remote/screen/input', body: {'kind': kind, 'x': x, 'y': y, 'dy': dy});
    return r['editable'] as bool?;
  }

  /// Writing to the PC (2026-11-29): `text` goes into whatever has the focus there (a long one is pasted, exactly); the PC answers "Typed"
  /// or "Pasted". At most 4000 characters at once (core/remote.py SCREEN_TEXT_MAX). `live`: the keyboard as the owner types, a letter or a
  /// few at a time: typed as keys there, a line break as Enter (only a long paste goes through the PC's clipboard).
  Future<String?> screenText(String text, {bool live = false}) async {
    final r = await _call('POST', '/remote/screen/input', body: {'kind': 'text', 'text': text, if (live) 'live': true});
    return r['done'] as String?;
  }

  /// The PC's files (2026-11-30): no path, where to start ({roots: [{name, path}]}); a path, that folder ({path, parent, entries:
  /// [{name, path, dir, size, modified}], more}). Read only; the PC never lists or sends a secret.
  Future<Map<String, dynamic>> files([String? path]) =>
      _call('GET', path == null ? '/remote/files' : '/remote/files?path=${Uri.encodeQueryComponent(path)}');

  /// One file from the PC, written to `to` as it arrives (`progress`: bytes so far, and the whole when the PC says it).
  Future<void> download(String path, File to, {void Function(int got, int? total)? progress}) =>
      _save('/remote/files/get?path=${Uri.encodeQueryComponent(path)}', to, progress);

  /// The newest phone app waiting on the PC: {version, build, size} (nulls when none).
  Future<Map<String, dynamic>> appOnPc() => _call('GET', '/remote/app');

  /// That app, written to `to`.
  Future<void> downloadApp(File to, {void Function(int got, int? total)? progress}) => _save('/remote/app/apk', to, progress);

  Future<void> _save(String path, File to, void Function(int, int?)? progress) async {
    final r = await _open(path, const {});
    final sink = to.openWrite();
    var got = 0;
    try {
      await for (final chunk in r.stream.timeout(stall)) {
        sink.add(chunk);
        got += chunk.length;
        progress?.call(got, r.contentLength);
      }
    } on Exception {
      // (lost, or quiet for too long. The pages tell an ApiException's words; ClientException's own hold the PC's address, 2026-12-24)
      throw const ApiException(0, 'The connection to the PC was lost before all of it came. Try again.');
    } finally {
      await sink.close();
    }
  }

  // -- talking, the clipboard, the notes, sound, a word for an agent (2026-12-23, docs/adr/0058; core/pocket.py) ------------------------
  /// A recording read into words by the PC's ear. The PC may have to start the ear first: up to 100 s.
  Future<({String text, String reader, String? note})> voice(List<int> sound) async {
    final j = await _call('POST', '/remote/voice', sound: sound, wait: const Duration(seconds: 100));
    return (text: '${j['text'] ?? ''}', reader: '${j['reader'] ?? ''}', note: j['note'] as String?);
  }

  List<Map<String, dynamic>> _rows(Object? v) => [for (final x in v as List? ?? const []) Map<String, dynamic>.from(x as Map)];

  /// The PC's copies, newest first: {id, kind: text | image | files, at, pinned, line, text (its first 300), more, w, h, size, files}.
  Future<List<Map<String, dynamic>>> clips([String q = '']) async => _rows((await _call('GET', '/remote/clips?q=${Uri.encodeQueryComponent(q)}'))['clips']);
  Future<Map<String, dynamic>> clip(String id) => _call('GET', '/remote/clips/${Uri.encodeComponent(id)}');
  Future<void> clipImage(String id, File to) => _save('/remote/clips/${Uri.encodeComponent(id)}/image', to, null);
  Future<void> toClipboard(String text) => _call('POST', '/remote/clipboard', body: {'text': text});

  /// The PC's notes: {id, title, snippet, todo, pinned, updated_at, tags, folder}; one whole has `body`.
  Future<List<Map<String, dynamic>>> notes([String q = '']) async => _rows((await _call('GET', '/remote/notes?q=${Uri.encodeQueryComponent(q)}'))['notes']);
  Future<Map<String, dynamic>> note(String id) => _call('GET', '/remote/notes/${Uri.encodeComponent(id)}');
  Future<Map<String, dynamic>> newNote(String title, String body) => _call('POST', '/remote/notes', body: {'title': title, 'body': body});

  /// [base]: the version changed (its updated_at); 409 when the PC's is another by now, and nothing is written.
  Future<Map<String, dynamic>> saveNote(String id, num base, {String? title, String? body}) => _call('PATCH', '/remote/notes/${Uri.encodeComponent(id)}',
      body: {'base': base, if (title != null) 'title': title, if (body != null) 'body': body});

  /// What plays on the PC and how loud: {media: {name, status, title, artist} | null, volume, muted}; [op] first does something about it.
  Future<Map<String, dynamic>> media([String? op]) => op == null ? _call('GET', '/remote/media') : _call('POST', '/remote/media', body: {'op': op});

  /// The owner's words for one of their own agent sessions (an Agents row "watched:…"): {queued, how: step | wake | queue, why}.
  Future<Map<String, dynamic>> sayToAgent(String id, String text) => _call('POST', '/remote/agents/say', body: {'id': id, 'text': text});

  /// One key or shortcut on the PC (2026-11-29): ['enter'], ['ctrl', 'v']… only the keys of typing and editing (core/remote.py SCREEN_KEYS),
  /// pressed `times` times (1..200: core/remote.py KEY_TIMES_MAX).
  Future<void> screenKey(List<String> keys, {int times = 1}) =>
      _call('POST', '/remote/screen/input', body: {'kind': 'key', 'keys': keys, if (times > 1) 'times': times});

  /// The PC's screen as it is now (docs/adr/0031): one long request whose body is JPEG frames, `w` pixels wide at most, one every
  /// `every` seconds (the PC bounds both; it needs this phone's control). The caller owns the subscription; nothing is kept.
  /// Over the public address, less of it: ngrok's free plan carries 1 GB a month, and this is ~50 MB an hour instead of ~700.
  Future<({Stream<Uint8List> frames, void Function() cancel})> screen(
      {int w = 720, int q = 55, double every = 0.7}) async {
    final far = viaPublic;
    final r = await _open(
        '/remote/screen?w=${far ? min(w, 640) : w}&q=${far ? 40 : q}&every=${far ? max(every, 2.0) : every}',
        const {});
    final controller = StreamController<Uint8List>();
    final sub = r.stream.transform(mjpegFrames()).listen(controller.add,
        onError: controller.addError,
        onDone: controller.close,
        cancelOnError: true);
    return (frames: controller.stream, cancel: () => sub.cancel());
  }
}

/// What a typed address means, or null when it isn't one: https:// added when it is left out, the slash at the end dropped.
String? cleanAddress(String text) {
  if (text.trim().isEmpty) return null;
  final a = _clean(text);
  final u = Uri.tryParse(a);
  return u == null || u.scheme != 'https' || u.host.isEmpty ? null : a;
}

/// No address answered: what that means here, and the one thing to do when the phone has no way across networks yet.
String unreachableWords(String pc, {required bool hasPublic}) => hasPublic
    ? '$pc isn\'t answering at any of its addresses. It may be off, asleep or offline.'
    : '$pc isn\'t answering here, and this phone has no address for it across other networks. Once ngrok is set up on the PC, type its address in '
        'this app: Settings → Across networks. Or come back to the PC\'s Wi-Fi once.';

String _clean(String address) {
  var a = address.trim();
  if (!a.startsWith('http://') && !a.startsWith('https://')) a = 'https://$a';
  while (a.endsWith('/')) {
    a = a.substring(0, a.length - 1);
  }
  return a;
}

String _fingerprint(X509Certificate cert) =>
    sha256.convert(cert.der).toString();

/// Monday PCs on this phone's Wi-Fi (docs/adr/0023): every host of its /24 whose port answers TLS with Monday's own certificate: the
/// pinned one once paired, any "CN=Monday" before. A handshake only, no request. ponytail: a /24 sweep, 40 hosts at a time and 0.7 s
/// each (~5 s at most); mDNS when a network isn't a /24 or holds several PCs.
Future<List<String>> findPcs({String? fingerprint, int port = 8790}) async {
  final mine = await wifiAddress();
  if (mine == null) return const [];
  final hosts = sweepHosts(mine), found = <String>[];
  for (var i = 0; i < hosts.length; i += 40) {
    final batch = hosts.sublist(i, min(i + 40, hosts.length));
    final hits =
        await Future.wait(batch.map((h) => _isMonday(h, port, fingerprint)));
    for (var j = 0; j < batch.length; j++) {
      if (hits[j]) found.add('https://${batch[j]}:$port');
    }
  }
  return found;
}

/// This phone's own private IPv4 address on Wi-Fi (or a wired network), or null: never the mobile network's, which isn't swept.
Future<String?> wifiAddress() async {
  for (final i in await NetworkInterface.list(type: InternetAddressType.IPv4)) {
    if (!RegExp(r'^(wlan|en|eth)').hasMatch(i.name)) continue;
    for (final a in i.addresses) {
      if (isPrivate(a.address)) return a.address;
    }
  }
  return null;
}

bool isPrivate(String ip) =>
    RegExp(r'^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)').hasMatch(ip);

/// The other hosts of [ip]'s /24.
List<String> sweepHosts(String ip) {
  final base = ip.substring(0, ip.lastIndexOf('.') + 1);
  return [
    for (var n = 1; n < 255; n++)
      if ('$base$n' != ip) '$base$n'
  ];
}

Future<bool> _isMonday(String host, int port, String? fingerprint) async {
  try {
    final s = await SecureSocket.connect(host, port,
        timeout: const Duration(milliseconds: 700),
        onBadCertificate: (c) => fingerprint == null || fingerprint.isEmpty
            ? c.subject.contains('CN=Monday')
            : _fingerprint(c) == fingerprint);
    s.destroy();
    return true;
  } catch (_) {
    return false; // closed, silent, not TLS, or another certificate
  }
}

const kIosLocalNetwork =
    'This iPhone can\'t reach the PC on this Wi-Fi. If the phone is on the PC\'s Wi-Fi, iOS may be keeping Monday off the local '
    'network: Settings → Privacy & Security → Local Network → Monday Companion on. Or type the PC\'s address across networks.';

/// A connection that failed, in the owner's words with its usual cause (2026-10-31: on a real phone the raw socket text said nothing
/// about the PC's switch or Windows Firewall, the two things that kept it out). Errno: Android/Linux, then iOS.
String offlineWords(String base, Object e) {
  final os = e is SocketException ? e.osError : null;
  final raw = e is SocketException
      ? '${os?.message ?? ''} ${e.message}'
      : (e is http.ClientException ? e.message : '$e');
  final m = raw.toLowerCase();
  final code = os?.errorCode;
  if (Platform.isIOS &&
      (code == 65 || code == 1 || m.contains('no route') || m.contains('not permitted'))) {
    return kIosLocalNetwork; // (iOS answers a denied Local Network permission as "no route to host")
  }
  if (code == 1 || m.contains('operation not permitted')) {
    return 'This phone won\'t let Monday use the network: in the phone\'s settings, allow Monday Wi-Fi (App info → data usage).';
  }
  if (code == 111 || code == 61 || m.contains('refused')) {
    return 'The PC at $base turned the phone away: in Monday on the PC, Settings → Phone → Phone access must be on.';
  }
  if (code == 113 ||
      code == 65 ||
      code == 101 ||
      code == 51 ||
      m.contains('no route') ||
      m.contains('unreachable')) {
    return 'This phone can\'t reach $base: it has to be on the same Wi-Fi as the PC.';
  }
  if (e is TimeoutException ||
      code == 110 ||
      code == 60 ||
      m.contains('timed out')) {
    return 'No answer from $base in ${kRequestTimeout.inSeconds} s. This phone may be on another Wi-Fi, or Windows Firewall on the PC '
        'keeps it out: Monday\'s Settings → Phone on the PC says which.';
  }
  return 'Unreachable at $base (${raw.trim().isEmpty ? e.runtimeType : raw.trim()})';
}

String _changedCert(String base, HandshakeException e) =>
    'The PC at $base answered with a certificate other than the one pinned at pairing (${e.message}). If Monday\'s certificate was '
    'made again on the PC, pair again; otherwise something sits between this phone and the PC.';

Map<String, dynamic> _decode(http.Response r) {
  if (r.statusCode >= 200 && r.statusCode < 300) {
    if (r.body.isEmpty) return const {};
    final j = jsonDecode(r.body);
    return j is Map ? Map<String, dynamic>.from(j) : {'value': j};
  }
  throw _fault(r.statusCode, r.body);
}

/// An answer that isn't a yes. The PC's own says why, in JSON (`detail` or `reason`); any other page isn't the PC's: ngrok's when the laptop is
/// off or asleep, a proxy's. That is no connection (status 0), so a message stays waiting (2026-12-23: it was "refused" and gone).
ApiException _fault(int status, String body) {
  final why = _reason(body);
  return why != null ? ApiException(status, why) : ApiException(0, 'The PC did not answer ($status). Is it on and awake?');
}

String? _reason(String body) {
  try {
    final j = jsonDecode(body);
    if (j is Map && j['detail'] != null) return j['detail'].toString();
    if (j is Map && j['reason'] != null) return j['reason'].toString();
  } catch (_) {}
  return null;
}
