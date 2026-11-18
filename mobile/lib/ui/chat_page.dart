// The PC's conversation, the same rows Monday's window shows, newest at the bottom; the composer sends to the PC. A reply streams
// as the PC streams it; a task made by a prompt shows its card under that prompt; a send the PC never received says so and
// goes when the PC is back.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'task_card.dart';

class ChatPage extends StatefulWidget {
  const ChatPage({super.key});
  @override
  State<ChatPage> createState() => _ChatPageState();
}

class _ChatPageState extends State<ChatPage> {
  final _text = TextEditingController();
  final _scroll = ScrollController();
  bool _loadingOlder = false;
  bool _noOlder = false;
  int _lastCount = 0;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_onScroll);
  }

  @override
  void dispose() {
    _text.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _onScroll() {
    // Reverse list: the "top" of the thread is maxScrollExtent. Near it, load the page before.
    if (_loadingOlder || _noOlder) return;
    if (_scroll.position.pixels > _scroll.position.maxScrollExtent - 200) {
      _older();
    }
  }

  Future<void> _older() async {
    setState(() => _loadingOlder = true);
    final more = await context.read<Session>().loadOlder();
    if (!mounted) return;
    setState(() {
      _loadingOlder = false;
      _noOlder = !more;
    });
  }

  Future<void> _send() async {
    final t = _text.text;
    if (t.trim().isEmpty) return;
    _text.clear();
    await context.read<Session>().send(t);
    if (_scroll.hasClients) {
      _scroll.animateTo(0,
          duration: const Duration(milliseconds: 240),
          curve: Curves.easeOutCubic);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final msgs = s.messages;
    // A task's card once, under the first row that carries its id (its title row); its reply names the task again, without the card.
    final firstCard = <String, int>{};
    for (final m in msgs) {
      if (m.taskId != null) firstCard.putIfAbsent(m.taskId!, () => m.id);
    }
    if (msgs.length != _lastCount) {
      _lastCount = msgs.length;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_scroll.hasClients && _scroll.position.pixels < 120) {
          _scroll.jumpTo(0);
        }
      });
    }
    return Column(
      children: [
        _ChatModelBar(session: s),
        Expanded(
          child: msgs.isEmpty
              ? _Empty(session: s)
              : ListView.builder(
                  controller: _scroll,
                  reverse: true,
                  padding: const EdgeInsets.fromLTRB(
                      Tokens.gutter, 12, Tokens.gutter, 12),
                  itemCount: msgs.length + 1,
                  itemBuilder: (context, i) {
                    if (i == msgs.length) {
                      return _loadingOlder
                          ? const Padding(
                              padding: EdgeInsets.all(12),
                              child: Center(
                                  child: SizedBox(
                                      width: 18,
                                      height: 18,
                                      child: CircularProgressIndicator(
                                          strokeWidth: 2))))
                          : const SizedBox(height: 8);
                    }
                    final m = msgs[msgs.length - 1 - i];
                    return _Row(
                        message: m,
                        session: s,
                        showCard:
                            m.taskId != null && firstCard[m.taskId!] == m.id);
                  },
                ),
        ),
        _Composer(controller: _text, onSend: _send, enabled: s.paired),
      ],
    );
  }
}

class _ChatModelBar extends StatelessWidget {
  const _ChatModelBar({required this.session});
  final Session session;

