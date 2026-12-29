// The PC's conversation, the same rows Monday's window shows, newest at the bottom; the composer sends to the PC. A reply streams
// as the PC streams it; a task made by a prompt shows its card under that prompt; a send the PC never received says so and
// goes when the PC is back.
import 'dart:async';
import 'dart:io' show File;
import 'dart:math' as math;

import 'package:flutter/gestures.dart' show TapGestureRecognizer;
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart' show ApiException;
import '../core/device.dart';
import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'pet.dart';
import 'quick_replies.dart';
import 'talk.dart';
import 'task_card.dart';

class ChatPage extends StatefulWidget {
  const ChatPage({super.key});
  @override
  State<ChatPage> createState() => _ChatPageState();
}

class _ChatPageState extends State<ChatPage> {
  final _text = TextEditingController();
  final _scroll = ScrollController();
  final _focus = FocusNode();
  late final _talk = Talk(read: _readSound, onWords: _heard);
  static bool _toldReader = false; // who reads the recordings is said once
  bool _loadingOlder = false;
  bool _noOlder = false;
  int _lastCount = 0;
  Set<int> _ids = {}; // the rows of the last build
  int? _rising; // the row that just came: it rises into place

  /// One new row at the end and none gone: it rises. The first load, older pages, and a row standing for another (a sent prompt's real id, a
  /// streamed reply's stored one) are simply there.
  void _arrived(List<Message> msgs) {
    final ids = {for (final m in msgs) m.id};
    final fresh = ids.difference(_ids);
    if (fresh.isEmpty && ids.length == _ids.length) return;
    _rising = _ids.isNotEmpty &&
            fresh.length == 1 &&
            fresh.single == msgs.last.id &&
            _ids.difference(ids).isEmpty
        ? fresh.single
        : null;
    _ids = ids;
  }

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_onScroll);
    sharedDraft.addListener(_takeDraft);
    WidgetsBinding.instance.addPostFrameCallback((_) => _takeDraft());
  }

  /// Words shared to Monday go into the box, after what is typed there. The owner reads them and sends them, or not.
  void _takeDraft() {
    final draft = sharedDraft.value;
    if (draft == null || !mounted) return;
    sharedDraft.value = null;
    addWords(_text, draft);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _focus.requestFocus(); // (the Shell shows Chat in this frame)
    });
    final room = MediaQuery.sizeOf(context).height - MediaQuery.viewInsetsOf(context).bottom;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        margin: EdgeInsets.fromLTRB(16, 0, 16, room > 630 ? 210 : room / 3), // (above the box it speaks of: over it, it hid the words that had just come)
        content: const Text('Shared text is in the box. Nothing is sent yet.')));
  }

  @override
  void dispose() {
    sharedDraft.removeListener(_takeDraft);
    _talk.dispose();
    _focus.dispose();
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

  int? _editing; // the owner's message being edited: sent as a new version of it (2026-12-18)

  void _edit(Message m) {
    setState(() => _editing = m.id);
    _text.text = m.text;
    _text.selection = TextSelection.collapsed(offset: m.text.length);
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(m.id == context.read<Session>().lastOwnId
            ? 'Editing your last message: Send makes it a new version.'
            : 'Editing this message: Send makes it a new version, and what came after it goes with the old one.')));
  }

  Future<Heard> _readSound(File sound) async {
    final api = context.read<Session>().api;
    if (api == null) throw const ApiException(0, 'Not connected to the PC.');
    return api.voice(sound.readAsBytesSync()); // (240 KB a minute)
  }

  /// What the PC heard: sent at once when the owner ended the recording with the box empty; else it waits in the box, after what is there.
  void _heard(Heard h, {required bool byOwner}) {
    if (!mounted) return;
    final go = byOwner && _editing == null && _text.text.trim().isEmpty;
    go ? _text.text = h.text : addWords(_text, h.text);
    if (go) unawaited(_send());
    final by = h.note ?? (_toldReader ? null : h.reader.contains('google') ? 'Read by Google\'s recognizer through your PC.' : 'Read on your PC.');
    _toldReader = true;
    final say = [if (!go) 'Your words are in the box. Nothing is sent yet.', if (by != null) by].join(' ');
    if (say.isNotEmpty) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(say)));
  }

  Future<void> _send() async {
    final t = _text.text;
    if (t.trim().isEmpty) return;
    _text.clear();
    HapticFeedback.mediumImpact();
    final s = context.read<Session>();
    final editOf = _editing;
    setState(() => _editing = null);
    await s.send(t, editOf: editOf);
    final p = s.pending.lastOrNull;
    if (p?.text == t.trim() && p?.error != null) HapticFeedback.heavyImpact();
    if (_scroll.hasClients) {
      _scroll.animateTo(0,
          duration: const Duration(milliseconds: 240),
          curve: Curves.easeOutCubic);
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final msgs = s.shown; // (an edited message: its newest version only, 2026-12-18)
    _arrived(msgs);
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
    return LayoutBuilder(
        builder: (context, box) =>
            _page(context, box.maxHeight, s, msgs, firstCard));
  }

  Widget _page(BuildContext context, double height, Session s,
      List<Message> msgs, Map<String, int> firstCard) {
    // With little room (an open keyboard under a waiting request) the message box shows fewer of its lines: Send stays in sight.
    final spare = (height - chatLeast(context)) / _line(context);
    // the chips only where the box's five lines and two of the thread have their room beside them
    final quick = s.paired && spare >= 6 + 48 / _line(context);
    return Column(
      children: [
        Expanded(
          child: msgs.isEmpty
              ? _Empty(session: s)
              : Stack(
                  children: [
                    ListView.builder(
                      controller: _scroll,
                      reverse: true,
                      padding: const EdgeInsets.fromLTRB(
                          Tokens.gutter, 12, Tokens.gutter, 16),
                      itemCount: msgs.length + 1,
                      findChildIndexCallback: (k) {
                        final i = msgs.indexWhere((m) => ValueKey(m.id) == k);
                        return i < 0 ? null : msgs.length - 1 - i;
                      },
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
                        return _Rise(
                          key: ValueKey(m.id),
                          on: m.id == _rising,
                          mine: m.role == 'user',
                          done: () => _rising = null,
                          child: _Row(
                              message: m,
                              session: s,
                              onEdit: _edit,
                              showCard: m.taskId != null &&
                                  firstCard[m.taskId!] == m.id),
                        );
                      },
                    ),
                    // the page fades out above the message box: no bar, no line
                    Positioned(
                      left: 0,
                      right: 0,
                      bottom: 0,
                      height: 24,
                      child: IgnorePointer(
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            gradient: LinearGradient(
                              begin: Alignment.topCenter,
                              end: Alignment.bottomCenter,
                              colors: [Tokens.railGone, Tokens.rail],
                            ),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
        ),
        if (height >= chatLeast(context)) _ChatModelPill(session: s),
        // a question of Monday's that nothing was said after: its answers, in the quick replies' place
        if (s.paired && s.pending.isEmpty && (msgs.lastOrNull?.options.isNotEmpty ?? false))
          AnswerChips(options: msgs.last.options, onPick: (o) => unawaited(s.send(o)))
        else if (quick)
          QuickReplies(box: _text, focus: _focus),
        _Composer(
            controller: _text,
            focus: _focus,
            onSend: _send,
            enabled: s.paired,
            talk: Device.android && _editing == null ? _talk : null, // (recording is written for Android only)
            whyNot: !s.online
                ? 'The PC isn\'t connected now.'
                : s.hello?.canControl != true
                    ? 'Sending prompts from this phone is switched off on the PC.'
                    : null,
            lines: 1 + spare.floor().clamp(0, 4)),
      ],
    );
  }
}

/// The least height Chat works in: the model pill and a message box of one line; [bare]: the box alone.
double chatLeast(BuildContext context, {bool bare = false}) =>
    (bare
        ? 42
        : 46 +
            math.max(
                48, 2 * MediaQuery.textScalerOf(context).scale(18).ceil())) +
    _line(context) +
    math.max(MediaQuery.paddingOf(context).bottom, 8);

double _line(BuildContext context) =>
    MediaQuery.textScalerOf(context).scale(22).ceilToDouble();

/// A row that just came rises from its speaker's corner (Coucou 0.9.1, MIT: ChatView.swift); every other one is simply there.
class _Rise extends StatelessWidget {
  const _Rise(
      {super.key,
      required this.on,
      required this.mine,
      required this.done,
      required this.child});
  final bool on;
  final bool mine;
  final VoidCallback done; // it doesn't rise again when scrolled back to
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final from = on && !MediaQuery.disableAnimationsOf(context) ? 0.0 : 1.0;
    return TweenAnimationBuilder<double>(
      tween: Tween(begin: from, end: 1),
      duration: const Duration(milliseconds: 550),
      curve: const SpringCurve(130.5, 0.88, 0.55),
      onEnd: done,
      builder: (_, v, child) => Opacity(
        opacity: v.clamp(0, 1),
        child: Transform.translate(
          offset: Offset(0, 24 * (1 - v)),
          child: Transform.scale(
            scale: 0.9 + 0.1 * v,
            alignment: mine ? Alignment.bottomRight : Alignment.bottomLeft,
            child: child,
          ),
        ),
      ),
      child: child,
    );
  }
}

/// The chat model as a pill above the message box, and beside it what really answers now: Automatic, a fallback, offline.
class _ChatModelPill extends StatelessWidget {
  const _ChatModelPill({required this.session});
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
    final open = session.state == Connection.connected;
    return Padding(
      padding: const EdgeInsets.fromLTRB(Tokens.gutter, 4, Tokens.gutter, 0),
      child: Row(
        children: [
          Tooltip(
            message: canOpen
                ? 'Choose chat model'
                : 'Chat model details; this phone cannot change it',
            child: Semantics(
              button: true,
              child: Pressable(
                enabled: open,
                child: Material(
                  color: Tokens.chip,
                  shape: const StadiumBorder(),
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: open ? () => _openPicker(context) : null,
                    child: Container(
                      constraints: BoxConstraints(
                          minHeight: 48,
                          maxWidth: MediaQuery.sizeOf(context).width * 0.5),
                      padding: const EdgeInsets.symmetric(horizontal: 14),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Flexible(
                            child: Text('Model: $selectedName',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: t.labelSmall
                                    ?.copyWith(color: Tokens.text)),
                          ),
                          const SizedBox(width: 6),
                          session.modelSelectionBusy || session.modelsLoading
                              ? const SizedBox(
                                  width: 16,
                                  height: 16,
                                  child: CircularProgressIndicator(
                                      strokeWidth: 2))
                              : Icon(Icons.expand_more_rounded,
                                  size: 16, color: Tokens.textMuted),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(status,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: t.bodySmall),
          ),
          if (session.online && session.hello?.canControl == true)
            IconButton(
              tooltip: 'New chat',
              onPressed: () async {
                final err = await session.newChat();
                if (err != null && context.mounted) {
                  ScaffoldMessenger.of(context)
                      .showSnackBar(SnackBar(content: Text(err)));
                }
              },
              icon: const Icon(Icons.add_comment_outlined, size: 22),
            ),
        ],
      ),
    );
  }

  Future<void> _openPicker(BuildContext context) async {
    unawaited(session.refreshModels());
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      sheetAnimationStyle: sheetRise,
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
                        Tokens.gutter, 0, 8, 8),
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
                            icon: const Icon(Icons.refresh_rounded)),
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
                                    ? Tokens.text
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

const _reactions = ['👍', '❤️', '😂', '🎉', '🤔', '👎']; // (Monday.REACTIONS)

class _Row extends StatelessWidget {
  const _Row(
      {required this.message, required this.session, this.onEdit, this.showCard = true});
  final Message message;
  final Session session;
  final void Function(Message)? onEdit;
  final bool showCard;

  void _say(BuildContext context, String? words) {
    if (words != null && context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(words)));
    }
  }

  Future<void> _react(BuildContext context) async {
    final e = await showModalBottomSheet<String>(
        context: context,
        builder: (c) => SafeArea(
            child: Padding(
                padding: const EdgeInsets.all(16),
                child: Wrap(spacing: 8, alignment: WrapAlignment.center, children: [
                  for (final r in _reactions)
                    TextButton(
                        onPressed: () => Navigator.pop(c, r),
                        child: Text(r, style: const TextStyle(fontSize: 26))),
                ]))));
    if (e == null) return;
    final words = await session.react(message.id, e);
    if (context.mounted) _say(context, words);
  }

  Future<void> _own(BuildContext context) async {
    final m = message;
    final pick = await showModalBottomSheet<String>(
        context: context,
        builder: (c) => SafeArea(
                child: Column(mainAxisSize: MainAxisSize.min, children: [
              if (m.id > 0 && onEdit != null)
                ListTile(
                    leading: const Icon(Icons.edit_outlined),
                    title: const Text('Edit'),
                    onTap: () => Navigator.pop(c, 'edit')),
              ListTile(
                  leading: const Icon(Icons.copy_rounded),
                  title: const Text('Copy'),
                  onTap: () => Navigator.pop(c, 'copy')),
              ListTile(
                  leading: const Icon(Icons.add_reaction_outlined),
                  title: const Text('React'),
                  onTap: () => Navigator.pop(c, 'react')),
            ])));
    if (!context.mounted) return;
    if (pick == 'edit') onEdit!(m);
    if (pick == 'copy') Clipboard.setData(ClipboardData(text: m.text));
    if (pick == 'react') await _react(context);
  }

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
          if (m.role == 'system')
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: Text('Monday · system', style: t.labelSmall),
            ),
          if (!mine && m.bot != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: Text(m.bot!, style: t.labelLarge),
            ),
          if (m.text.isEmpty && m.streaming)
            const WaitingDots()
          else if (mine)
            GestureDetector(
                onLongPress: m.id > 0 ? () => _own(context) : null,
                child: OwnWords(child: MarkdownBody(m.text)))
          else
            SelectionArea(child: Writing(m.text, going: m.streaming)),
          for (final f in m.files) ChatFile(f, key: ValueKey(f.path)),
          const SizedBox(height: 4),
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (err != null) ...[
                Icon(Icons.schedule, size: 12, color: Tokens.amber),
                const SizedBox(width: 4),
                Flexible(
                    child: Text(err,
                        style: t.labelSmall?.copyWith(
                            color: Tokens.amber, fontWeight: FontWeight.w400))),
              ] else ...[
                Flexible(
                  child: Text(
                      '${whenWords(m.ts)}${!mine && m.model != null ? ' · ${m.model}' : ''}${mine && m.source.startsWith('phone') ? ' · from this phone' : ''}${mine && m.editOf != null ? ' · edited' : ''}${m.reactions.isNotEmpty ? '  ${m.reactions.join(' ')}' : ''}',
                      style: t.labelSmall
                          ?.copyWith(fontWeight: FontWeight.w400)),
                ),
              ],
              if (m.role == 'assistant' && !m.streaming && m.text.isNotEmpty) ...[
                const SizedBox(width: 4),
                _small(Icons.copy_rounded, 'Copy', () {
                  Clipboard.setData(ClipboardData(text: m.text));
                  HapticFeedback.selectionClick();
                  ScaffoldMessenger.of(context)
                      .showSnackBar(const SnackBar(content: Text('Copied')));
                }),
                if (Device.android)
                  _small(Icons.ios_share_rounded, 'Share', () async {
                    final say = await Device.share(m.text);
                    if (say != null && context.mounted) {
                      ScaffoldMessenger.of(context)
                          .showSnackBar(SnackBar(content: Text(say)));
                    }
                  }),
                if (Device.android)
                  _small(Icons.volume_up_rounded, 'Read aloud, or stop',
                      () async {
                    final words = await Device.speak(spokenWords(m.text));
                    if (context.mounted) _say(context, words);
                  }),
                if (m.id > 0) _small(Icons.add_reaction_outlined, 'React', () => _react(context)),
                if (m.replyTo != null && m.replyTo == session.lastOwnId)
                  _small(Icons.refresh_rounded, 'Regenerate', () {
                    final asked = session.messages
                        .where((x) => x.id == m.replyTo)
                        .firstOrNull;
                    if (asked != null) session.send(asked.text, editOf: asked.id);
                  }),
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

  Widget _small(IconData icon, String words, VoidCallback onTap) => IconButton(
        tooltip: words,
        onPressed: onTap,
        constraints: const BoxConstraints(minWidth: 40, minHeight: 40),
        padding: EdgeInsets.zero,
        icon: Icon(icon, size: 16, color: Tokens.textMuted),
      );
}

/// The owner's own words: a soft bubble at the right, no edge.
class OwnWords extends StatelessWidget {
  const OwnWords({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => Container(
        constraints: const BoxConstraints(maxWidth: 300),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: Tokens.chip,
          borderRadius: BorderRadius.only(
            topLeft: Radius.circular(18),
            topRight: Radius.circular(18),
            bottomLeft: Radius.circular(18),
            bottomRight: Radius.circular(6),
          ),
        ),
        child: child,
      );
}

/// The PC is writing and no word came yet: three dots, one lit after the other (Coucou 0.9.1, MIT: ChatScreen.kt TypingDots).
class WaitingDots extends StatefulWidget {
  const WaitingDots({super.key});
  @override
  State<WaitingDots> createState() => _WaitingDotsState();
}

class _WaitingDotsState extends State<WaitingDots>
    with SingleTickerProviderStateMixin {
  late final _c = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 1200));

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    MediaQuery.disableAnimationsOf(context) ? _c.stop() : _c.repeat();
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Semantics(
        label: 'Writing',
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: AnimatedBuilder(
            animation: _c,
            builder: (_, __) => Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                for (var i = 0; i < 3; i++)
                  Container(
                    width: 8,
                    height: 8,
                    margin: const EdgeInsets.only(right: 6),
                    decoration: BoxDecoration(
                      color: Tokens.textMuted.withValues(
                          alpha: (_c.value * 3).floor() == i ? 1 : 0.35),
                      shape: BoxShape.circle,
                    ),
                  ),
              ],
            ),
          ),
        ),
      );
}

