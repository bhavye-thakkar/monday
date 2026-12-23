// The PC's notes on the phone (2026-12-23, docs/adr/0058, the owner: "the clipboard and notes on the phone"): search, read, change, write a new one;
// they live on the PC, nothing is kept here. A change says which version it was made from: when the note changed on the PC meanwhile the PC
// refuses it, and the owner's words are kept until they choose (core/pocket.py). No delete, no whiteboards from here.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show MarkdownBody, whenWords;
import 'clips_page.dart' show PcSearch, PersonalPage;

class NotesPage extends StatelessWidget {
  const NotesPage({super.key});
  @override
  Widget build(BuildContext context) => const PersonalPage(title: 'Notes', child: _Notes());
}

class _Notes extends StatefulWidget {
  const _Notes();
  @override
  State<_Notes> createState() => _NotesState();
}

class _NotesState extends State<_Notes> {
  List<Map<String, dynamic>>? _rows;
  String? _error;
  String _q = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final api = context.read<Session>().api, q = _q;
    if (api == null) return setState(() => _error = 'Not connected to the PC.');
    try {
      final got = await api.notes(q);
      if (!mounted || q != _q) return;
      setState(() {
        _rows = got;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted && q == _q) setState(() => _error = e.reason);
    }
  }

  Future<void> _open([String? id]) async {
    await Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => NoteScreen(id: id)));
    if (mounted) await _load();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme, rows = _rows;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 24 + MediaQuery.paddingOf(context).bottom),
        children: [
          Row(children: [
            Expanded(
              child: PcSearch(
                  hint: 'Search your notes',
                  onAsk: (q) {
                    _q = q;
                    _load();
                  }),
            ),
            const SizedBox(width: 4),
            IconButton(tooltip: 'New note', padding: const EdgeInsets.all(4), onPressed: _open, icon: const RoundIcon(Icons.add_rounded)),
          ]),
          const SizedBox(height: 12),
          if (_error != null)
            Text(_error!, style: t.bodySmall?.copyWith(color: Tokens.redText))
          else if (rows == null)
            const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator()))
          else if (rows.isEmpty)
            Padding(padding: const EdgeInsets.all(16), child: Text(_q.isEmpty ? 'No notes on the PC yet.' : 'No note has these words.', style: t.bodySmall))
          else
            Card(
              clipBehavior: Clip.antiAlias,
              child: Column(children: [
                for (final (i, n) in rows.indexed) ...[if (i > 0) const Divider(), _row(n)],
              ]),
            ),
        ],
      ),
    );
  }

  Widget _row(Map<String, dynamic> n) {
    final todo = n['todo'] as Map?, snippet = '${n['snippet'] ?? ''}'.trim();
    return ListTile(
      title: Text(_titled(n['title']), maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text(
          [
            whenWords((n['updated_at'] as num?)?.toDouble() ?? 0),
            if (n['pinned'] == true) 'Pinned',
            if (todo != null) '${todo['done']} of ${todo['total']} done',
            if (snippet.isNotEmpty) snippet,
          ].join(' · '),
          maxLines: 2,
          overflow: TextOverflow.ellipsis),
      trailing: const Icon(Icons.chevron_right_rounded),
      onTap: () => _open('${n['id']}'),
    );
  }
}

String _titled(Object? title) => '${title ?? ''}'.trim().isEmpty ? 'Untitled' : '$title'.trim();

/// One note: read as the PC shows it; Edit turns it into its title and its text. [id] null: a new one.
class NoteScreen extends StatefulWidget {
  const NoteScreen({super.key, this.id});
  final String? id;
  @override
  State<NoteScreen> createState() => _NoteScreenState();
}

class _NoteScreenState extends State<NoteScreen> {
  final _title = TextEditingController(), _body = TextEditingController();
  Map<String, dynamic>? _note; // as the PC has it
  String? _error;
  late bool _editing = widget.id == null;
  bool _busy = false, _stale = false; // _stale: the PC's changed since; the words here wait for the owner's choice

  bool get _unsaved => _editing && (_title.text != '${_note?['title'] ?? ''}' || _body.text != '${_note?['body'] ?? ''}');

  @override
  void initState() {
    super.initState();
    if (widget.id != null) _load();
  }

  @override
  void dispose() {
    _title.dispose();
    _body.dispose();
    super.dispose();
  }

  void _show(Map<String, dynamic> n) => setState(() {
        _note = n;
        _title.text = '${n['title'] ?? ''}';
        _body.text = '${n['body'] ?? ''}';
        _editing = _stale = false;
        _error = null;
      });

