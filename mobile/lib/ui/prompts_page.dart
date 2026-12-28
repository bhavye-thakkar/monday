// History (the Prompts page until 2026-12-02): the owner's prompts by day, newest first: where each came from, when, and what became of it,
// live: sending, its task's state and what Monday does now, answered, or no reply. A tap opens the prompt: what Monday does now, its task
// with every step and Stop, and the answer as it streams; Send again from either (docs/adr/0023). Derived from the PC's own thread
// (reply_to), so this list and the chat never disagree. A search on top (search.dart).
import 'package:flutter/material.dart' hide Step;
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show OwnWords, WaitingDots, Writing, plainWords, whenWords;
import 'pet.dart';
import 'search.dart';
import 'task_card.dart';

/// A prompt's state in words, its colour and one line under it: what the PC reported, nothing guessed.
({String word, Color color, String line}) promptState(Session s, Message p) {
  if (p.id < 0) {
    final err = s.pendingError(p.id);
    return err == null ? (word: 'SENDING', color: Tokens.textMuted, line: '') : (word: s.pending.any((x) => x.tempId == p.id && x.refused) ? 'NOT SENT' : 'NOT SENT YET', color: Tokens.amber, line: err);
  }
  final task = s.taskFor(p);
  if (task != null) {
    final line = task.live ? (task.now.isNotEmpty ? task.now : 'Working…') : (task.error?.split('\nThen: ').last ?? task.result ?? '');
    return (word: TaskCard.word(task.status), color: stateColor(task.status), line: line);
  }
  final answers = s.answersFor(p);
  if (answers.isNotEmpty) {
    final last = answers.last;
    return last.streaming
        ? (word: 'ANSWERING', color: stateColor('running'), line: last.text)
        : (word: 'ANSWERED', color: Tokens.greenText, line: answers.first.text);
  }
  final age = DateTime.now().millisecondsSinceEpoch / 1000 - p.ts;
  if (p.intent.isNotEmpty && age > 900) {
    // taken up a quarter of an hour ago and nothing since: said as it is, not WORKING for ever (a restart under it, a lost answer)
    return (word: 'NO ANSWER', color: Tokens.textMuted, line: 'The PC took it up, but no answer came. It may have been stopped or restarted.');
  }
  if (p.intent.isNotEmpty) {
    // the PC took it up and hasn't answered yet (2026-11-12: research and slow models took 30-70 s and showed NO REPLY meanwhile)
    return (word: 'WORKING', color: stateColor('running'), line: switch (p.intent) {
      'RESEARCH' => 'Looking it up…',
      'CHAT' => 'Writing the answer…',
      _ => 'Working…',
    });
  }
  final recent = DateTime.now().millisecondsSinceEpoch / 1000 - p.ts < 90;
  return recent ? (word: 'WAITING', color: Tokens.amber, line: '') : (word: 'NO REPLY', color: Tokens.textMuted, line: '');
}

/// Where it was asked, in words.
String fromWords(String source) => source.startsWith('phone')
    ? 'from a phone'
    : switch (source) { 'desktop' || 'window' || '' => 'on the PC', 'voice' => 'spoken', 'routine' => 'by a routine', _ => source };

/// The day a row stands under: Today, Yesterday, Monday 24 November (with its year when it isn't this one).
String dayWords(double ts, [DateTime? now]) {
  const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
  final n = now ?? DateTime.now();
  final ago = DateTime.utc(n.year, n.month, n.day).difference(DateTime.utc(d.year, d.month, d.day)).inDays; // (UTC: no day of 23 or 25 hours)
  if (ago == 0) return 'Today';
  if (ago == 1) return 'Yesterday';
  return '${days[d.weekday - 1]} ${d.day} ${months[d.month - 1]}${d.year == n.year ? '' : ' ${d.year}'}';
}

class HistoryPage extends StatefulWidget {
  const HistoryPage({super.key});
  @override
  State<HistoryPage> createState() => _HistoryPageState();
}

