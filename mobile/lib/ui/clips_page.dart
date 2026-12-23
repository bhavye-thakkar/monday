// The PC's clipboard on the phone (2026-12-23, docs/adr/0058, the owner: "the clipboard and notes on the phone"): what was copied there, newest
// first (the copies Monday's notch keeps; what looks like a key or a password is never among them), a tap copies it here, and a text from here goes
// onto the PC's clipboard. Needs this phone's right to it, which the owner gives on the PC (core/pocket.py).
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/device.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show whenWords;
import 'files_page.dart';
import 'pet.dart';

/// Why the clipboard and the notes aren't shown on this phone, or null when they are.
String? personalOff(Session s) => switch (s.hello?.personal) {
      true => null,
      false => 'Your PC keeps these from this phone. On the PC: Monday → Settings → Phone → May see your clipboard and notes.',
      null => s.hello == null ? 'They load when the PC answers.' : 'Update Monday on the PC first.',
    };

/// The field over a list from the PC: it asks once the typing rests.
class PcSearch extends StatefulWidget {
  const PcSearch({super.key, required this.hint, required this.onAsk});
  final String hint;
  final ValueChanged<String> onAsk;
  @override
  State<PcSearch> createState() => _PcSearchState();
}

class _PcSearchState extends State<PcSearch> {
  Timer? _rest;
  @override
  void dispose() {
    _rest?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => TextField(
        autocorrect: false,
        textInputAction: TextInputAction.search,
        decoration: InputDecoration(hintText: widget.hint, prefixIcon: const Icon(Icons.search_rounded)),
        onChanged: (v) {
          _rest?.cancel();
          _rest = Timer(const Duration(milliseconds: 300), () => widget.onAsk(v.trim()));
        },
      );
}

/// A page of the owner's own things on the PC: its [child] is there once this phone may see them, also when the owner allows it just now.
class PersonalPage extends StatelessWidget {
  const PersonalPage({super.key, required this.title, required this.child});
  final String title;
  final Widget child;
  @override
  Widget build(BuildContext context) {
    final off = personalOff(context.watch<Session>());
    return Scaffold(
      appBar: AppBar(title: Text(title)),
      body: off == null ? child : Center(child: SingleChildScrollView(child: Blank(title: 'Not on this phone', line: off))),
    );
  }
}

class ClipsPage extends StatelessWidget {
  const ClipsPage({super.key});
  @override
  Widget build(BuildContext context) => const PersonalPage(title: 'Clipboard', child: _Clips());
}

class _Clips extends StatefulWidget {
  const _Clips();
  @override
  State<_Clips> createState() => _ClipsState();
}

class _ClipsState extends State<_Clips> {
  final _text = TextEditingController();
  List<Map<String, dynamic>>? _rows;
  String? _error, _busy; // _busy: the copy being fetched, or '' while a text goes to the PC
  String _q = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final api = context.read<Session>().api, q = _q;
    if (api == null) return setState(() => _error = 'Not connected to the PC.');
    try {
      final got = await api.clips(q);
      if (!mounted || q != _q) return; // (an older question's answer)
      setState(() {
        _rows = got;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted && q == _q) setState(() => _error = e.reason);
    }
  }

