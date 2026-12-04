// A new task from Home (2026-12-02; Coucou 0.9.1, MIT: LaunchSheet.kt): the project by a tap, who does it, and what. It is a typed prompt and
// nothing else: the whole sentence stands under the field, and Send sends exactly that, like any message of Chat's, with the same approvals.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/session.dart';
import '../theme.dart';

/// The sentence sent. Each form is proven with the PC's router (core/remote.py's self-check): it names the agent and the project.
String taskPrompt(String? project, bool claude, String words) => switch ((project, claude)) {
      (null, false) => words,
      (final p?, false) => 'In the project $p: $words',
      (null, true) => 'Ask Claude Code to do this: $words',
      (final p?, true) => 'Ask Claude Code to work on $p: $words',
    };

/// The sheet; true once its sentence was sent.
Future<bool> newTask(BuildContext context) async =>
    await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      sheetAnimationStyle: sheetRise,
      builder: (_) => const _NewTask(),
    ) ??
    false;

class _NewTask extends StatefulWidget {
  const _NewTask();
  @override
  State<_NewTask> createState() => _NewTaskState();
}

class _NewTaskState extends State<_NewTask> {
  static String _kept = ''; // half-written words outlive the sheet (a share or a shortcut closes it); sent or cancelled, they go
  final _words = TextEditingController(text: _kept);
  List<String> _projects = const []; // none (also from a PC not updated yet): no project to choose
  String? _project;
  bool _claude = false;

  @override
  void initState() {
    super.initState();
    context.read<Session>().api?.projects().then((p) {
      if (mounted) setState(() => _projects = p);
    }, onError: (_) {});
  }

  @override
  void dispose() {
    _kept = _words.text;
    _words.dispose();
    super.dispose();
  }

  Widget _pick(String label, bool on, VoidCallback choose) => ChoiceChip(
        label: Text(label),
        selected: on,
        showCheckmark: false,
        selectedColor: Tokens.primary,
        labelStyle: Theme.of(context).textTheme.labelSmall?.copyWith(color: on ? Tokens.onPrimary : Tokens.text),
        onSelected: (_) => setState(choose),
      );

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final s = context.watch<Session>();
    final tools = s.home?.tools;
    final words = _words.text.trim();
    final sentence = taskPrompt(_project, _claude, words);
    Widget head(String w) => Padding(padding: const EdgeInsets.only(top: 16, bottom: 4), child: Text(w, style: t.labelSmall));
    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(20, 0, 20, 20 + MediaQuery.viewInsetsOf(context).bottom + MediaQuery.paddingOf(context).bottom),
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('New task', style: t.titleLarge),
        if (_projects.isNotEmpty) ...[
          head('Project'),
          Wrap(spacing: 8, children: [
            _pick('No project', _project == null, () => _project = null),
            for (final p in _projects) _pick(p, _project == p, () => _project = p),
          ]),
        ],
        if (tools == null || tools.any((x) => x.name == 'Claude Code')) ...[
          head('Who'),
          Wrap(spacing: 8, children: [
            _pick('Monday chooses', !_claude, () => _claude = false),
            _pick('Claude Code', _claude, () => _claude = true),
          ]),
        ],
        const SizedBox(height: 16),
        TextField(
          controller: _words,
          minLines: 2,
          maxLines: 6,
          textCapitalization: TextCapitalization.sentences,
          onChanged: (_) => setState(() {}),
          decoration: const InputDecoration(hintText: 'What should be done?'),
        ),
        if (words.isNotEmpty) ...[head('Will be sent'), Text(sentence, style: t.bodyMedium)],
        const SizedBox(height: 16),
        Row(children: [
          Expanded(child: OutlinedButton(
                  onPressed: () {
                    _words.clear();
                    Navigator.pop(context);
                  },
                  child: const Text('Cancel'))),
          const SizedBox(width: 10),
          Expanded(
            child: FilledButton(
              onPressed: words.isEmpty || !s.online
                  ? null
                  : () {
                      s.send(sentence); // (what the PC says to it, Chat shows)
                      _words.clear();
                      Navigator.pop(context, true);
                    },
              child: const Text('Send'),
            ),
          ),
        ]),
      ]),
    );
  }
}
