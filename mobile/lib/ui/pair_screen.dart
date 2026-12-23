// Pairing: the owner opens Settings → Phone in Monday's window on the PC, which shows the PC's address and a 12-digit code good
// for two minutes. The phone checks the code's last six digits against the certificate that answers before it sends the first six
// (docs/adr/0033), and keeps the credential it gets back. Nothing permanent is ever typed or shown.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart' show findPcs, parsePairLink, splitPairingCode;
import '../core/device.dart';
import '../core/session.dart';
import '../theme.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final _address = TextEditingController();
  final _code = TextEditingController();
  final _name = TextEditingController(text: Platform.isIOS ? 'iPhone' : 'Android phone');
  bool _busy = false;
  String? _error;
  List<String>? _found; // Monday PCs this Wi-Fi answered with (findPcs); null while looking (docs/adr/0023)
  bool _typing = false; // the address is the owner's to type: its field stays, whatever the search finds
  bool _naming = false;
  bool _scanned = false; // which button was pressed last: what went wrong stands under it

  @override
  void initState() {
    super.initState();
    _find();
  }

  Future<void> _find() async {
    setState(() => _found = null);
    final found = await findPcs();
    if (!mounted) return;
    setState(() {
      _found = found;
      if (found.length == 1 && _address.text.trim().isEmpty) _address.text = found.first;
    });
  }

  @override
  void dispose() {
    _address.dispose();
    _code.dispose();
    _name.dispose();
    super.dispose();
  }

  String get _phone => _name.text.trim().isEmpty ? 'Phone' : _name.text.trim();

  Future<void> _pair() => _run(false, (s) => s.pair(address: _address.text, code: _code.text, deviceName: _phone));

  /// The PC's picture through the camera (2026-12-23, docs/adr/0058): the address, the code and the certificate in one, nothing to type.
  Future<void> _scan() => _run(true, (s) async {
        final got = await Device.scan(), text = got.text;
        if (text == null) {
          return switch (got.why) {
            'cancelled' => null,
            'denied' => "Allow the camera for Monday in the phone's settings, or type the code.",
            _ => "The camera didn't open. Type the code instead.",
          };
        }
        final link = parsePairLink(text);
        return link == null ? "That isn't Monday's pairing code." : s.pairFromLink(link, _phone);
      });

  Future<void> _run(bool scanned, Future<String?> Function(Session s) pair) async {
    final s = context.read<Session>();
    setState(() {
      _scanned = scanned;
      _busy = true;
      _error = null;
    });
    final err = await pair(s);
    if (!mounted) return;
    setState(() {
      _busy = false;
      _error = err;
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final codeOk = splitPairingCode(_code.text) != null;
    // One PC found and its address taken: nothing to type, so no field in the way (Coucou 0.9.1, MIT: PairingScreen.kt).
    final settled = !_typing && _found?.length == 1 && _address.text.trim() == _found!.first;
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(24, 48, 24, 24),
          children: [
            Text('Pair with your PC', textAlign: TextAlign.center, style: t.headlineMedium),
            const SizedBox(height: 10),
            Text(
              'On the PC, open Monday → Settings → Phone, turn Phone access on and press "Show a pairing code". '
              '${Device.android ? 'Scan the picture it shows, or type its code' : 'Type its code here'}: it lasts two minutes. '
              'This phone has to be on the same Wi-Fi as the PC.',
              textAlign: TextAlign.center,
              style: t.bodyMedium?.copyWith(color: Tokens.textMuted),
            ),
            const SizedBox(height: 28),
            if (Device.android) ...[
              FilledButton.icon(
                onPressed: _busy ? null : _scan,
                icon: const Icon(Icons.qr_code_scanner_rounded, size: 20),
                label: Text(_busy ? 'Pairing with your PC…' : 'Scan the code on the PC'),
              ),
              if (_error != null && _scanned) ...[const SizedBox(height: 12), _Problem(_error!)],
              const SizedBox(height: 20),
              Text('or type it', textAlign: TextAlign.center, style: t.bodySmall),
              const SizedBox(height: 12),
            ],
            if (!settled) ...[
              Text('PC address', style: t.labelSmall),
              const SizedBox(height: 8),
              TextField(
                controller: _address,
                keyboardType: TextInputType.url,
                autocorrect: false,
                textInputAction: TextInputAction.next,
                decoration: const InputDecoration(hintText: 'https://192.168.1.20:8790'),
                onTap: () => _typing = true,
                onChanged: (_) => setState(() => _typing = true),
              ),
              const SizedBox(height: 8),
            ],
            _FoundLine(
              found: _found,
              onPick: (a) => setState(() => _address.text = a),
              onFind: _find,
              onType: settled ? () => setState(() => _typing = true) : null,
            ),
            const SizedBox(height: 20),
            Text('Pairing code', textAlign: TextAlign.center, style: t.labelSmall),
            const SizedBox(height: 8),
            TextField(
              controller: _code,
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(12)],
              textAlign: TextAlign.center,
              style: t.titleLarge?.copyWith(letterSpacing: 4, fontFeatures: const [FontFeature.tabularFigures()]),
              decoration: const InputDecoration(hintText: '123456789012'),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => codeOk && !_busy && _address.text.trim().isNotEmpty ? _pair() : null, // Enter = the button's own test
            ),
            const SizedBox(height: 12),
            if (_naming) ...[
              Text('This phone\'s name', style: t.labelSmall),
              const SizedBox(height: 8),
              TextField(
                controller: _name,
                autofocus: true,
                textCapitalization: TextCapitalization.words,
                decoration: const InputDecoration(hintText: 'Phone'),
              ),
            ] else
              Center(
                child: TextButton.icon(
                  onPressed: () => setState(() => _naming = true),
                  iconAlignment: IconAlignment.end,
                  icon: const Icon(Icons.edit_outlined, size: 16),
                  label: Text('This phone is called ${_name.text}', style: t.bodySmall),
                ),
              ),
            const SizedBox(height: 20),
            if (_error != null && !_scanned) ...[
              _Problem(_error!),
              const SizedBox(height: 16),
            ],
            if (Device.android) // (one button leads: the scan's)
              OutlinedButton(onPressed: _busy || !codeOk || _address.text.trim().isEmpty ? null : _pair, child: const Text('Pair'))
            else
              FilledButton(
                onPressed: _busy || !codeOk || _address.text.trim().isEmpty ? null : _pair,
                child: _busy
                    ? SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Tokens.onPrimary))
                    : const Text('Pair'),
              ),
            const SizedBox(height: 24),
            Text(
              'The code is used once. Its last six digits prove the PC that answers is yours before anything is sent. Afterwards this phone '
              'keeps its own credential in secure storage, until you revoke it on the PC or forget the PC here.',
              textAlign: TextAlign.center,
              style: t.bodySmall,
            ),
          ],
        ),
      ),
    );
  }
}