  void _say(String words, [SnackBarAction? action]) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(words), action: action));
  }

  /// One thing with the PC at a time, its failure in words.
  Future<void> _do(String what, Future<void> Function(RemoteApi api) work) async {
    final api = context.read<Session>().api;
    if (api == null || _busy != null) return;
    setState(() => _busy = what);
    try {
      await work(api);
    } on ApiException catch (e) {
      _say(e.reason);
    } catch (e) {
      _say('Not done: $e');
    } finally {
      if (mounted) setState(() => _busy = null);
    }
  }

  void _send() => _do('', (api) async {
        final words = _text.text;
        await api.toClipboard(words);
        if (!mounted) return;
        if (_text.text == words) _text.clear();
        _say("On the PC's clipboard");
        await _load();
      });

  Future<void> _paste() async {
    final got = await Clipboard.getData(Clipboard.kTextPlain);
    if (!mounted) return;
    got?.text?.isNotEmpty ?? false ? setState(() => _text.text = got!.text!) : _say("This phone's clipboard has no text.");
  }

  void _take(Map<String, dynamic> c) {
    final id = '${c['id']}';
    switch (c['kind']) {
      case 'files':
        Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const FilesPage()));
      case 'image':
        _do(id, (api) async {
          final tmp = File('${await Device.cacheDir()}/copied-$id.png');
          await api.clipImage(id, tmp);
          final uri = await Device.save(tmp.path, 'copied-$id.png', 'image/png');
          _say('Saved to Downloads/Monday', SnackBarAction(label: 'Open', onPressed: () => Device.open(uri, 'image/png').catchError((_) {})));
        });
      default:
        _do(id, (api) async {
          final whole = c['more'] == true ? '${(await api.clip(id))['text'] ?? ''}' : '${c['text'] ?? ''}';
          await Clipboard.setData(ClipboardData(text: whole));
          HapticFeedback.selectionClick();
          _say('Copied to this phone');
        });
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme, rows = _rows;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 24 + MediaQuery.paddingOf(context).bottom),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                TextField(controller: _text, minLines: 1, maxLines: 5, decoration: const InputDecoration(hintText: 'Text for the PC'), onChanged: (_) => setState(() {})),
                const SizedBox(height: 10),
                Wrap(alignment: WrapAlignment.end, spacing: 8, runSpacing: 8, children: [
                  OutlinedButton(onPressed: _paste, child: const Text('Paste from this phone')),
                  FilledButton(onPressed: _text.text.trim().isEmpty || _busy != null ? null : _send, child: const Text('Send to the PC')),
                ]),
              ]),
            ),
          ),
          const SizedBox(height: 16),
          PcSearch(
              hint: 'Search the copies',
              onAsk: (q) {
                _q = q;
                _load();
              }),
          const SizedBox(height: 12),
          if (_error != null)
            Text(_error!, style: t.bodySmall?.copyWith(color: Tokens.redText))
          else if (rows == null)
            const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator()))
          else if (rows.isEmpty)
            Padding(
                padding: const EdgeInsets.all(16),
                child: Text(_q.isEmpty ? 'Nothing copied on the PC since it started.' : 'Nothing copied has these words.', style: t.bodySmall))
          else
            Card(
              clipBehavior: Clip.antiAlias,
              child: Column(children: [
                for (final (i, c) in rows.indexed) ...[if (i > 0) const Divider(), _row(t, c)],
              ]),
            ),
        ],
      ),
    );
  }

  Widget _row(TextTheme t, Map<String, dynamic> c) {
    final kind = c['kind'], files = (c['files'] as List? ?? const []).map((f) => '${(f as Map)['name']}').join(', ');
    final (icon, tip, words) = switch (kind) {
      'image' => (Icons.image_outlined, 'Keep in Downloads', '${c['line'] ?? 'A picture'}'),
      'files' => (Icons.folder_outlined, 'Files on the PC', files.isEmpty ? '${c['line'] ?? ''}' : files),
      _ => (Icons.notes_rounded, 'Copy to this phone', '${c['text'] ?? c['line'] ?? ''}'.trim()),
    };
    return ListTile(
      leading: Icon(icon),
      title: Text(words, maxLines: 3, overflow: TextOverflow.ellipsis, style: t.bodyMedium),
      subtitle: Text([whenWords((c['at'] as num?)?.toDouble() ?? 0), if (c['pinned'] == true) 'Pinned'].where((w) => w.isNotEmpty).join(' · ')),
      trailing: _busy == c['id']
          ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
          : Icon(kind == 'files' ? Icons.chevron_right_rounded : kind == 'image' ? Icons.download_outlined : Icons.copy_rounded, size: 20, semanticLabel: tip),
      onTap: () => _take(c),
    );
  }
}