/// A reply being written: its words run on evenly whatever size the PC's chunks have (Coucou 0.9.1, MIT: ChatView.swift StreamingText). What
/// is there when it first shows is there at once, and so is everything when the reply is done or motion is off.
class Writing extends StatefulWidget {
  const Writing(this.text, {super.key, required this.going});
  final String text;
  final bool going;
  @override
  State<Writing> createState() => _WritingState();
}

class _WritingState extends State<Writing>
    with SingleTickerProviderStateMixin {
  late final Ticker _ticker;
  late double _shown;
  Duration _last = Duration.zero;
  double get _all => widget.text.characters.length.toDouble();

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_tick);
    _shown = _all;
  }

  @override
  void didUpdateWidget(Writing old) {
    super.didUpdateWidget(old);
    if (!widget.going || MediaQuery.disableAnimationsOf(context)) {
      _ticker.stop();
      _shown = _all;
    } else if (widget.text != old.text && !_ticker.isActive) {
      _last = Duration.zero;
      _ticker.start();
    }
  }

  void _tick(Duration at) {
    final ms = (at - _last).inMilliseconds;
    if (ms < 33) return; // (30 a second is enough, and half the work)
    _last = at;
    final behind = _all - _shown;
    if (behind <= 0) {
      _shown = _all;
      _ticker.stop();
      return;
    }
    setState(() => _shown += math.max(0.7, behind / 12) * ms / 16);
  }

  @override
  void dispose() {
    _ticker.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MarkdownBody(
      _ticker.isActive
          ? widget.text.characters.take(_shown.floor()).toString()
          : widget.text);
}