/// What the search of this Wi-Fi found: looking, the PC (its address filled in), several to pick from, or none and why that may be.
class _FoundLine extends StatelessWidget {
  const _FoundLine({required this.found, required this.onPick, required this.onFind, this.onType});
  final List<String>? found;
  final ValueChanged<String> onPick;
  final VoidCallback onFind;
  final VoidCallback? onType; // null: the address field is on the page

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final f = found;
    if (f == null) {
      return Row(children: [
        const SizedBox(width: 12, height: 12, child: CircularProgressIndicator(strokeWidth: 1.5)),
        const SizedBox(width: 8),
        Expanded(child: Text('Looking for your PC on this Wi-Fi…', style: t.bodySmall)),
      ]);
    }
    final again = TextButton(onPressed: onFind, child: const Text('Find again'));
    if (f.isEmpty) {
      return Row(children: [
        Expanded(
            child: Text(
                'No PC answered on this Wi-Fi. On the PC: Monday → Settings → Phone → Phone access on.'
                '${Platform.isIOS ? ' On this iPhone: Settings → Privacy & Security → Local Network → Monday Companion on. You can always type the address.' : ''}',
                style: t.bodySmall?.copyWith(color: Tokens.amber))),
        again,
      ]);
    }
    if (f.length == 1) {
      final ok = t.bodySmall?.copyWith(color: Tokens.greenText);
      final check = Icon(Icons.check_circle_rounded, size: 16, color: Tokens.greenText);
      if (onType == null) {
        return Row(children: [check, const SizedBox(width: 6), Expanded(child: Text('Found your PC on this Wi-Fi', style: ok)), again]);
      }
      return Column(children: [
        Row(mainAxisSize: MainAxisSize.min, children: [check, const SizedBox(width: 6), Flexible(child: Text('Found your PC on this Wi-Fi', style: ok))]),
        Text(f.first, textAlign: TextAlign.center, style: t.bodySmall),
        Wrap(alignment: WrapAlignment.center, spacing: 8, children: [TextButton(onPressed: onType, child: const Text('Type the address')), again]),
      ]);
    }
    return Wrap(spacing: 8, children: [for (final a in f) ActionChip(label: Text(a), onPressed: () => onPick(a)), again]);
  }
}

class _Problem extends StatelessWidget {
  const _Problem(this.text);
  final String text;
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: Tokens.redBg, borderRadius: BorderRadius.circular(Tokens.radiusField)),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.error_outline_rounded, color: Tokens.redText, size: 18),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: Theme.of(context).textTheme.bodySmall?.copyWith(color: Tokens.redText))),
        ],
      ),
    );
  }
}
