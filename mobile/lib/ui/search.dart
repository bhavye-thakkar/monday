// The search on top of History and Tasks (2026-12-02): first what is loaded here, at once; on History the PC's older rows too, asked 400 ms
// after the last letter (GET /remote/search). Nothing searched for is kept.
import 'dart:async';

import 'package:flutter/material.dart' hide Step;
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show MarkdownBody, plainWords, whenWords;
import 'pet.dart';
import 'task_card.dart';
import 'tasks_page.dart' show TaskScreen;

/// Is [q] (trimmed, lower case) in one of them?
bool found(String q, Iterable<String?> texts) => q.isEmpty || texts.any((t) => t != null && t.toLowerCase().contains(q));

class SearchField extends StatelessWidget {
  const SearchField({super.key, required this.controller, required this.hint, required this.onChanged});
  final TextEditingController controller;
  final String hint;
  final ValueChanged<String> onChanged;
  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 16),
        child: TextField(
          controller: controller,
          textInputAction: TextInputAction.search,
          autocorrect: false,
          onChanged: onChanged,
          decoration: InputDecoration(
            hintText: hint,
            prefixIcon: const Icon(Icons.search_rounded, size: 20),
            suffixIcon: controller.text.isEmpty
                ? null
                : IconButton(
                    tooltip: 'Clear the search',
                    icon: const Icon(Icons.close_rounded, size: 20),
                    onPressed: () {
                      controller.clear();
                      onChanged('');
                    },
                  ),
          ),
        ),
      );
}

/// What the PC finds for [q] beyond the prompts already shown above it ([shown], their message ids).
class PcSearch extends StatefulWidget {
  const PcSearch({super.key, required this.q, required this.shown});
  final String q;
  final Set<int> shown;
  @override
  State<PcSearch> createState() => _PcSearchState();
}

class _PcSearchState extends State<PcSearch> {
  Timer? _wait;
  int _asked = 0; // the newest question: an older one's answer is dropped
  ({List<Message> messages, List<Task> tasks})? _got;
  String? _why; // why there is no answer of the PC's
  bool _off = false; // ...because it couldn't be reached

  @override
  void initState() {
    super.initState();
    _ask();
  }

  @override
  void didUpdateWidget(PcSearch old) {
    super.didUpdateWidget(old);
    if (old.q != widget.q || (_off && context.read<Session>().online)) _ask(); // (the PC is back: what it has is asked for)
  }

  @override
  void dispose() {
    _wait?.cancel();
    super.dispose();
  }

  void _ask() {
    _wait?.cancel();
    final n = ++_asked;
    _got = null;
    _why = null;
    _off = false;
    if (widget.q.length < 2) return; // (the PC takes 2 to 200 characters)
    _wait = Timer(const Duration(milliseconds: 400), () async {
      final s = context.read<Session>();
      ({List<Message> messages, List<Task> tasks})? got;
      String? why;
      var off = false;
      try {
        if (s.api == null || !s.online) throw const ApiException(0, '');
        got = await s.api!.search(widget.q);
      } on ApiException catch (e) {
        off = !s.online; // (asked again only once the PC is back, not for every failure)
        why = e.unreachable
            ? 'Only what is loaded here was searched: the rest needs the PC.'
            : e.status == 404
                ? 'Only what is loaded here was searched: the PC needs an update for the rest.'
                : e.reason;
      }
      if (!mounted || n != _asked) return;
      setState(() {
        _got = got;
        _why = why;
        _off = off;
      });
    });
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    if (widget.q.length < 2) return const SizedBox.shrink();
    if (_why != null) return Padding(padding: const EdgeInsets.fromLTRB(4, 8, 4, 16), child: Text(_why!, style: t.bodySmall));
    final got = _got;
    if (got == null) {
      return const Padding(
        padding: EdgeInsets.all(16),
        child: Center(child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))),
      );
    }
    final messages = got.messages.where((m) => !widget.shown.contains(m.id) && m.text.isNotEmpty).toList();
    if (messages.isEmpty && got.tasks.isEmpty) {
      return widget.shown.isNotEmpty
          ? const SizedBox.shrink()
          : Blank(mood: Mood.idle, title: 'Nothing found for “${widget.q}”', line: 'Neither here nor on the PC.');
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (got.tasks.isNotEmpty)
        _list(context, 'Tasks on the PC', [
          for (final x in got.tasks)
            ListTile(
              title: Text(x.prompt, maxLines: 2, overflow: TextOverflow.ellipsis),
              subtitle: Text('${said(TaskCard.word(x.status))} · ${x.id}'),
              onTap: () => _push(context, TaskScreen(taskId: x.id)),
            ),
        ]),
      if (messages.isNotEmpty)
        _list(context, 'Messages on the PC', [
          for (final m in messages)
            ListTile(
              title: Text(plainWords(m.text), maxLines: 2, overflow: TextOverflow.ellipsis),
              subtitle: Text('${_who(m)} · ${whenWords(m.ts)}'),
              onTap: () => _push(context, _MessageScreen(m)),
            ),
        ]),
    ]);
  }

  Widget _list(BuildContext context, String title, List<Widget> rows) => Padding(
        padding: const EdgeInsets.only(bottom: 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Padding(padding: const EdgeInsets.only(left: 4, bottom: 8), child: Text(title, style: Theme.of(context).textTheme.labelSmall)),
          Card(
            clipBehavior: Clip.antiAlias,
            child: Column(children: [
              for (final (i, r) in rows.indexed) ...[if (i > 0) const Divider(), r],
            ]),
          ),
        ]),
      );

  static void _push(BuildContext context, Widget page) => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => page));
}

String _who(Message m) => m.role == 'user' ? 'You' : 'Monday';

/// One message found on the PC, whole. It isn't put in the loaded thread: a gap there would break "Older prompts".
class _MessageScreen extends StatelessWidget {
  const _MessageScreen(this.m);
  final Message m;
  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(_who(m))),
        body: ListView(
          padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, Tokens.gutter + MediaQuery.paddingOf(context).bottom),
          children: [
            Text(whenWords(m.ts), style: Theme.of(context).textTheme.bodySmall),
            const SizedBox(height: 12),
            SelectionArea(child: MarkdownBody(m.text)),
          ],
        ),
      );
}