/// A file that came with an answer (2026-12-24: a presentation Monday made, a screenshot, the last photo). A picture is fetched from the PC once
/// and shown small, a tap keeps it; anything else, and a big picture, waits for a tap (away from home every megabyte goes through the owner's
/// ngrok, 1 GB a month). What is kept lies in Downloads/Monday.
class ChatFile extends StatefulWidget {
  const ChatFile(this.file, {super.key});
  final PcFile file;
  static const atOnce = 3 * 1024 * 1024;
  @override
  State<ChatFile> createState() => _ChatFileState();
}

class _ChatFileState extends State<ChatFile> {
  File? _here;
  String? _error;
  String? _uri; // kept in Downloads/Monday: a tap opens it
  bool _going = false;
  bool get _picture => widget.file.mime.startsWith('image/');

  @override
  void initState() {
    super.initState();
    final size = widget.file.size;
    if (_picture && size != null && size <= ChatFile.atOnce && (context.read<Session>().hello?.canControl ?? false)) _fetch();
  }

  Future<void> _fetch() async {
    final api = context.read<Session>().api;
    final f = widget.file;
    if (api == null || _going) return;
    _going = true;
    _error = null;
    try {
      final to = File('${await Device.cacheDir()}/chat-${f.path.hashCode.toUnsigned(32)}-${f.size}-${f.name}');
      if (!(f.size != null && to.existsSync() && to.lengthSync() == f.size)) await api.download(f.path, to); // (scrolled away and back: not fetched again)
      _here = to;
    } on ApiException catch (e) {
      _error = e.reason;
    } catch (e) {
      _error = 'The file could not be fetched.';
    } finally {
      _going = false;
      if (mounted) setState(() {});
    }
  }

