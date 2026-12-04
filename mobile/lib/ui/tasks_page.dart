// The PC's tasks: the ones running now first, then the recent ones, each a card; a tap opens the task with every step. The list
// is what the PC answered plus what its stream changed since; pull to reload asks the PC again.
import 'package:flutter/material.dart' hide Step;
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show MarkdownBody, whenWords;
import 'pet.dart';
import 'search.dart';
import 'task_card.dart';

class TasksPage extends StatefulWidget {
  const TasksPage({super.key});
  @override
  State<TasksPage> createState() => _TasksPageState();
}

class _TasksPageState extends State<TasksPage> {
  final _search = TextEditingController(); // over the loaded tasks; History's search asks the PC too

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final q = _search.text.trim().toLowerCase();
    bool hit(Task x) => found(q, [x.prompt, x.id, x.agent, x.result, x.error]);
    final live = s.liveTasks.where(hit).toList();
    final recent = s.recentTasks.where((t) => !t.live && hit(t)).toList();
    final t = Theme.of(context).textTheme;
    return RefreshIndicator(
      color: Tokens.orange,
      onRefresh: s.retryNow,
      child: ListView(
        padding: EdgeInsets.fromLTRB(Tokens.gutter, 4, Tokens.gutter, 16 + MediaQuery.paddingOf(context).bottom),
        children: [
          if (s.tasks.isNotEmpty) SearchField(controller: _search, hint: 'Search these tasks', onChanged: (_) => setState(() {})),
          if (live.isEmpty && recent.isEmpty && q.isNotEmpty)
            Blank(mood: Mood.idle, title: 'Nothing found for “${_search.text.trim()}”', line: 'History searches the older ones on the PC, too.')
          else if (live.isEmpty && recent.isEmpty)
            Blank(
              title: 'No tasks',
              line: s.online ? 'The PC has not run a task yet.' : 'The list loads when the PC answers.',
            ),
          if (live.isNotEmpty) ...[
            Padding(padding: const EdgeInsets.only(left: 4), child: Text('Running now · ${live.length}', style: t.labelSmall)),
            const SizedBox(height: 8),
            for (final task in live) Padding(padding: const EdgeInsets.only(bottom: 12), child: TaskCard(task: task, onOpen: () => _open(context, task))),
            const SizedBox(height: 14),
          ],
          if (recent.isNotEmpty) ...[
            Padding(padding: const EdgeInsets.only(left: 4), child: Text('Recent', style: t.labelSmall)),
            const SizedBox(height: 8),
            for (final task in recent) Padding(padding: const EdgeInsets.only(bottom: 12), child: TaskCard(task: task, onOpen: () => _open(context, task))),
          ],
        ],
      ),
    );
  }

  void _open(BuildContext context, Task task) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => TaskScreen(taskId: task.id)));
  }
}

class TaskScreen extends StatefulWidget {
  const TaskScreen({super.key, required this.taskId});
  final String taskId;
  @override
  State<TaskScreen> createState() => _TaskScreenState();
}

class _TaskScreenState extends State<TaskScreen> {
  List<ChangedFile> _changes = const []; // the lines each file changed by, when the PC can say