class _HistoryPageState extends State<HistoryPage> {
  final _search = TextEditingController();
  bool _loading = false;
  bool _noOlder = false;

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  Future<void> _older() async {
    setState(() => _loading = true);
    final more = await context.read<Session>().loadOlder();
    if (mounted) {
      setState(() {
        _loading = false;
        _noOlder = !more;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final all = s.prompts;
    final q = _search.text.trim().toLowerCase();
    final prompts = q.isEmpty ? all : all.where((p) => found(q, [p.text, for (final a in s.answersFor(p)) a.text, s.taskFor(p)?.id, s.taskFor(p)?.result])).toList();
    final days = <String, List<Message>>{};
    for (final p in prompts) {
      (days[dayWords(p.ts)] ??= []).add(p); // (newest first, so the days are too)
    }
    final t = Theme.of(context).textTheme;
    return PopScope(
      canPop: q.isEmpty || !TickerMode.of(context), // Back clears the search first (only while this page is the one shown)
      onPopInvokedWithResult: (popped, _) {
        if (!popped) setState(_search.clear);
      },
      child: RefreshIndicator(
        color: Tokens.orange,
        onRefresh: s.retryNow,
        child: ListView(
          padding: EdgeInsets.fromLTRB(Tokens.gutter, 4, Tokens.gutter, 16 + MediaQuery.paddingOf(context).bottom),
          children: [
            SearchField(controller: _search, hint: 'Search your prompts and tasks', onChanged: (_) => setState(() {})),
            if (all.isEmpty && q.isEmpty)
              Blank(
                title: 'No prompts yet',
                line: s.online ? 'What you ask here or on the PC shows up here, with what became of it.' : 'The list loads when the PC answers.',
              ),
            for (final MapEntry(key: day, value: rows) in days.entries) ...[
              Padding(padding: const EdgeInsets.only(left: 4, bottom: 8), child: Semantics(header: true, child: Text(day, style: t.labelSmall))),
              Card(
                clipBehavior: Clip.antiAlias,
                child: Column(children: [
                  for (final (i, p) in rows.indexed) ...[if (i > 0) const Divider(), _PromptRow(session: s, prompt: p)],
                ]),
              ),
              const SizedBox(height: 16),
            ],
            if (q.isNotEmpty) PcSearch(q: _search.text.trim(), shown: {for (final p in prompts) p.id}),
            if (all.isNotEmpty)
              Center(
                child: _loading
                    ? const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)))
                    : TextButton(onPressed: _noOlder ? null : _older, child: Text(_noOlder ? 'No older prompts' : 'Older prompts')),
              ),
          ],
        ),
      ),
    );
  }
}

class _PromptRow extends StatelessWidget {
  const _PromptRow({required this.session, required this.prompt});
  final Session session;
  final Message prompt;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final st = promptState(session, prompt);
    return InkWell(
      onTap: prompt.id < 0 ? null : () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => PromptScreen(promptId: prompt.id))),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 6, 4, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Text(said(st.word), style: t.bodySmall?.copyWith(color: st.color, fontWeight: FontWeight.w600)),
              const SizedBox(width: 8),
              // (the day stands over the rows: here the time alone)
              Expanded(child: Text('${fromWords(prompt.source)} · ${whenWords(prompt.ts).split(' ').last}', style: t.bodySmall, overflow: TextOverflow.ellipsis)),
              IconButton(
                tooltip: 'Send again',
                icon: Icon(Icons.replay_rounded, size: 20, color: Tokens.icon),
                onPressed: () => _sendAgain(context, session, prompt),
              ),
            ]),
            Padding(
              padding: const EdgeInsets.only(right: 12),
              child: Text(prompt.text, style: t.bodyMedium, maxLines: 3, overflow: TextOverflow.ellipsis),
            ),
            if (st.line.isNotEmpty)
              Padding(
                padding: const EdgeInsets.only(top: 6, right: 12),
                child: Text(plainWords(st.line), maxLines: 2, overflow: TextOverflow.ellipsis,
                    style: t.bodySmall?.copyWith(color: st.word == 'RUNNING' || st.word == 'ANSWERING' ? st.color : null)),
              ),
          ],
        ),
      ),
    );
  }
}

