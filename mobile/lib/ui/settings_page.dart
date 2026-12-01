// This phone's pairing: the PC it is paired with, how it is reached, what it may do, the credential's rotation, and Forget.
// Nothing here shows the secret, ever.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'dart:io';

import 'package:flutter/services.dart';

import '../core/api.dart';
import '../core/device.dart';
import '../core/session.dart';
import '../theme.dart';
import 'files_page.dart';
import 'mcp_page.dart';

class SettingsPage extends StatelessWidget {
  const SettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final t = Theme.of(context).textTheme;
    final c = s.creds;
    final h = s.hello;
    return ListView(
      padding: const EdgeInsets.fromLTRB(Tokens.gutter, 12, Tokens.gutter, 24),
      children: [
        Text('THIS PC', style: t.labelSmall),
        const SizedBox(height: 8),
        Card(
          child: Column(children: [
            _row('Name', c?.pc.name ?? 'N/A'),
            _row('Monday Core', h?.pc.version.isNotEmpty == true ? h!.pc.version : (c?.pc.version.isNotEmpty == true ? c!.pc.version : 'N/A')),
            _row('State', h?.state ?? 'N/A', color: h == null ? null : stateColor(h.state.toLowerCase())),
            _row('Connection', s.state.word, color: stateColor(s.state.key)),
            _row('On the LAN', c?.lanUrl?.isNotEmpty == true ? c!.lanUrl! : 'not set'),
            InkWell(
              onTap: c == null ? null : () => _typeAddress(context, c.publicUrl ?? ''),
              child: _row('Across networks', c?.publicUrl?.isNotEmpty == true ? c!.publicUrl! : 'not set: tap to type it'),
            ),
            _row('Reached through', !s.online ? 'not reached now' : (s.api?.viaPublic == true ? 'across networks (saving data)' : 'the PC\'s own address')),
            _row('Certificate', c?.fingerprint.isNotEmpty == true ? '${c!.fingerprint.substring(0, 16)}… (pinned)' : 'not pinned (public address only)', last: true),
          ]),
        ),
        const SizedBox(height: 18),
        Text('THIS PHONE MAY', style: t.labelSmall),
        const SizedBox(height: 8),
        Card(
          child: Column(children: [
            _row('Send prompts and stop tasks', h == null ? 'N/A' : (h.canControl ? 'yes' : 'no'), color: h == null ? null : (h.canControl ? Tokens.greenText : Tokens.redText)),
            _row('Answer approvals', h == null ? 'N/A' : (h.canApprove ? 'yes' : 'no, the PC\'s window answers'), color: h == null ? null : (h.canApprove ? Tokens.greenText : Tokens.amber), last: true),
          ]),
        ),
        const SizedBox(height: 6),
        Text('These are set on the PC in Settings → Phone, per device.', style: t.bodySmall),
        const SizedBox(height: 18),
        Text('INTEGRATIONS', style: t.labelSmall),
        const SizedBox(height: 8),
        Card(
          child: ListTile(
            title: const Text('MCP servers'),
            subtitle: const Text('Their state and tools, as the PC reports them'),
            trailing: const Icon(Icons.chevron_right),
            onTap: s.online ? () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const McpPage())) : null,
          ),
        ),
        const SizedBox(height: 18),
        Text('FILES AND UPDATES', style: t.labelSmall),
        const SizedBox(height: 8),
        Card(
          child: ListTile(
            title: const Text('Files on the PC'),
            subtitle: const Text('What Monday made, and your folders: tap one to keep it in Downloads/Monday'),
            trailing: const Icon(Icons.chevron_right),
            onTap: s.online ? () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const FilesPage())) : null,
          ),
        ),
        const SizedBox(height: 8),
        const _AppUpdate(),
        const SizedBox(height: 18),
        Text('CREDENTIAL', style: t.labelSmall),
        const SizedBox(height: 8),
        Card(
          child: Column(children: [
            _row('Device id', c?.deviceId ?? 'N/A'),
            _row('App', '$kAppVersion ($kAppBuild)', last: true),
          ]),
        ),
        const SizedBox(height: 10),
        OutlinedButton.icon(
          onPressed: s.online ? () => _rotate(context) : null,
          icon: const Icon(Icons.autorenew, size: 18),
          label: const Text('Rotate the credential'),
        ),
        const SizedBox(height: 6),
        Text('A new secret from the PC replaces this one. Do it if you think the phone was copied.', style: t.bodySmall),
        const SizedBox(height: 22),
        OutlinedButton.icon(
          onPressed: () => _forget(context),
          style: OutlinedButton.styleFrom(foregroundColor: Tokens.redText),
          icon: const Icon(Icons.link_off, size: 18),
          label: const Text('Forget this PC'),
        ),
        const SizedBox(height: 6),
        Text('Deletes the credential here and on the PC. Pairing again needs a new code from the PC.', style: t.bodySmall),
      ],
    );
  }

  Widget _row(String label, String value, {Color? color, bool last = false}) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(border: last ? null : const Border(bottom: BorderSide(color: Tokens.divider))),
      child: Row(
        children: [
          Text(label, style: const TextStyle(color: Tokens.textNav, fontSize: 13.5)),
          const SizedBox(width: 12),
          Expanded(child: Text(value, textAlign: TextAlign.right, style: TextStyle(color: color ?? Tokens.text, fontSize: 13.5), overflow: TextOverflow.ellipsis, maxLines: 2)),
        ],
      ),
    );
  }

  /// The address Monday shows on the PC in Settings → Phone: for a phone that can't reach the PC to hear it.
  Future<void> _typeAddress(BuildContext context, String now) async {
    final field = TextEditingController(text: now);
    final s = context.read<Session>();
    final text = await showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        backgroundColor: Tokens.card,
        title: const Text('The PC across networks'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('The address Monday shows on the PC in Settings → Phone, ending in ngrok-free.dev.'),
          const SizedBox(height: 12),
          TextField(
            controller: field,
            keyboardType: TextInputType.url,
            autocorrect: false,
            decoration: const InputDecoration(hintText: 'https://your-name.ngrok-free.dev'),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, field.text), child: const Text('Save')),
        ],
      ),
    );
    field.dispose();
    if (text == null) return;
    final err = await s.setPublicAddress(text);
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(err ?? 'Connected across networks.')));
    }
  }

  Future<void> _rotate(BuildContext context) async {
    final err = await context.read<Session>().rotate();
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(err == null ? 'The credential was rotated' : 'Not rotated: $err')));
    }
  }

  Future<void> _forget(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        backgroundColor: Tokens.card,
        title: const Text('Forget this PC?'),
        content: const Text('The credential is deleted here and revoked on the PC. You pair again with a new code.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Forget')),
        ],
      ),
    );
    if (yes == true && context.mounted) await context.read<Session>().forget();
  }
}