  @override
  Widget build(BuildContext context) {
    final registry = session.modelRegistry;
    ChatModel? selected;
    ChatModel? effective;
    for (final model in registry?.models ?? const <ChatModel>[]) {
      if (model.id == registry?.selected) selected = model;
      if (model.id == registry?.effectiveId) effective = model;
    }
    final selectedName = selected?.name ??
        (registry?.selected == 'auto'
            ? 'Automatic'
            : registry?.selected ?? 'Chat model');
    final effectiveName = effective?.name ?? registry?.effective;
    final offline = registry?.internet == 'offline';
    final checking = registry?.models
            .any((model) => model.detail.toLowerCase().contains('checking')) ==
        true;
    final status = registry == null
        ? (session.modelsLoading
            ? 'Checking available models…'
            : session.modelsError ?? 'Model list not loaded')
        : registry.selected == 'auto'
            ? '${offline ? 'Offline · ' : 'Automatic · '}${effectiveName != null ? 'using $effectiveName' : checking ? 'checking available models' : 'no model available'}'
            : effective != null && effective.id != registry.selected
                ? 'Using ${effective.name} as fallback${offline ? ' · offline' : ''}'
                : (selected?.detail ?? (offline ? 'Offline' : 'Current model'));
    final canOpen = session.state == Connection.connected &&
        session.hello?.canControl == true &&
        !session.modelSelectionBusy;
    final t = Theme.of(context).textTheme;
    return Material(
      color: Tokens.rail,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(Tokens.gutter, 4, 8, 4),
            child: Row(
              children: [
                const Icon(Icons.psychology_outlined,
                    size: 20, color: Tokens.orange),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(selectedName,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: t.labelLarge),
                      Text(status,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: t.bodySmall),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: canOpen
                      ? 'Choose chat model'
                      : 'Chat model details; this phone cannot change it',
                  onPressed: session.state == Connection.connected
                      ? () => _openPicker(context)
                      : null,
                  icon: session.modelSelectionBusy || session.modelsLoading
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.expand_more),
                ),
              ],
            ),
          ),
          Container(height: 1, color: Tokens.panelEdge),
        ],
      ),
    );
  }

  Future<void> _openPicker(BuildContext context) async {
    unawaited(session.refreshModels());
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Tokens.card,
      shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(top: Radius.circular(18))),
      builder: (sheetContext) => SafeArea(
        child: Consumer<Session>(
          builder: (context, s, _) {
            final registry = s.modelRegistry;
            final canSelect = s.online &&
                s.hello?.canControl == true &&
                !s.modelSelectionBusy;
            final models = registry?.models ?? const <ChatModel>[];
            return ConstrainedBox(
              constraints: BoxConstraints(
                  maxHeight: MediaQuery.sizeOf(context).height * 0.72),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(
                        Tokens.gutter, 18, Tokens.gutter, 8),
                    child: Row(
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text('Chat model',
                                  style:
                                      Theme.of(context).textTheme.titleMedium),
                              Text(
                                registry == null
                                    ? (s.modelsError ??
                                        (s.modelsLoading
                                            ? 'Loading models from the PC…'
                                            : 'No model list available'))
                                    : '${registry.internet == 'offline' ? 'Offline' : 'Online'} · ${registry.models.length} options from Monday Core',
                                style: Theme.of(context).textTheme.bodySmall,
                              ),
                            ],
                          ),
                        ),
                        if (s.modelsLoading)
                          const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(strokeWidth: 2)),
                        IconButton(
                            tooltip: 'Refresh models',
                            onPressed: s.online ? s.refreshModels : null,
                            icon: const Icon(Icons.refresh)),
                      ],
                    ),
                  ),
                  if (models.isEmpty && !s.modelsLoading)
                    Padding(
                      padding: const EdgeInsets.all(Tokens.gutter),
                      child: Text(
                          s.modelsError ??
                              'Monday Core has not reported any chat models.',
                          style: Theme.of(context).textTheme.bodyMedium),
                    )
                  else
                    Flexible(
                      child: ListView.builder(
                        shrinkWrap: true,
                        itemCount: models.length,
                        itemBuilder: (context, index) {
                          final model = models[index];
                          final enabled = canSelect && model.available;
                          final detail = model.available
                              ? '${model.providerLabel} · ${model.where == 'local' ? 'This PC' : model.where == 'auto' ? 'Automatic' : 'Cloud'} · ${model.detail}'
                              : '${model.providerLabel} · ${model.detail.isEmpty ? 'Unavailable' : model.detail}';
                          return ListTile(
                            enabled: enabled,
                            leading: Icon(
                                model.selected
                                    ? Icons.radio_button_checked
                                    : Icons.radio_button_unchecked,
                                color: model.selected
                                    ? Tokens.orange
                                    : Tokens.textOff),
                            title: Text(model.name,
                                maxLines: 1, overflow: TextOverflow.ellipsis),
                            subtitle: Text(detail,
                                maxLines: 2, overflow: TextOverflow.ellipsis),
                            onTap: enabled
                                ? () async {
                                    Navigator.of(sheetContext).pop();
                                    final message =
                                        await s.selectModel(model.id);
                                    if (message != null && context.mounted) {
                                      ScaffoldMessenger.of(context)
                                          .showSnackBar(
                                              SnackBar(content: Text(message)));
                                    }
                                  }
                                : null,
                          );
                        },
                      ),
                    ),
                ],
              ),
            );
          },
        ),
      ),
    );
  }
}

class _Row extends StatelessWidget {
  const _Row(
      {required this.message, required this.session, this.showCard = true});
  final Message message;
  final Session session;
  final bool showCard;

