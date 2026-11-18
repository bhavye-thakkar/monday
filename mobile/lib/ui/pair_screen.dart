// Pairing: the owner opens Settings → Phone in Monday's window on the PC, which shows the PC's address and a 12-digit code good
// for two minutes. The phone checks the code's last six digits against the certificate that answers before it sends the first six
// (docs/adr/0033), and keeps the credential it gets back. Nothing permanent is ever typed or shown.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart' show findPcs, splitPairingCode;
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

  Future<void> _pair() async {
    final s = context.read<Session>();
    setState(() {
      _busy = true;
      _error = null;
    });
    final err = await s.pair(address: _address.text, code: _code.text, deviceName: _name.text.trim().isEmpty ? 'Phone' : _name.text.trim());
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
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(Tokens.gutter, 40, Tokens.gutter, 24),
          children: [
            Text('Pair with your PC', style: t.titleLarge),
            const SizedBox(height: 8),
            Text(
              'On the PC, open Monday → Settings → Phone, turn Phone access on and press "Show a pairing code". It shows this PC\'s '
              'address and a code that lasts two minutes. This phone has to be on the same Wi-Fi as the PC.',
              style: t.bodyMedium?.copyWith(color: Tokens.textNav),
            ),
            const SizedBox(height: 28),
            Text('PC ADDRESS', style: t.labelSmall),
            const SizedBox(height: 6),
            TextField(
              controller: _address,
              keyboardType: TextInputType.url,
              autocorrect: false,
              textInputAction: TextInputAction.next,
              decoration: const InputDecoration(hintText: 'https://192.168.1.20:8790'),
              onChanged: (_) => setState(() {}),
            ),
            const SizedBox(height: 6),
            _FoundLine(found: _found, onPick: (a) => setState(() => _address.text = a), onFind: _find),
            const SizedBox(height: 18),
            Text('PAIRING CODE', style: t.labelSmall),
            const SizedBox(height: 6),
            TextField(
              controller: _code,
              keyboardType: TextInputType.number,
              inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(12)],
              style: const TextStyle(fontSize: 22, letterSpacing: 4, fontFeatures: [FontFeature.tabularFigures()]),
              decoration: const InputDecoration(hintText: '123456789012'),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => codeOk && !_busy && _address.text.trim().isNotEmpty ? _pair() : null, // Enter = the button's own test
            ),
            const SizedBox(height: 18),
            Text('THIS PHONE\'S NAME', style: t.labelSmall),
            const SizedBox(height: 6),
            TextField(controller: _name, textCapitalization: TextCapitalization.words, decoration: const InputDecoration(hintText: 'Phone')),
            const SizedBox(height: 28),
            if (_error != null) ...[
              _Problem(_error!),
              const SizedBox(height: 14),
            ],
            FilledButton(
              onPressed: _busy || !codeOk || _address.text.trim().isEmpty ? null : _pair,
              child: _busy
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Tokens.onOrange))
                  : const Text('Pair'),
            ),
            const SizedBox(height: 24),
            Text(
              'The code is used once. Its last six digits prove the PC that answers is yours before anything is sent. Afterwards this phone '
              'keeps its own credential in secure storage, until you revoke it on the PC or forget the PC here.',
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
  const _FoundLine({required this.found, required this.onPick, required this.onFind});
  final List<String>? found;
  final ValueChanged<String> onPick;
  final VoidCallback onFind;

  @override
  Widget build(BuildContext context) {
    final f = found;
    if (f == null) {
      return const Row(children: [
        SizedBox(width: 12, height: 12, child: CircularProgressIndicator(strokeWidth: 1.5)),
        SizedBox(width: 8),
        Expanded(child: Text('Looking for your PC on this Wi-Fi…', style: TextStyle(color: Tokens.textMuted, fontSize: 13))),
      ]);
    }
    final again = TextButton(onPressed: onFind, child: const Text('Find again'));
    if (f.isEmpty) {
      return Row(children: [
        Expanded(
            child: Text(
                'No PC answered on this Wi-Fi. On the PC: Monday → Settings → Phone → Phone access on.'
                '${Platform.isIOS ? ' On this iPhone: Settings → Privacy & Security → Local Network → Monday Companion on. You can always type the address.' : ''}',
                style: const TextStyle(color: Tokens.amber, fontSize: 13))),
        again,
      ]);
    }
    if (f.length == 1) {
      return Row(children: [
        const Icon(Icons.check_circle, size: 16, color: Tokens.greenText),
        const SizedBox(width: 6),
        const Expanded(child: Text('Found your PC on this Wi-Fi', style: TextStyle(color: Tokens.greenText, fontSize: 13))),
        again,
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
          const Icon(Icons.error_outline, color: Tokens.redText, size: 18),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: const TextStyle(color: Tokens.redText))),
        ],
      ),
    );
  }
}