/// The phone app's new version from the PC (2026-11-30, the owner: "update the phone app itself"): no cable or adb; Android's installer asks
/// the owner, and installs only an app signed like this one.
class _AppUpdate extends StatefulWidget {
  const _AppUpdate();
  @override
  State<_AppUpdate> createState() => _AppUpdateState();
}

class _AppUpdateState extends State<_AppUpdate> {
  String _words = 'This app is $kAppVersion ($kAppBuild).';
  Map<String, dynamic>? _newer;
  bool _busy = false;
  double? _progress;

  Future<void> _check() async {
    final api = context.read<Session>().api;
    if (api == null) return;
    setState(() {
      _busy = true;
      _words = 'Asking the PC…';
    });
    try {
      final a = await api.appOnPc();
      final build = (a['build'] as num?)?.toInt();
      if (!mounted) return;
      setState(() {
        _newer = build != null && build > kAppBuild ? a : null;
        _words = build == null
            ? 'The PC has no phone app waiting.'
            : build > kAppBuild
                ? 'The PC has ${a['version']} ($build).'
                : 'This is the newest the PC has (${a['version']}).';
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _words = e.reason);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _update() async {
    final api = context.read<Session>().api;
    final a = _newer;
    if (api == null || a == null) return;
    setState(() => _busy = true);
    try {
      if (!await Device.mayInstall()) {
        // (asked before the download, not after it: the emulator run, 2026-11-30, downloaded 17 MB twice)
        if (mounted) setState(() => _words = 'Allow Monday to install apps on the page Android opened, then tap Update again.');
        return;
      }
      if (mounted) {
        setState(() {
          _progress = 0;
          _words = 'Downloading ${a['version']}…';
        });
      }
      final f = File('${await Device.cacheDir()}/monday-companion-${a['version']}+${a['build']}.apk');
      await api.downloadApp(f, progress: (got, total) {
        if (mounted && total != null && total > 0) setState(() => _progress = got / total);
      });
      final how = await Device.install(f.path);
      if (mounted) {
        setState(() => _words = how == 'asked'
            ? 'Allow Monday to install apps on the page Android opened, then tap Update again.'
            : 'Android is installing ${a['version']}: confirm it there.');
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _words = e.reason);
    } on PlatformException catch (e) {
      if (mounted) setState(() => _words = e.message ?? '$e');
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          _progress = null;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(_words),
          if (_progress != null) ...[const SizedBox(height: 8), LinearProgressIndicator(value: _progress)],
          const SizedBox(height: 10),
          Row(children: [
            OutlinedButton(onPressed: _busy ? null : _check, child: const Text('Check the PC')),
            if (_newer != null) ...[
              const SizedBox(width: 10),
              FilledButton(onPressed: _busy ? null : _update, child: Text('Update to ${_newer!['version']} (${_newer!['build']})')),
            ],
          ]),
        ]),
      ),
    );
  }
}