  Future<void> _keep() async {
    final f = widget.file;
    final say = ScaffoldMessenger.of(context);
    final mime = f.mime.isEmpty ? mimeOf(f.name) : f.mime;
    void open() => Device.open(_uri!, mime).catchError((_) {
          say.showSnackBar(SnackBar(content: Text('No app on this phone opens ${f.name}.')));
        });
    if (_uri != null) return open();
    try {
      _uri = await Device.save(_here!.path, f.name, mime);
      if (mounted) setState(() {});
      say.showSnackBar(SnackBar(content: Text('Saved to Downloads/Monday: ${f.name}'), action: SnackBarAction(label: 'Open', onPressed: open)));
    } catch (e) {
      say.showSnackBar(const SnackBar(content: Text('The file could not be saved.')));
    }
  }

  Future<void> _tap() async {
    if (_here == null) {
      final got = _fetch();
      setState(() {}); // ("Getting …")
      await got;
    }
    if (mounted && !_picture && _here != null) await _keep();
  }

  @override
  Widget build(BuildContext context) {
    final f = widget.file;
    final small = Theme.of(context).textTheme.labelSmall;
    final size = f.size == null
        ? ''
        : f.size! < 1048576
            ? ' (${(f.size! / 1024).ceil()} KB)'
            : ' (${(f.size! / 1048576).toStringAsFixed(1)} MB)';
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: _going
          ? Text('Getting ${f.name} from the PC…', style: small)
          : _picture && _here != null
              ? Semantics(
                  label: 'Picture ${f.name}. Tap to save it.',
                  button: true,
                  child: GestureDetector(
                    onTap: _keep,
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(Tokens.radiusField),
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(maxHeight: 320),
                        child: Image.file(_here!,
                            cacheWidth: 1080,
                            fit: BoxFit.contain,
                            errorBuilder: (_, __, ___) => Padding(
                                padding: const EdgeInsets.all(12), child: Text('${f.name} can\'t be shown here. Tap to save it on this phone.'))),
                      ),
                    ),
                  ),
                )
              : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  if (_error != null) Text(_error!, style: small),
                  OutlinedButton.icon(
                      onPressed: _tap,
                      icon: Icon(_picture ? Icons.image_outlined : Icons.description_outlined, size: 18),
                      label: Text(_uri != null
                          ? 'Open ${f.name}'
                          : _error != null
                              ? 'Try ${f.name} again$size'
                              : '${_picture ? 'Show' : 'Get'} ${f.name}$size')),
                ]),
    );
  }
}