Future<void> _sendAgain(BuildContext context, Session s, Message p) async {
  await s.send(p.text);
  if (context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Sent again: it is at the top of History')));
  }
}

/// One prompt, live: what Monday is doing now, its task with every step (and Stop), the answer as it streams.
class PromptScreen extends StatelessWidget {
  const PromptScreen({super.key, required this.promptId});
  final int promptId;

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final t = Theme.of(context).textTheme;
    final p = s.messages.cast<Message?>().firstWhere((m) => m!.id == promptId, orElse: () => null);
    if (p == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Prompt')),
        body: Center(child: Text('This prompt is no longer in the loaded thread.', style: TextStyle(color: Tokens.textMuted))),
      );
    }
    final task = s.taskFor(p);
    final answers = s.answersFor(p);
    final st = promptState(s, p);
    return Scaffold(
      appBar: AppBar(title: const Text('Prompt')),
      body: ListView(
        padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, Tokens.gutter + MediaQuery.paddingOf(context).bottom),
        children: [
          Align(alignment: Alignment.centerRight, child: OwnWords(child: SelectableText(p.text, style: t.bodyMedium))),
          const SizedBox(height: 12),
          Row(children: [
            Text(said(st.word), style: t.bodySmall?.copyWith(color: st.color, fontWeight: FontWeight.w600)),
            const SizedBox(width: 8),
            Expanded(child: Text('${fromWords(p.source)} · ${whenWords(p.ts)}', style: t.bodySmall)),
          ]),
          if (task != null && task.live) ...[
            const SizedBox(height: 16),
            Text('Now', style: t.labelSmall),
            const SizedBox(height: 4),
            Text(task.now.isNotEmpty ? task.now : 'Working…', style: t.bodyMedium?.copyWith(color: stateColor('running'))),
          ],
          if (task != null) ...[const SizedBox(height: 16), TaskCard(task: task)],
          if (answers.isNotEmpty) ...[
            const SizedBox(height: 16),
            Text('Answer', style: t.labelSmall),
            for (final a in answers)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  if (a.text.isEmpty && a.streaming) const WaitingDots() else SelectionArea(child: Writing(a.text, going: a.streaming)),
                  if (!a.streaming && a.model != null) ...[
                    const SizedBox(height: 4),
                    Text('${whenWords(a.ts)} · ${a.model}', style: t.bodySmall),
                  ],
                ]),
              ),
          ],
          if (task == null && answers.isEmpty) ...[
            const SizedBox(height: 16),
            Text(
                st.word == 'WORKING'
                    ? '${st.line} The PC took it up; the answer shows here the moment it is written.'
                    : st.word == 'WAITING'
                        ? 'Monday hasn\'t answered yet: it shows here the moment it does.'
                        : 'No answer to it in the loaded thread.',
                style: t.bodySmall),
          ],
          if (task == null && (st.word == 'WORKING' || st.word == 'ANSWERING')) ...[
            // its answer being written and any task it started, stopped by this prompt's own id (Monday.stop_request, 2026-11-30: a bare
            // "stop" sent from here left the prompt's task running when the PC was writing another answer)
            const SizedBox(height: 12),
            Align(
              alignment: Alignment.centerRight,
              child: OutlinedButton.icon(
                onPressed: () async {
                  HapticFeedback.mediumImpact();
                  final err = await s.stopPrompt(p.id);
                  if (err != null) HapticFeedback.heavyImpact();
                  if (context.mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(err == null ? 'Stopped on the PC' : 'Not stopped: $err')));
                  }
                },
                style: OutlinedButton.styleFrom(foregroundColor: Tokens.redText, iconColor: Tokens.redText),
                icon: const Icon(Icons.stop_rounded, size: 18),
                label: const Text('Stop'),
              ),
            ),
          ],
          const SizedBox(height: 24),
          OutlinedButton.icon(
            onPressed: () => _sendAgain(context, s, p),
            icon: const Icon(Icons.replay_rounded, size: 18),
            label: const Text('Send again'),
          ),
        ],
      ),
    );
  }
}
