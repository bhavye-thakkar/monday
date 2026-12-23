// The island's agent rows on the phone: who works on what, the step and tool as the PC reports them, waiting for an approval,
// done or failed. A count of steps only when the PC counted; otherwise "Working…", never a percentage. Opened from Home (a tab of its own
// until 2026-12-02).
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'pet.dart';

class AgentsPage extends StatelessWidget {
  const AgentsPage({super.key});

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final rows = s.agents;
    return Scaffold(
      appBar: AppBar(title: const Text('Agents')),
      body: RefreshIndicator(
        color: Tokens.orange,
        onRefresh: s.refreshAgents,
        child: ListView(
          padding: EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 16 + MediaQuery.paddingOf(context).bottom),
          children: [
            if (rows.isEmpty)
              noAgent(s)
            else
              Card(
                child: Column(children: [
                  for (final (i, a) in rows.indexed) ...[if (i > 0) const Divider(), _AgentRow(a)],
                ]),
              ),
          ],
        ),
      ),
    );
  }
}

/// Nobody at work, in words: what is missing, and what fills it.
(String, String) noAgentWords(Session s) =>
    ('No agent at work', s.online ? 'Agents appear here while the PC runs them.' : 'The list loads when the PC answers.');

Widget noAgent(Session s) {
  final (title, line) = noAgentWords(s);
  return Blank(title: title, line: line);
}

/// An agent's state in words, and the colour of its dot.
(String, Color) agentWord(AgentRow a) =>
    a.waitingForApproval ? ('Waiting for you', Tokens.amber) : (a.state.isEmpty ? 'N/A' : said(a.state), stateColor(a.state));

/// The owner's words for one of their own sessions (2026-12-23, docs/adr/0058): the notch's "Write to", from here -> what became of them.
Future<void> writeToAgent(BuildContext context, AgentRow a) async {
  final say = ScaffoldMessenger.of(context), api = context.read<Session>().api, words = TextEditingController();
  final text = await showDialog<String>(
    context: context,
    builder: (c) => AlertDialog(
      title: Text('Write to ${a.name.isEmpty ? 'it' : a.name}'),
      content: TextField(controller: words, autofocus: true, minLines: 1, maxLines: 5, maxLength: 4000, textCapitalization: TextCapitalization.sentences, decoration: const InputDecoration(hintText: 'What it should know or do', counterText: '')),
      actions: [
        TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(c, words.text.trim()), child: const Text('Send')),
      ],
    ),
  );
  if (text == null || text.isEmpty || api == null) return;
  String told;
  try {
    final r = await api.sayToAgent(a.id, text);
    told = r['queued'] == true
        ? switch (r['how']) { 'step' => 'It reads your words at its next step.', 'wake' => 'Your words wake it.', _ => 'It reads your words at its next turn.' }
        : 'Not sent: ${r['why'] ?? 'the PC gave no reason'}';
  } on ApiException catch (e) {
    told = 'Not sent: ${e.reason}';
  }
  say.showSnackBar(SnackBar(content: Text(told)));
}

class _AgentRow extends StatelessWidget {
  const _AgentRow(this.a);
  final AgentRow a;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final (word, c) = agentWord(a);
    final total = a.progressTotal ?? 0;
    final canWrite = context.select<Session, bool>((s) => s.online && (s.hello?.canControl ?? false)) && a.id.startsWith('watched:');
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              PalTile(moodOf(a.waitingForApproval ? 'waiting' : a.state), size: 44, color: palColor(a.kind), badge: false),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(a.name.isEmpty ? a.id : a.name, style: t.labelLarge),
                  Text([a.kind, if (a.taskId != null) a.taskId!].join(' · '), style: t.bodySmall),
                ]),
              ),
              const SizedBox(width: 12),
              Dot(c),
            ],
          ),
          const SizedBox(height: 8),
          // its own line, so a name keeps its room at any size of text; coloured only when it asks for you or is an end
          Text(word, style: t.bodySmall?.copyWith(fontWeight: FontWeight.w600, color: a.waitingForApproval || c == Tokens.redText || c == Tokens.greenText ? c : Tokens.textMuted)),
          if (a.step.isNotEmpty || a.tool.isNotEmpty) ...[
            const SizedBox(height: 10),
            Row(children: [
              if (a.tool.isNotEmpty) _chip(context, a.tool),
              if (a.tool.isNotEmpty && a.step.isNotEmpty) const SizedBox(width: 8),
              if (a.step.isNotEmpty) Expanded(child: Text(a.step, style: t.bodySmall?.copyWith(color: Tokens.textNav))),
            ]),
          ],
          if (total > 0) ...[
            const SizedBox(height: 12),
            FillBar((a.progressDone ?? 0) / total, color: stateColor('running')),
            const SizedBox(height: 4),
            Text('${a.progressDone ?? 0} of $total', style: t.bodySmall),
          ] else if (a.state == 'working') ...[
            const SizedBox(height: 8),
            Text('Working…', style: t.bodySmall?.copyWith(color: stateColor('running'))),
          ],
          if (a.result != null && a.result!.isNotEmpty) ...[const SizedBox(height: 10), Text(a.result!, style: t.bodyMedium, maxLines: 4, overflow: TextOverflow.ellipsis)],
          if (a.error != null && a.error!.isNotEmpty) ...[const SizedBox(height: 10), Text(a.error!, style: t.bodySmall?.copyWith(color: Tokens.redText))],
          if (canWrite) ...[
            const SizedBox(height: 10),
            OutlinedButton.icon(onPressed: () => writeToAgent(context, a), icon: const Icon(Icons.edit_outlined, size: 18), label: const Text('Write to it')),
          ],
        ],
      ),
    );
  }

  Widget _chip(BuildContext context, String text) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
        decoration: BoxDecoration(color: Tokens.chip, borderRadius: BorderRadius.circular(Tokens.radiusChip)),
        child: Text(text, style: Theme.of(context).textTheme.labelSmall?.copyWith(color: Tokens.textNav)),
      );
}
