// The answers given to Monday's questions, newest first (GET /remote/decisions, 2026-12-02): what was asked, allowed, denied or expired, when
// and by whom. A tap shows the whole request; nothing here can be changed.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show whenWords;

class DecisionRow extends StatelessWidget {
  const DecisionRow(this.d, {super.key, this.onTap, this.whole = false});
  final Decision d;
  final VoidCallback? onTap;
  final bool whole;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final (icon, c) = switch (d.status) {
      'GRANTED' => (Icons.check_circle_rounded, Tokens.greenText),
      'DENIED' => (Icons.cancel_rounded, Tokens.redText),
      _ => (Icons.schedule_rounded, Tokens.textMuted),
    };
    return InkWell(
      onTap: onTap,
      child: Container(
        constraints: const BoxConstraints(minHeight: 56),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        child: Row(crossAxisAlignment: whole ? CrossAxisAlignment.start : CrossAxisAlignment.center, children: [
          Icon(icon, size: 20, color: c),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(d.ask.what, style: t.bodyMedium, maxLines: whole ? null : 1, overflow: whole ? null : TextOverflow.ellipsis),
              Text([d.word, whenWords(d.at), if (d.byWords.isNotEmpty) d.byWords, if (whole && d.ask.agent != null) d.ask.agent!].join(' · '), style: t.bodySmall),
            ]),
          ),
        ]),
      ),
    );
  }
}

class DecisionsPage extends StatefulWidget {
  const DecisionsPage({super.key});
  @override
  State<DecisionsPage> createState() => _DecisionsPageState();
}

class _DecisionsPageState extends State<DecisionsPage> {
  List<Decision> _all = const [];
  String? _open; // the one shown whole
  String? _error;
  bool _busy = false, _noMore = false;

  @override
  void initState() {
    super.initState();
    _more();
  }

  Future<void> _more() async {
    final api = context.read<Session>().api;
    if (_busy || api == null) return;
    setState(() => _busy = true);
    try {
      final got = await api.decisions(before: _all.isEmpty ? null : _all.last.ask.id);
      if (!mounted) return;
      setState(() {
        _all = [..._all, ...got];
        _noMore = got.length < 50;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.status == 404 ? 'The PC needs an update for this.' : e.reason);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Decisions')),
      body: ListView.builder(
        padding: EdgeInsets.fromLTRB(0, 8, 0, 16 + MediaQuery.paddingOf(context).bottom),
        itemCount: _all.length + 1,
        itemBuilder: (context, i) {
          if (i < _all.length) {
            final d = _all[i], whole = d.ask.id == _open;
            return Column(children: [
              if (i > 0) const Divider(indent: 16, endIndent: 16),
              DecisionRow(d, whole: whole, onTap: () => setState(() => _open = whole ? null : d.ask.id)),
            ]);
          }
          return Padding(
            padding: const EdgeInsets.all(16),
            child: Center(
              child: _busy
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : _error != null
                      ? Column(children: [Text(_error!, style: t.bodySmall), TextButton(onPressed: _more, child: const Text('Try again'))])
                      : _all.isEmpty
                          ? Text('Nothing was asked yet.', style: t.bodySmall)
                          : TextButton(onPressed: _noMore ? null : _more, child: Text(_noMore ? 'No older decisions' : 'Older decisions')),
            ),
          );
        },
      ),
    );
  }
}
