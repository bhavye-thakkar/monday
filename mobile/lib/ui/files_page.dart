// The PC's files on the phone (2026-11-30, the owner: "if we want we can download it too from our phone"): where to start (what Monday
// made first, then the owner's own folders and the PC's drives), a folder's folders and files, and a tap on a file keeps it in the phone's
// Downloads/Monday. Read only; the PC never lists or sends a secret (core/remote.py readable).
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/device.dart';
import '../core/session.dart';
import '../theme.dart';

class FilesPage extends StatefulWidget {
  const FilesPage({super.key, this.path, this.title});
  final String? path; // null: where to start
  final String? title;
  @override
  State<FilesPage> createState() => _FilesPageState();
}

class _FilesPageState extends State<FilesPage> {
  Map<String, dynamic>? _data;
  String? _error, _busy; // _busy: the file being downloaded
  double? _progress;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final api = context.read<Session>().api;
    if (api == null) return setState(() => _error = 'Not connected to the PC.');
    try {
      final d = await api.files(widget.path);
      if (mounted) {
        setState(() {
          _data = d;
          _error = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.reason);
    }
  }

  Future<void> _download(Map<String, dynamic> e) async {
    final api = context.read<Session>().api;
    final name = e['name'] as String;
    if (api == null || _busy != null) return;
    setState(() {
      _busy = name;
      _progress = 0;
    });
    try {
      final tmp = File('${await Device.cacheDir()}/$name');
      await api.download(e['path'] as String, tmp, progress: (got, total) {
        if (mounted && total != null && total > 0) setState(() => _progress = got / total);
      });
      final mime = mimeOf(name);
      final uri = await Device.save(tmp.path, name, mime);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('Saved to Downloads/Monday: $name'),
        action: SnackBarAction(label: 'Open', onPressed: () => Device.open(uri, mime).catchError((_) {})),
      ));
    } on ApiException catch (err) {
      _say(err.reason);
    } catch (err) {
      _say('Not saved: $err');
    } finally {
      if (mounted) {
        setState(() {
          _busy = null;
          _progress = null;
        });
      }
    }
  }

  void _say(String words) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(words)));
  }

  void _open(String path, String title) =>
      Navigator.of(context).push(MaterialPageRoute(builder: (_) => FilesPage(path: path, title: title)));

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final d = _data;
    final List<Widget> rows;
    if (_error != null) {
      rows = [Padding(padding: const EdgeInsets.all(Tokens.gutter), child: Text(_error!, style: t.bodySmall?.copyWith(color: Tokens.redText)))];
    } else if (d == null) {
      rows = [const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator()))];
    } else if (d['roots'] != null) {
      rows = [
        for (final (i, r) in (d['roots'] as List).cast<Map<String, dynamic>>().indexed) ...[
          if (i > 0) const Divider(),
          ListTile(
            leading: Icon(r['name'] == "Monday's files" ? Icons.auto_awesome_outlined : Icons.folder_outlined),
            title: Text(r['name'] as String),
            subtitle: Text(r['path'] as String, maxLines: 1, overflow: TextOverflow.ellipsis),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: () => _open(r['path'] as String, r['name'] as String),
          ),
        ],
      ];
    } else {
      final entries = (d['entries'] as List).cast<Map<String, dynamic>>();
      rows = [
        if (entries.isEmpty) Padding(padding: const EdgeInsets.all(Tokens.gutter), child: Text('Nothing here the phone can have.', style: t.bodySmall)),
        for (final (i, e) in entries.indexed) ...[
          if (i > 0) const Divider(),
          ListTile(
            leading: Icon(e['dir'] == true ? Icons.folder_outlined : Icons.insert_drive_file_outlined),
            title: Text(e['name'] as String, maxLines: 2, overflow: TextOverflow.ellipsis),
            subtitle: e['dir'] == true ? null : Text(_size((e['size'] as num?)?.toInt() ?? 0)),
            trailing: e['dir'] == true
                ? const Icon(Icons.chevron_right_rounded)
                : _busy == e['name']
                    ? SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2.5, value: _progress))
                    : const Icon(Icons.download_outlined),
            onTap: e['dir'] == true ? () => _open(e['path'] as String, e['name'] as String) : () => _download(e),
          ),
        ],
        if (((d['more'] as num?) ?? 0) > 0)
          Padding(padding: const EdgeInsets.all(Tokens.gutter), child: Text('And ${d['more']} more not shown.', style: t.bodySmall)),
      ];
    }
    return Scaffold(
      appBar: AppBar(title: Text(widget.title ?? 'Files on the PC')),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 24 + MediaQuery.paddingOf(context).bottom),
          children: [Card(clipBehavior: Clip.antiAlias, child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: rows))],
        ),
      ),
    );
  }
}

String _size(int b) => b < 1024
    ? '$b B'
    : b < 1048576
        ? '${(b / 1024).toStringAsFixed(0)} KB'
        : '${(b / 1048576).toStringAsFixed(1)} MB';