/// A reply's Markdown with its fenced code in real blocks; the prose between them is [markdownSpan]'s. A fence still open (the reply is being
/// written) is a block already.
class MarkdownBody extends StatelessWidget {
  const MarkdownBody(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) {
    final style = Theme.of(context).textTheme.bodyMedium;
    final parts = <Widget>[];
    void words(String p) {
      if (p.trim().isNotEmpty) {
        parts.add(Text.rich(markdownSpan(p.trim(), style)));
      }
    }

    void prose(String p) {
      var from = 0;
      for (final m in _tables.allMatches(p)) {
        words(p.substring(from, m.start));
        from = m.end;
        parts.add(_table(m[0]!, style));
      }
      words(p.substring(from));
    }

    var at = 0;
    for (final m in RegExp(r'```[\w-]*\n?([\s\S]*?)(?:```|$)').allMatches(text)) {
      prose(text.substring(at, m.start));
      at = m.end;
      final code = m[1]!.trimRight();
      if (code.isEmpty) continue;
      parts.add(Container(
        width: double.infinity,
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Tokens.chip,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: Tokens.edge),
        ),
        child: Text(code, style: Tokens.mono),
      ));
    }
    prose(text.substring(at));
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (var i = 0; i < parts.length; i++) ...[
          // the gap is a line break of its own, so copied words and code stay apart
          if (i > 0)
            const Text('\n', style: TextStyle(fontSize: 4, height: 1)),
          parts[i],
        ],
      ],
    );
  }
}