  Future<void> _ask(Future<Map<String, dynamic>> Function(RemoteApi api) what) async {
    final api = context.read<Session>().api;
    if (api == null || _busy) return;
    setState(() => _busy = true);
    try {
      final n = await what(api);
      if (mounted) _show(n);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.reason;
          _stale = e.status == 409 && _note != null && _editing;
        });
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _load() => _ask((api) => api.note('${_note?['id'] ?? widget.id}'));

  Future<void> _save() => _ask((api) {
        final n = _note;
        return n == null
            ? api.newNote(_title.text.trim(), _body.text)
            : api.saveNote('${n['id']}', n['updated_at'] as num,
                title: _title.text == '${n['title'] ?? ''}' ? null : _title.text, body: _body.text == '${n['body'] ?? ''}' ? null : _body.text);
      });

  /// The words here as a note of their own; the PC's keeps what it has.
  Future<void> _keepMine() => _ask((api) => api.newNote('${_titled(_title.text)} (from the phone)', _body.text));

  /// true: these unsaved words may go.
  Future<bool> _mayLose() async =>
      !_unsaved ||
      await showDialog<bool>(
              context: context,
              builder: (c) => AlertDialog(
                    title: const Text('Let your words go?'),
                    content: const Text("What you wrote here isn't saved on the PC."),
                    actions: [
                      TextButton(onPressed: () => Navigator.pop(c, true), child: const Text('Let them go')),
                      FilledButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep writing')),
                    ],
                  )) ==
          true;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final n = _note, board = n?['board'] == true;
    return PopScope(
      canPop: !_unsaved,
      onPopInvokedWithResult: (gone, _) async {
        if (gone) return;
        final nav = Navigator.of(context);
        if (await _mayLose() && mounted) nav.pop();
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(widget.id == null && n == null ? 'New note' : 'Note'),
          actions: [
            if (_busy)
              const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)))
            else if (_editing)
              TextButton(onPressed: _unsaved && !_stale ? _save : null, child: const Text('Save'))
            else if (n != null && !board)
              TextButton(onPressed: () => setState(() => _editing = true), child: const Text('Edit')),
            const SizedBox(width: 8),
          ],
        ),
        body: ListView(
          padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 24 + MediaQuery.paddingOf(context).bottom),
          children: [
            if (_error != null) ...[
              Semantics(liveRegion: true, child: Text(_error!, style: t.bodySmall?.copyWith(color: Tokens.redText))),
              const SizedBox(height: 8),
              if (_stale)
                Wrap(spacing: 8, runSpacing: 8, children: [
                  OutlinedButton(
                      onPressed: () async {
                        if (await _mayLose() && mounted) await _load();
                      },
                      child: const Text("Show the PC's")),
                  FilledButton(onPressed: _keepMine, child: const Text('Keep mine as a new note')),
                ])
              else if (n == null && !_editing)
                Align(alignment: Alignment.centerLeft, child: OutlinedButton(onPressed: _load, child: const Text('Try again'))),
              const SizedBox(height: 12),
            ],
            if (_editing) ...[
              TextField(
                  controller: _title,
                  textCapitalization: TextCapitalization.sentences,
                  style: t.titleMedium,
                  decoration: const InputDecoration(hintText: 'Title'),
                  onChanged: (_) => setState(() {})),
              const SizedBox(height: 10),
              // ponytail: the note's own Markdown as plain text; the PC has the rich editor
              TextField(
                  controller: _body,
                  autofocus: widget.id == null,
                  minLines: 10,
                  maxLines: null,
                  textCapitalization: TextCapitalization.sentences,
                  decoration: const InputDecoration(hintText: 'Write here'),
                  onChanged: (_) => setState(() {})),
            ] else if (n != null) ...[
              Text(_titled(n['title']), style: t.titleLarge),
              const SizedBox(height: 4),
              Text(board ? 'A whiteboard: it is drawn on the PC.' : whenWords((n['updated_at'] as num?)?.toDouble() ?? 0), style: t.bodySmall),
              const SizedBox(height: 16),
              if ('${n['body'] ?? ''}'.trim().isEmpty)
                Text('Nothing written yet.', style: t.bodySmall)
              else
                SelectionArea(
                    child: MarkdownBody('${n['body']}'.replaceAllMapped(RegExp(r'^(\s*)[-*] \[([ xX])\] ', multiLine: true), (m) => '${m[1]}${m[2] == ' ' ? '☐' : '☑'} '))),
            ] else if (_busy)
              const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator())),
          ],
        ),
      ),
    );
  }
}
