// The pairing with one PC, kept in the platform's secure storage (Android Keystore / iOS Keychain): the device id, the secret,
// the PC's identity, its addresses and the pinned certificate fingerprint. Nothing of this goes in plain preferences or logs.
import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import 'models.dart';

const kAddressesMax = 6; // addresses tried for one PC: the typed one, the PC's own (a VPN's among them), the tunnel's

class Credentials {
  final String deviceId;
  final String secret;
  final PcInfo pc;
  final String fingerprint;
  final String? lanUrl; // the address typed or picked at pairing: the one that demonstrably reached the PC
  final List<String> lanUrls; // the PC's own addresses as hello last named them (docs/adr/0031)
  final String? publicUrl; // the tunnel's address (ngrok), as pairing or hello last named it
  const Credentials({
    required this.deviceId,
    required this.secret,
    required this.pc,
    required this.fingerprint,
    this.lanUrl,
    this.lanUrls = const [],
    this.publicUrl,
  });

  factory Credentials.fromPairing(Pairing p) => Credentials(
        deviceId: p.deviceId,
        secret: p.secret,
        pc: p.pc,
        fingerprint: p.fingerprint,
        lanUrl: p.lanUrl,
        lanUrls: p.lanUrls,
        publicUrl: p.publicUrl,
      );

  Credentials withSecret(String s) => Credentials(
      deviceId: deviceId, secret: s, pc: pc, fingerprint: fingerprint, lanUrl: lanUrl, lanUrls: lanUrls, publicUrl: publicUrl);

  Credentials withAddresses({String? lan, List<String>? lans, String? public}) => Credentials(
      deviceId: deviceId,
      secret: secret,
      pc: pc,
      fingerprint: fingerprint,
      lanUrl: lan ?? lanUrl,
      lanUrls: lans ?? lanUrls,
      publicUrl: public ?? publicUrl);

  /// The addresses to try, in order: the one that reached the PC at pairing, the PC's own, then the tunnel's; each once, at most
  /// [kAddressesMax]. Off the PC's Wi-Fi a private address fails at once (no route) and the next is tried.
  List<String> get addresses {
    final out = <String>[];
    for (final a in [lanUrl, ...lanUrls, publicUrl]) {
      if (a != null && a.isNotEmpty && !out.contains(a)) out.add(a);
    }
    return out.take(kAddressesMax).toList();
  }

  String get bearer => '$deviceId.$secret';
}

const kStorage = FlutterSecureStorage(
  // Android: the plugin's own ciphers with a Keystore key (v10 default; its encryptedSharedPreferences flag is deprecated)
  iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock_this_device),
);

class CredentialStore {
  CredentialStore([this._s = kStorage]);
  final FlutterSecureStorage _s;

  static const _keys = ('device_id', 'secret', 'pc_id', 'pc_name', 'pc_version', 'fingerprint', 'lan_url', 'public_url', 'lan_urls');

  Future<Credentials?> load() async {
    final all = await _s.readAll();
    final id = all[_keys.$1], secret = all[_keys.$2];
    if (id == null || id.isEmpty || secret == null || secret.isEmpty) return null;
    return Credentials(
      deviceId: id,
      secret: secret,
      pc: PcInfo(id: all[_keys.$3] ?? '', name: all[_keys.$4] ?? '', version: all[_keys.$5] ?? ''),
      fingerprint: all[_keys.$6] ?? '',
      lanUrl: all[_keys.$7],
      publicUrl: all[_keys.$8],
      lanUrls: _list(all[_keys.$9]),
    );
  }

  Future<void> save(Credentials c) async {
    await _s.write(key: _keys.$1, value: c.deviceId);
    await _s.write(key: _keys.$2, value: c.secret);
    await _s.write(key: _keys.$3, value: c.pc.id);
    await _s.write(key: _keys.$4, value: c.pc.name);
    await _s.write(key: _keys.$5, value: c.pc.version);
    await _s.write(key: _keys.$6, value: c.fingerprint);
    await _s.write(key: _keys.$7, value: c.lanUrl ?? '');
    await _s.write(key: _keys.$8, value: c.publicUrl ?? '');
    await _s.write(key: _keys.$9, value: jsonEncode(c.lanUrls));
  }

  /// The pairing gone, the owner's own choices on this phone ("pref_…", prefs.dart) kept. Whatever fails on the way: everything goes.
  Future<void> clear() async {
    try {
      for (final k in (await _s.readAll()).keys.toList()) {
        if (!k.startsWith('pref_')) await _s.delete(key: k);
      }
    } catch (_) {
      await _s.deleteAll();
    }
  }

  // What the PC told last (a NOTICE event's id), and the prompts waiting for the PC. Read by the app and by Android's check (notices.dart).
  Future<int?> seen() async => int.tryParse(await _s.read(key: 'notice_seen') ?? '');
  Future<void> setSeen(int id) => _put('notice_seen', '$id');

  Future<List<PendingSend>> waiting() async {
    try {
      return [for (final j in jsonDecode(await _s.read(key: 'waiting') ?? '[]') as List) PendingSend.fromJson(Map<String, dynamic>.from(j as Map))];
    } catch (_) {
      return [];
    }
  }

  Future<void> setWaiting(List<PendingSend> all) => _put('waiting', jsonEncode([for (final p in all) p.toJson()]));

  Future<void> _put(String key, String value) async {
    try {
      await _s.write(key: key, value: value);
    } catch (_) {} // (a store that fails: they hold while the app runs)
  }

  static List<String> _list(String? raw) {
    if (raw == null || raw.isEmpty) return const [];
    try {
      final v = jsonDecode(raw);
      return v is List ? v.map((x) => x.toString()).where((x) => x.isNotEmpty).toList() : const [];
    } catch (_) {
      return const [];
    }
  }
}