// a line with bars, the line of dashes under it, and every line with bars after that (2026-12-23: a table came as raw "| slow | fast |" lines)
final _tables = RegExp(r'^[^\n]*\|[^\n]*\n[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)+\|?[ \t]*$(?:\n[^\n]*\|[^\n]*$)*', multiLine: true);

/// A Markdown table: as wide as its words, and moved sideways when that is wider than the phone.
Widget _table(String text, TextStyle? style) {
  List<String> cells(String line) => line.trim().replaceAll(RegExp(r'^\||(?<!\\)\|$'), '').split(RegExp(r'(?<!\\)\|')).map((c) => c.trim().replaceAll(r'\|', '|')).toList();
  final lines = text.split('\n'), head = cells(lines.first);
  final line = BorderSide(color: Tokens.edge);
  return SingleChildScrollView(
    scrollDirection: Axis.horizontal,
    child: Table(
      defaultColumnWidth: const IntrinsicColumnWidth(),
      border: TableBorder(horizontalInside: line, top: line, bottom: line),
      children: [
        for (final (i, row) in [head, ...lines.skip(2).map(cells)].indexed)
          TableRow(children: [
            for (var c = 0; c < head.length; c++)
              Container(
                constraints: const BoxConstraints(maxWidth: 220),
                padding: const EdgeInsets.fromLTRB(0, 8, 20, 8),
                child: Text.rich(markdownSpan(c < row.length ? row[c] : '', i == 0 ? style?.copyWith(fontWeight: FontWeight.w700) : style)),
              ),
          ]),
      ],
    ),
  );
}

