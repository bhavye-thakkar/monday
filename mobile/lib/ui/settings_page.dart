// This phone's pairing: the PC it is paired with, how it is reached, what it may do, the credential's rotation, and Forget.
// Nothing here shows the secret, ever.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'dart:io';

import 'package:flutter/services.dart';

import '../core/api.dart';
import '../core/device.dart';
import '../core/prefs.dart';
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
      padding: EdgeInsets.fromLTRB(Tokens.gutter, 4, Tokens.gutter, 24 + MediaQuery.paddingOf(context).bottom),
      children: [
        _head(context, 'This PC'),
        Card(
          child: Column(children: [
            _row(context, 'Name', c?.pc.name ?? 'N/A'),
            _row(context, 'Monday Core', h?.pc.version.isNotEmpty == true ? h!.pc.version : (c?.pc.version.isNotEmpty == true ? c!.pc.version : 'N/A')),
            _row(context, 'State', said(h?.state ?? 'N/A'), color: h == null ? null : stateColor(h.state.toLowerCase())),
            _row(context, 'Connection', s.state.word, color: stateColor(s.state.key)),
            // (paired over ngrok, the typed address isn't the LAN's: then the first the PC itself named)
            _row(context, 'On the LAN', [c?.lanUrl, ...?c?.lanUrls].firstWhere((a) => a != null && a.isNotEmpty && a != c?.publicUrl, orElse: () => null) ?? 'not set'),
            InkWell(
              onTap: c == null ? null : () => _typeAddress(context, c.publicUrl ?? ''),
              child: _row(context, 'Across networks', c?.publicUrl?.isNotEmpty == true ? c!.publicUrl! : 'not set: tap to type it'),
            ),
            _row(context, 'Reached through', !s.online ? 'not reached now' : (s.api?.viaPublic == true ? 'across networks (saving data)' : 'the PC\'s own address')),
            _row(context, 'Certificate', c?.fingerprint.isNotEmpty == true ? '${c!.fingerprint.substring(0, 16)}… (pinned)' : 'not pinned (public address only)', last: true),
          ]),
        ),
        const SizedBox(height: 20),
        _head(context, 'This phone may'),
        Card(
          child: Column(children: [
            _row(context, 'Send prompts and stop tasks', h == null ? 'N/A' : (h.canControl ? 'yes' : 'no'), color: h == null ? null : (h.canControl ? Tokens.greenText : Tokens.redText)),
            _row(context, 'Answer approvals', h == null ? 'N/A' : (h.canApprove ? 'yes' : 'no, the PC\'s window answers'), color: h == null ? null : (h.canApprove ? Tokens.greenText : Tokens.amber)),
            _row(context, 'See the clipboard and notes', h == null ? 'N/A' : (h.personal == null ? 'update Monday on the PC' : (h.personal! ? 'yes' : 'no')),
                color: h?.personal == null ? null : (h!.personal! ? Tokens.greenText : Tokens.amber), last: !Device.android),
            if (Device.android) const _LockAllow(),
          ]),
        ),
        const SizedBox(height: 6),
        Text('The first three are set on the PC in Settings → Phone, per device.', style: t.bodySmall),
        const SizedBox(height: 20),
        _head(context, "This phone's look"),
        const _Look(),
        const SizedBox(height: 20),
        _head(context, 'Integrations'),
        Card(
          child: ListTile(
            title: const Text('MCP servers'),
            subtitle: const Text('Their state and tools, as the PC reports them'),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: s.online ? () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const McpPage())) : null,
          ),
        ),
        const SizedBox(height: 20),
        _head(context, 'Files and updates'),
        Card(
          child: ListTile(
            title: const Text('Files on the PC'),
            subtitle: const Text('What Monday made, and your folders: tap one to keep it in Downloads/Monday'),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: s.online ? () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const FilesPage())) : null,
          ),
        ),
        const SizedBox(height: 8),
        const _AppUpdate(),
        const SizedBox(height: 20),
        _head(context, 'Credential'),
        Card(
          child: Column(children: [
            _row(context, 'Device id', c?.deviceId ?? 'N/A'),
            _row(context, 'App', '$kAppVersion ($kAppBuild)', last: true),
          ]),
        ),
        const SizedBox(height: 10),
        OutlinedButton.icon(
          onPressed: s.online ? () => _rotate(context) : null,
          icon: const Icon(Icons.autorenew_rounded, size: 18),
          label: const Text('Rotate the credential'),
        ),
        const SizedBox(height: 6),
        Text('A new secret from the PC replaces this one. Do it if you think the phone was copied.', style: t.bodySmall),
        const SizedBox(height: 22),
        OutlinedButton.icon(
          onPressed: () => _forget(context),
          style: OutlinedButton.styleFrom(foregroundColor: Tokens.redText, iconColor: Tokens.redText),
          icon: const Icon(Icons.link_off_rounded, size: 18),
          label: const Text('Forget this PC'),
        ),
        const SizedBox(height: 6),
        Text('Deletes the credential here and on the PC. Pairing again needs a new code from the PC.', style: t.bodySmall),
      ],
    );
  }

  Widget _head(BuildContext context, String words) =>
      Padding(padding: const EdgeInsets.only(left: 4, bottom: 8), child: Text(words, style: Theme.of(context).textTheme.labelSmall));

  /// What it is at the left, the value at the right; a value too long for that goes under it, whole.
  Widget _row(BuildContext context, String label, String value, {Color? color, bool last = false}) {
    final t = Theme.of(context).textTheme;
    return Container(
      width: double.infinity,
      constraints: const BoxConstraints(minHeight: 56),
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      alignment: Alignment.centerLeft,
      decoration: BoxDecoration(border: last ? null : Border(bottom: BorderSide(color: Tokens.edge))),
      child: SizedBox(
        width: double.infinity,
        child: Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 12,
          runSpacing: 2,
          children: [Text(label, style: t.labelLarge), Text(value, style: t.bodyMedium?.copyWith(color: color ?? Tokens.textMuted))],
        ),
      ),
    );
  }

  /// The address Monday shows on the PC in Settings → Phone: for a phone that can't reach the PC to hear it.
  Future<void> _typeAddress(BuildContext context, String now) async {
    final field = TextEditingController(text: now); // (not disposed: the sheet still draws it while it goes down)
    final s = context.read<Session>();
    final text = await showModalBottomSheet<String>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      sheetAnimationStyle: sheetRise,
      builder: (c) {
        final t = Theme.of(c).textTheme;
        return SingleChildScrollView(
          padding: EdgeInsets.fromLTRB(20, 0, 20, 20 + MediaQuery.viewInsetsOf(c).bottom + MediaQuery.paddingOf(c).bottom),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('The PC across networks', style: t.titleLarge),
            const SizedBox(height: 8),
            Text('The address Monday shows on the PC in Settings → Phone, ending in ngrok-free.dev.', style: t.bodySmall),
            const SizedBox(height: 16),
            TextField(
              controller: field,
              keyboardType: TextInputType.url,
              autocorrect: false,
              decoration: const InputDecoration(hintText: 'https://your-name.ngrok-free.dev'),
            ),
            const SizedBox(height: 16),
            Row(children: [
              Expanded(child: OutlinedButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel'))),
              const SizedBox(width: 10),
              Expanded(child: FilledButton(onPressed: () => Navigator.pop(c, field.text), child: const Text('Save'))),
            ]),
          ]),
        );
      },
    );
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

