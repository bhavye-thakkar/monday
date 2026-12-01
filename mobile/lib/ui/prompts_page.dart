// The owner's prompts, newest first: where each came from, when, and what became of it, live: sending, its task's state and what
// Monday does now, answered, or no reply. A tap opens the prompt: what Monday does now, its task with every step and Stop, and the
// answer as it streams; Send again from either (docs/adr/0023). Derived from the PC's own thread (reply_to), so this list and the
// chat never disagree.
import 'package:flutter/material.dart' hide Step;
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show markdownSpan, whenWords;
import 'task_card.dart';

/// A prompt's state in words, its colour and one line under it: what the PC reported, nothing guessed.
({String word, Color color, String line}) promptState(Session s, Message p) {
  if (p.id < 0) {
    final err = s.pendingError(p.id);
    return err == null ? (word: 'SENDING', color: Tokens.textMuted, line: '') : (word: 'NOT SENT YET', color: Tokens.amber, line: err);
  }
  final task = s.taskFor(p);
  if (task != null) {
    final line = task.live ? (task.now.isNotEmpty ? task.now : 'Working…') : (task.error ?? task.result ?? '');
    return (word: TaskCard.word(task.status), color: stateColor(task.status), line: line);
  }
  final answers = s.answersFor(p);
  if (answers.isNotEmpty) {
    final last = answers.last;
    return last.streaming
        ? (word: 'ANSWERING', color: Tokens.orange, line: last.text)
        : (word: 'ANSWERED', color: Tokens.greenText, line: answers.first.text);
  }
  final age = DateTime.now().millisecondsSinceEpoch / 1000 - p.ts;
  if (p.intent.isNotEmpty && age > 900) {
    // taken up a quarter of an hour ago and nothing since: said as it is, not WORKING for ever (a restart under it, a lost answer)
    return (word: 'NO ANSWER', color: Tokens.textMuted, line: 'The PC took it up, but no answer came. It may have been stopped or restarted.');
  }
  if (p.intent.isNotEmpty) {
    // the PC took it up and hasn't answered yet (2026-11-12: research and slow models took 30-70 s and showed NO REPLY meanwhile)
    return (word: 'WORKING', color: Tokens.orange, line: switch (p.intent) {
      'RESEARCH' => 'Looking it up…',
      'CHAT' => 'Writing the answer…',
      _ => 'Working…',
    });
  }
  final recent = DateTime.now().millisecondsSinceEpoch / 1000 - p.ts < 90;
  return recent ? (word: 'WAITING', color: Tokens.amber, line: '') : (word: 'NO REPLY', color: Tokens.textMuted, line: '');
}

String _from(Message p) => p.source.startsWith('phone')
    ? 'from a phone'
    : switch (p.source) { 'desktop' || 'window' || '' => 'on the PC', 'voice' => 'spoken', _ => p.source };

class PromptsPage extends StatefulWidget {
  const PromptsPage({super.key});
  @override
  State<PromptsPage> createState() => _PromptsPageState();
}

class _PromptsPageState extends State<PromptsPage> {
  bool _loading = false;
  bool _noOlder = false;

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
    final t = Theme.of(context).textTheme;
    final prompts = s.prompts;
    return RefreshIndicator(
      color: Tokens.orange,
      onRefresh: s.retryNow,
      child: ListView(
        padding: const EdgeInsets.fromLTRB(Tokens.gutter, 12, Tokens.gutter, 24),
        children: [
          if (prompts.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 60),
              child: Column(children: [
                const Icon(Icons.history, size: 40, color: Tokens.textOff),
                const SizedBox(height: 12),
                Text('No prompts yet', style: t.titleMedium),
                const SizedBox(height: 4),
                Text(s.online ? 'What you ask here or on the PC shows up here, with what became of it.' : 'The list loads when the PC answers.',
                    textAlign: TextAlign.center, style: t.bodySmall),
              ]),
            ),
          for (final p in prompts) Padding(padding: const EdgeInsets.only(bottom: 10), child: _PromptCard(session: s, prompt: p)),
          if (prompts.isNotEmpty)
            Center(
              child: _loading
                  ? const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)))
                  : TextButton(onPressed: _noOlder ? null : _older, child: Text(_noOlder ? 'No older prompts' : 'Older prompts')),
            ),
        ],
      ),
    );
  }
}