/// A row's time: 14:05 today, 31/10 14:05 before (History says it the same way).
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
/// items with a bullet, the markers never shown (2026-10-31, on the owner's phone: "**“Install unknown apps”**" came through raw). A link is
/// its words, and a tap opens it (2026-12-23: every headline of the news came with its whole address behind it).
TextSpan markdownSpan(String text, TextStyle? base) {
  final lines = text
      .replaceAllMapped(
          RegExp(r'^(\s*)[-*] ', multiLine: true), (m) => '${m[1]}• ')
      .replaceAllMapped(
          RegExp(r'^#{1,6}\s+(.+)$', multiLine: true), (m) => '**${m[1]}**');
  final mono = TextStyle(
      fontFamily: 'monospace', fontSize: 13, backgroundColor: Tokens.chip);
  return TextSpan(style: base, children: _marked(lines, mono));
}

// a fence, **bold**, `code`, _words_, and [a link](https://…): its words may hold a [bracket], its address one (pair); an address still being
// written is a link already, so it never shows. The last: an address as it stands, without the sentence's marks after it; one cut short with … is none
final _marks = RegExp(r'```[\w-]*\n?([\s\S]*?)```|\*\*(.+?)\*\*|`([^`\n]+)`|(?<!\w)_([^_\n]+)_(?!\w)'
    r'|\[((?:[^\[\]\n]|\[[^\[\]\n]*\])+)\]\((https?://(?:[^\s()]|\([^\s()]*\))*)(?:\)|$)'
    r'''|(?<!\w)(?=(https?://(?:[^\s()\[\]<>"'`|…]|\([^\s()]*\))+(?<![.,;:!?*_])))\7(?!…)''');

List<TextSpan> _marked(String s, TextStyle mono) {
  // what is inside bold or leaning words may be marked too ("### [a headline](https://…)" is bold)
  TextSpan inside(String t, TextStyle style) =>
      _marks.hasMatch(t) ? TextSpan(style: style, children: _marked(t, mono)) : TextSpan(text: t, style: style);
  final spans = <TextSpan>[];
  var at = 0;
  for (final m in _marks.allMatches(s)) {
    if (m.start > at) spans.add(TextSpan(text: s.substring(at, m.start)));
    spans.add(m[1] != null
        ? TextSpan(text: m[1]!.trimRight(), style: mono)
        : m[2] != null
            ? inside(m[2]!, const TextStyle(fontWeight: FontWeight.w700))
            : m[4] != null
                ? inside(m[4]!, const TextStyle(fontStyle: FontStyle.italic))
                : m[5] != null || m[7] != null
                    // (the words in one piece: a tap counts on the span that holds them, never on a span inside it. The recognizer holds
                    // nothing between taps, so it goes with its span)
                    ? TextSpan(
                        text: m[7] ?? TextSpan(children: _marked(m[5]!, mono)).toPlainText(),
                        style: TextStyle(color: Tokens.blue, decoration: TextDecoration.underline, decorationColor: Tokens.blue),
                        recognizer: TapGestureRecognizer()..onTap = () => Device.openLink(m[6] ?? m[7]!))
                    : TextSpan(text: m[3], style: mono));
    at = m.end;
  }
  if (at < s.length) spans.add(TextSpan(text: s.substring(at)));
  return spans;
}