class _Look extends StatelessWidget {
  const _Look();

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: prefs,
        builder: (context, _) => Wrap(spacing: 8, children: [
          for (final (key, words) in const [('dark', 'Dark'), ('light', 'Light'), ('phone', 'As the phone')])
            ChoiceChip(
              label: Text(words),
              selected: prefs.look == key,
              showCheckmark: false,
              selectedColor: Tokens.primary,
              labelStyle: Theme.of(context).textTheme.labelSmall?.copyWith(color: prefs.look == key ? Tokens.onPrimary : Tokens.text),
              onSelected: (_) => prefs.setLook(key),
            ),
        ]),
      );
}

/// The phone's screen lock before every Allow (2026-12-02), off until the owner wants it. Both ways need the lock opened once: who holds an
/// unlocked phone can't simply switch it off.
class _LockAllow extends StatelessWidget {
  const _LockAllow();

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: prefs,
        builder: (context, _) => SwitchListTile(
          title: const Text('Ask for the screen lock before Allow'),
          subtitle: const Text("This phone asks; the PC doesn't check it."),
          value: prefs.lockAllow,
          onChanged: (on) async {
            final got = await Device.confirmOwner(on ? 'Ask before every Allow?' : 'Stop asking before Allow?', 'Monday on this phone');
            if (got == 'yes') {
              await prefs.setLockAllow(on);
            } else if (got == 'none' && context.mounted) {
              ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('This phone has no screen lock. Set one in its settings first.')));
            }
          },
        ),
      );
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
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(_words),
          if (_progress != null) ...[const SizedBox(height: 8), LinearProgressIndicator(value: _progress)],
          const SizedBox(height: 12),
          Wrap(spacing: 10, runSpacing: 10, children: [
            OutlinedButton(onPressed: _busy ? null : _check, child: const Text('Check the PC')),
            if (_newer != null)
              FilledButton(onPressed: _busy ? null : _update, child: Text('Update to ${_newer!['version']} (${_newer!['build']})')),
          ]),
        ]),
      ),
    );
  }
}