class _PromptCard extends StatelessWidget {
  const _PromptCard({required this.session, required this.prompt});
  final Session session;
  final Message prompt;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final st = promptState(session, prompt);
    return Card(
      child: InkWell(
        borderRadius: BorderRadius.circular(Tokens.radiusCard),
        onTap: prompt.id < 0 ? null : () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => PromptScreen(promptId: prompt.id))),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 6, 4, 14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(children: [
                Text(st.word, style: TextStyle(color: st.color, fontWeight: FontWeight.w700, fontSize: 12, letterSpacing: 0.4)),
                const SizedBox(width: 8),
                Expanded(child: Text('${_from(prompt)} · ${whenWords(prompt.ts)}', style: t.bodySmall, overflow: TextOverflow.ellipsis)),
                IconButton(
                  tooltip: 'Send again',
                  icon: const Icon(Icons.replay, size: 20, color: Tokens.icon),
                  onPressed: () => _sendAgain(context, session, prompt),
                ),
              ]),
              Padding(
                padding: const EdgeInsets.only(right: 10),
                child: Text(prompt.text, style: t.bodyMedium, maxLines: 3, overflow: TextOverflow.ellipsis),
              ),
              if (st.line.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 6, right: 10),
                  child: Text(st.line.replaceAll('**', ''), maxLines: 2, overflow: TextOverflow.ellipsis,
                      style: t.bodySmall?.copyWith(color: st.word == 'RUNNING' || st.word == 'ANSWERING' ? Tokens.orange : null)),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

Future<void> _sendAgain(BuildContext context, Session s, Message p) async {
  await s.send(p.text);
  if (context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Sent again: it is at the top of Prompts')));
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
        body: const Center(child: Text('This prompt is no longer in the loaded thread.', style: TextStyle(color: Tokens.textMuted))),
      );
    }
    final task = s.taskFor(p);
    final answers = s.answersFor(p);
    final st = promptState(s, p);
    return Scaffold(
      appBar: AppBar(title: const Text('Prompt')),
      body: ListView(
        padding: const EdgeInsets.all(Tokens.gutter),
        children: [
          SelectableText(p.text, style: t.titleMedium),
          const SizedBox(height: 6),
          Row(children: [
            Text(st.word, style: TextStyle(color: st.color, fontWeight: FontWeight.w700, fontSize: 12, letterSpacing: 0.4)),
            const SizedBox(width: 8),
            Expanded(child: Text('${_from(p)} · ${whenWords(p.ts)}', style: t.bodySmall)),
          ]),
          if (task != null && task.live) ...[
            const SizedBox(height: 16),
            Text('NOW', style: t.labelSmall),
            const SizedBox(height: 4),
            Text(task.now.isNotEmpty ? task.now : 'Working…', style: t.bodyMedium?.copyWith(color: Tokens.orange)),
          ],
          if (task != null) ...[const SizedBox(height: 14), TaskCard(task: task)],
          if (answers.isNotEmpty) ...[
            const SizedBox(height: 16),
            Text('ANSWER', style: t.labelSmall),
            for (final a in answers)
              Container(
                margin: const EdgeInsets.only(top: 8),
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                decoration: BoxDecoration(color: Tokens.card, borderRadius: BorderRadius.circular(Tokens.radiusCard), border: Border.all(color: Tokens.edge)),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  SelectableText.rich(markdownSpan(a.text.isEmpty && a.streaming ? '…' : a.text, t.bodyMedium)),
                  if (a.streaming || a.model != null) ...[
                    const SizedBox(height: 6),
                    Text(a.streaming ? 'streaming' : '${whenWords(a.ts)} · ${a.model}', style: t.bodySmall),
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
                  final err = await s.stopPrompt(p.id);
                  if (context.mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(err == null ? 'Stopped on the PC' : 'Not stopped: $err')));
                  }
                },
                style: OutlinedButton.styleFrom(foregroundColor: Tokens.redText, minimumSize: const Size(44, 36)),
                icon: const Icon(Icons.stop_rounded, size: 18),
                label: const Text('Stop'),
              ),
            ),
          ],
          const SizedBox(height: 22),
          OutlinedButton.icon(
            onPressed: () => _sendAgain(context, s, p),
            icon: const Icon(Icons.replay, size: 18),
            label: const Text('Send again'),
          ),
        ],
      ),
    );
  }
}