/// Markdown as plain words, for a line too short to hold more.
String plainWords(String text) => markdownSpan(text, null).toPlainText();

/// An answer as it is read aloud: its words, never its list of sources, how it was found, or the [1] marks (as the PC says it: native.speakable).
String spokenWords(String text) => plainWords(text
        .replaceFirst(
            RegExp(r'^[ \t]*(?:#+[ \t]*)?(?:\*\*)?Sources:?(?:\*\*)?:?[ \t]*$[\s\S]*?(?:\n\n_\(.*\)_|(?![\s\S]))', multiLine: true), '')
        .replaceAll(RegExp(r'[ \t]?(?:\[\d+(?:,\s*\d+)*\](?:\([^)\s]*\))?|【[^】]*】)'), ''))
    .trim();

class _Composer extends StatelessWidget {
  const _Composer(
      {required this.controller,
      required this.focus,
      required this.onSend,
      required this.enabled,
      required this.lines,
      this.talk,
      this.whyNot});
  final TextEditingController controller;
  final FocusNode focus;
  final VoidCallback onSend;
  final bool enabled;
  final int lines; // as high as it grows
  final Talk? talk; // the microphone, in the arrow's place while the box is empty
  final String? whyNot; // no talking now, and why
  @override
  Widget build(BuildContext context) => talk == null
      ? _box(context, false)
      : ListenableBuilder(listenable: talk!, builder: (context, _) => _box(context, talk!.state != TalkState.idle));

  Widget _box(BuildContext context, bool talking) {
    OutlineInputBorder edge(Color c) => OutlineInputBorder(
        borderRadius: BorderRadius.circular(26),
        borderSide: BorderSide(color: c));
    return SafeArea(
      top: false,
      minimum: const EdgeInsets.only(bottom: 8), // (over the keyboard)
      child: Padding(
        padding: const EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 0),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Expanded(
              child: Stack(children: [
                // (kept under the strip: the keyboard stays, and nothing moves from under the finger that holds the button)
                Visibility.maintain(
                  visible: !talking,
                  child: TextField(
                    controller: controller,
                    focusNode: focus,
                    enabled: enabled,
                    minLines: 1,
                    maxLines: lines,
                    textInputAction: TextInputAction.send,
                    textCapitalization: TextCapitalization.sentences,
                    onSubmitted: (_) => onSend(),
                    decoration: InputDecoration(
                        hintText:
                            'Tell Monday what to do', // (one line at a large font, 2026-10-31)
                        fillColor: Tokens.card,
                        contentPadding: const EdgeInsets.symmetric(
                            horizontal: 18, vertical: 17),
                        border: edge(Tokens.edge),
                        enabledBorder: edge(Tokens.edge),
                        focusedBorder: edge(Tokens.textMuted)),
                  ),
                ),
                if (talking) TalkStrip(talk!, lines: lines > 2 ? 4 : 2),
              ]),
            ),
            const SizedBox(width: 8),
            ValueListenableBuilder(
              valueListenable: controller,
              builder: (_, v, child) => talk != null && (talking || v.text.trim().isEmpty)
                  ? TalkButton(talk!, whyNot: talking ? null : whyNot)
                  : Opacity(
                  opacity: v.text.trim().isEmpty ? 0.4 : 1, child: child),
              child: Pressable(
                enabled: enabled,
                child: IconButton.filled(
                  tooltip: 'Send to the PC',
                  onPressed: enabled ? onSend : null,
                  style: IconButton.styleFrom(
                      backgroundColor: Tokens.primary,
                      foregroundColor: Tokens.onPrimary,
                      fixedSize: const Size(56, 56)),
                  icon: const Icon(Icons.arrow_upward_rounded, size: 22),
                ),
              ),
            ),
          ],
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
    final online = session.online;
    return Center(
      child: SingleChildScrollView(
        child: Blank(
          mood: online ? Mood.idle : Mood.asleep,
          title: online ? 'Nothing said yet' : 'No conversation loaded',
          line: online
              ? 'What you send here runs on ${session.creds?.pc.name ?? 'the PC'}, and the PC\'s replies show up here.'
              : 'The thread loads when the PC answers.',
        ),
      ),
    );
  }
}