  @override
  void initState() {
    super.initState();
    final s = context.read<Session>();
    s.loadTask(widget.taskId).then((task) async {
      // the full row with every step, not the list's summary
      if (task == null || task.files.isEmpty || s.api == null) return;
      try {
        final got = await s.api!.changes(task.id);
        if (mounted) setState(() => _changes = got);
      } catch (_) {} // (a PC not updated yet, or out of reach: the files without their counts)
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final task = s.tasks[widget.taskId];
    return Stack(children: [
      Positioned.fill(child: ColoredBox(color: Tokens.rail)),
      if (task != null) Positioned(top: 0, left: 0, right: 0, height: 360, child: Backdrop(tintOf(task.status))),
      Scaffold(
        backgroundColor: Colors.transparent, // (the light of its state behind the top)
        appBar: AppBar(title: Text(widget.taskId)),
        body: task == null
            ? const Center(child: SingleChildScrollView(child: Blank(title: 'Not known to the PC', line: 'The PC has no task by this name.')))
            : ListView(
                padding: EdgeInsets.fromLTRB(Tokens.gutter, 12, Tokens.gutter, Tokens.gutter + MediaQuery.paddingOf(context).bottom),
                children: [
                  _head(context, task),
                  const SizedBox(height: 16),
                  // the owner's words across the page, in their own colour (Coucou 0.9.1, MIT: LastTurnView.swift promptCard)
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(color: Tokens.own, borderRadius: BorderRadius.circular(16)),
                    child: SelectionArea(child: Text(task.prompt)),
                  ),
                  if (task.source.isNotEmpty || task.started != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text([if (task.source.isNotEmpty) 'from ${task.source}', if (task.started != null) whenWords(task.started!)].join(' · '),
                          textAlign: TextAlign.right, style: Theme.of(context).textTheme.labelSmall?.copyWith(fontWeight: FontWeight.w400)),
                    ),
                  if (task.steps.isNotEmpty)
                    // (with one still to come they aren't "did" yet)
                    _part('${task.steps.any((s) => s.status == 'pending') ? 'Steps' : 'What it did'} · ${task.steps.length}', [for (final s in task.steps) _StepRow(s)]),
                  if (task.files.isNotEmpty)
                    _part('Files · ${task.files.length}', [
                      for (final f in task.files) _file(context, f, task.files),
                      if (_changes.any((c) => c.added != null))
                        Padding(
                          padding: const EdgeInsets.only(top: 8),
                          child: Text('Lines against the last commit: they may include changes from before this task.', style: Theme.of(context).textTheme.bodySmall),
                        ),
                    ]),
                  if (task.result?.isNotEmpty ?? false) _part("${_who(context, task).name}'s answer", [MarkdownBody(task.result!)]),
                  if (task.error?.isNotEmpty ?? false) ...[const SizedBox(height: 16), TaskError(task.error!)],
                  TaskEnd(task),
                ],
              ),
      ),
    ]);
  }

  /// Who runs it: the PC's own row for it has the agent's name and kind.
  ({String name, String kind}) _who(BuildContext context, Task task) {
    final row = context.read<Session>().agents.where((a) => a.taskId == task.id).firstOrNull;
    return (name: row != null && row.name.isNotEmpty ? row.name : (task.agent.isEmpty ? 'Monday' : said(task.agent)), kind: row?.kind ?? task.agent);
  }

  /// Who runs it and how it stands, on the page itself (Coucou 0.9.1, MIT: SessionDetailView.swift header).
  Widget _head(BuildContext context, Task task) {
    final t = Theme.of(context).textTheme;
    final who = _who(context, task);
    final pc = context.read<Session>().creds?.pc.name ?? '';
    final when = [
      if (pc.isNotEmpty) pc,
      if (task.started != null) 'started ${_at(task.started!)}',
      if (task.ended != null) 'ended ${_at(task.ended!)}',
    ].join(' · ');
    final big = MediaQuery.textScalerOf(context).scale(10) > 14;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(children: [
          PalTile(moodOf(task.status), size: big ? 60 : 84, color: palColor(who.kind), badge: false),
          const SizedBox(width: 16),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(who.name, style: t.titleMedium),
              const SizedBox(height: 4),
              Text(said(TaskCard.word(task.status)), style: t.labelLarge?.copyWith(color: stateColor(task.status))),
              if (when.isNotEmpty) ...[const SizedBox(height: 4), Text(when, style: t.bodySmall)],
            ]),
          ),
        ]),
        TaskProgress(task),
      ],
    );
  }

  Widget _file(BuildContext context, String path, List<String> all) {
    final t = Theme.of(context).textTheme;
    String name(String p) => p.split(RegExp(r'[\\/]')).last;
    final same = _changes.where((c) => c.name == name(path)).toList();
    // (two files of one name, here or there: neither count is surely this one's. The PC leaves some out: a secret folder's, past the 200th)
    final c = same.length == 1 && all.where((p) => name(p) == name(path)).length == 1 ? same.single : null;
    return Padding(
      padding: const EdgeInsets.only(top: 4),
      child: Row(children: [
        Expanded(child: Text(path, style: Tokens.mono, maxLines: 2, overflow: TextOverflow.ellipsis)),
        if (c?.added != null)
          Padding(
            padding: const EdgeInsets.only(left: 12),
            child: Text.rich(TextSpan(children: [
              TextSpan(text: '+${c!.added}', style: t.bodySmall?.copyWith(color: Tokens.greenText)),
              TextSpan(text: ' −${c.removed}', style: t.bodySmall?.copyWith(color: Tokens.redText)),
            ])),
          ),
      ]),
    );
  }

  Widget _part(String title, List<Widget> rows) => Padding(
        padding: const EdgeInsets.only(top: 16),
        child: Card(
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.all(16),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title, style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: Tokens.textMuted, fontWeight: FontWeight.w600)),
              const SizedBox(height: 10),
              ...rows,
            ]),
          ),
        ),
      );

  String _at(double ts) {
    final d = DateTime.fromMillisecondsSinceEpoch((ts * 1000).round());
    return '${d.hour.toString().padLeft(2, '0')}:${d.minute.toString().padLeft(2, '0')}:${d.second.toString().padLeft(2, '0')}';
  }
}

/// One step: the tool's icon, the tool and what it did with it, how long it took, and the step's sign.
class _StepRow extends StatelessWidget {
  const _StepRow(this.step);
  final Step step;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final (sign, color) = stepSign(step);
    final what = [step.tool, step.action].where((w) => w.isNotEmpty).join(' › ');
    final command = step.tool == 'terminal' || step.tool == 'command';
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        SizedBox(width: 18, child: Icon(_icon(step.tool), size: 18, color: Tokens.textMuted)),
        const SizedBox(width: 12),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(what.isEmpty ? 'step ${step.n}' : what, style: t.labelSmall),
            if (step.target.isNotEmpty) Text(step.target, style: command ? Tokens.mono : t.bodySmall?.copyWith(color: Tokens.text)),
          ]),
        ),
        if (step.took != null) Padding(padding: const EdgeInsets.only(left: 8), child: Text('${step.took!.toStringAsFixed(1)} s', style: t.bodySmall)),
        SizedBox(width: 22, child: Text(sign, textAlign: TextAlign.right, style: t.bodySmall?.copyWith(color: color, fontWeight: FontWeight.w700))),
      ]),
    );
  }

  static IconData _icon(String tool) => switch (tool) {
        'terminal' || 'command' => Icons.terminal_rounded,
        'files' || 'office' => Icons.description_outlined,
        'browser' || 'research' || 'web' => Icons.language_rounded,
        'computer' => Icons.mouse_outlined,
        'vision' => Icons.visibility_outlined,
        'notes' => Icons.edit_note_rounded,
        'power' => Icons.power_settings_new_rounded,
        'mcp' => Icons.extension_outlined,
        _ => Icons.build_outlined,
      };
}