  @override
  Widget build(BuildContext context) {
    final m = message;
    final mine = m.role == 'user';
    final err = m.id < 0 ? session.pendingError(m.id) : null;
    final task = showCard && m.taskId != null ? session.tasks[m.taskId!] : null;
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment:
            mine ? CrossAxisAlignment.end : CrossAxisAlignment.start,
        children: [
          ConstrainedBox(
            constraints: BoxConstraints(
                maxWidth: MediaQuery.sizeOf(context).width * 0.84),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: mine ? Tokens.chip : Tokens.card,
                borderRadius: BorderRadius.only(
                  topLeft: const Radius.circular(Tokens.radiusCard),
                  topRight: const Radius.circular(Tokens.radiusCard),
                  bottomLeft: Radius.circular(mine ? Tokens.radiusCard : 4),
                  bottomRight: Radius.circular(mine ? 4 : Tokens.radiusCard),
                ),
                border: Border.all(color: mine ? Tokens.chipEdge : Tokens.edge),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (m.role == 'system')
                    Text('MONDAY · SYSTEM', style: t.labelSmall),
                  SelectableText.rich(markdownSpan(
                      m.text.isEmpty && m.streaming ? '…' : m.text,
                      t.bodyMedium)),
                  if (m.streaming)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                        const SizedBox(
                            width: 10,
                            height: 10,
                            child: CircularProgressIndicator(strokeWidth: 1.5)),
                        const SizedBox(width: 6),
                        Text('streaming', style: t.bodySmall),
                      ]),
                    ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 3),
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (err != null) ...[
                const Icon(Icons.schedule, size: 12, color: Tokens.amber),
                const SizedBox(width: 4),
                Flexible(
                    child: Text(err,
                        style: t.bodySmall?.copyWith(color: Tokens.amber))),
              ] else ...[
                Text(whenWords(m.ts), style: t.bodySmall),
                if (!mine && m.model != null)
                  Text(' · ${m.model}', style: t.bodySmall),
                if (mine && m.source.startsWith('phone'))
                  Text(' · from this phone', style: t.bodySmall),
              ],
            ],
          ),
          if (task != null)
            Padding(
                padding: const EdgeInsets.only(top: 8),
                child: TaskCard(task: task, compact: true)),
        ],
      ),
    );
  }
}

/// A row's time: 14:05 today, 31/10 14:05 before (the Prompts page says it the same way).
String whenWords(double ts) {
  if (ts <= 0) return '';
  final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
  final now = DateTime.now();
  final hm =
      '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}';
  if (d.year == now.year && d.month == now.month && d.day == now.day) return hm;
  return '${d.day}/${d.month} $hm';
}

/// The PC's replies are Markdown, as its window renders them: **bold**, `code` and fenced code as such, headings as bold lines, list
/// items with a bullet, the markers never shown (2026-10-31, on the owner's phone: "**“Install unknown apps”**" came through raw).
TextSpan markdownSpan(String text, TextStyle? base) {
  final lines = text
      .replaceAllMapped(
          RegExp(r'^(\s*)[-*] ', multiLine: true), (m) => '${m[1]}• ')
      .replaceAllMapped(
          RegExp(r'^#{1,6}\s+(.+)$', multiLine: true), (m) => '**${m[1]}**');
  const mono = TextStyle(
      fontFamily: 'monospace', fontSize: 13.5, backgroundColor: Tokens.chip);
  final spans = <TextSpan>[];
  var at = 0;
  for (final m in RegExp(r'```[\w-]*\n?([\s\S]*?)```|\*\*(.+?)\*\*|`([^`\n]+)`')
      .allMatches(lines)) {
    if (m.start > at) spans.add(TextSpan(text: lines.substring(at, m.start)));
    spans.add(m[1] != null
        ? TextSpan(text: m[1]!.trimRight(), style: mono)
        : m[2] != null
            ? TextSpan(
                text: m[2], style: const TextStyle(fontWeight: FontWeight.w700))
            : TextSpan(text: m[3], style: mono));
    at = m.end;
  }
  if (at < lines.length) spans.add(TextSpan(text: lines.substring(at)));
  return TextSpan(style: base, children: spans);
}

class _Composer extends StatelessWidget {
  const _Composer(
      {required this.controller, required this.onSend, required this.enabled});
  final TextEditingController controller;
  final VoidCallback onSend;
  final bool enabled;
  @override
  Widget build(BuildContext context) {
    return Material(
      color: Tokens.rail,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(Tokens.gutter, 8, 8, 8),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Expanded(
                child: TextField(
                  controller: controller,
                  enabled: enabled,
                  minLines: 1,
                  maxLines: 5,
                  textInputAction: TextInputAction.send,
                  textCapitalization: TextCapitalization.sentences,
                  onSubmitted: (_) => onSend(),
                  decoration: const InputDecoration(
                      hintText:
                          'Tell Monday what to do'), // (one line at a large font, 2026-10-31)
                ),
              ),
              const SizedBox(width: 6),
              IconButton.filled(
                tooltip: 'Send to the PC',
                onPressed: enabled ? onSend : null,
                style: IconButton.styleFrom(
                    backgroundColor: Tokens.orange,
                    foregroundColor: Tokens.onOrange,
                    minimumSize: const Size(44, 44)),
                icon: const Icon(Icons.arrow_upward),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty({required this.session});
  final Session session;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final online = session.online;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
                online
                    ? Icons.desktop_windows_outlined
                    : Icons.desktop_access_disabled_outlined,
                size: 40,
                color: Tokens.textOff),
            const SizedBox(height: 14),
            Text(online ? 'Nothing said yet' : 'No conversation loaded',
                style: t.titleMedium),
            const SizedBox(height: 6),
            Text(
              online
                  ? 'What you send here runs on ${session.creds?.pc.name ?? 'the PC'}, and the PC\'s replies show up here.'
                  : 'The thread loads when the PC answers.',
              textAlign: TextAlign.center,
              style: t.bodySmall,
            ),
          ],
        ),
      ),
    );
  }
}
