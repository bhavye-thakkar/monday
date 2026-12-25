// One task as the PC reports it: its state word, who runs it, its steps (✓ ● ✗ as the window draws them), its result or error,
// a real count of steps when the PC counted them (never a percentage it did not give), and Stop while it runs.
import 'package:flutter/material.dart' hide Step; // Step here is the PC's plan step (core/models.dart), not Material's stepper's
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'chat_page.dart' show MarkdownBody, markdownSpan;

class TaskCard extends StatelessWidget {
  const TaskCard({super.key, required this.task, this.compact = false, this.onOpen});
  final Task task;
  final bool compact;
  final VoidCallback? onOpen;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final c = stateColor(task.status);
    final big = MediaQuery.textScalerOf(context).scale(10) > 14; // no room for the agent at the right: it stands after the number, over lines
    final steps = compact ? task.steps.where((s) => s.status != 'pending').toList() : task.steps;
    final shown = compact && steps.length > 3 ? steps.sublist(steps.length - 3) : steps;
    return Card(
      child: InkWell(
        onTap: onOpen,
        borderRadius: BorderRadius.circular(Tokens.radiusCard),
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(width: 8, height: 8, decoration: BoxDecoration(color: c, shape: BoxShape.circle)),
                  const SizedBox(width: 8),
                  Text(said(word(task.status)), style: t.bodySmall?.copyWith(color: c, fontWeight: FontWeight.w600)),
                  const SizedBox(width: 8),
                  Expanded(child: Text(big && task.who.isNotEmpty ? '${task.id} · ${task.who}' : task.id, style: t.bodySmall, overflow: big ? null : TextOverflow.ellipsis)),
                  if (task.who.isNotEmpty && !big) Text(task.who, style: t.bodySmall),
                ],
              ),
              if (!compact) ...[
                const SizedBox(height: 8),
                Text(task.prompt, style: t.bodyMedium, maxLines: 3, overflow: TextOverflow.ellipsis),
              ],
              TaskProgress(task),
              if (shown.isNotEmpty) ...[
                const SizedBox(height: 10),
                for (final s in shown) _StepLine(step: s),
              ],
              if (task.result != null && task.result!.isNotEmpty) ...[
                const SizedBox(height: 10),
                // Markdown, as the chat shows it (2026-11-23: the news routine's card showed "**Global and National Headlines**" raw)
                if (compact)
                  Text.rich(markdownSpan(task.result!, t.bodyMedium), maxLines: 4, overflow: TextOverflow.ellipsis)
                else
                  MarkdownBody(task.result!),
              ],
              if (task.files.isNotEmpty && !compact) ...[
                const SizedBox(height: 10),
                Text('Files', style: t.labelSmall),
                for (final f in task.files)
                  Text(f, style: t.bodySmall, maxLines: 2, overflow: TextOverflow.ellipsis),
              ],
              if (task.error != null && task.error!.isNotEmpty) ...[
                const SizedBox(height: 10),
                TaskError(task),
              ],
              TaskEnd(task),
            ],
          ),
        ),
      ),
    );
  }

  static String word(String status) => switch (status) {
        'queued' => 'QUEUED',
        'running' => 'RUNNING',
        'waiting' => 'WAITING',
        'verifying' => 'CHECKING',
        'done' || 'completed' => 'DONE',
        'failed' => 'FAILED',
        'cancelled' => 'STOPPED',
        '' => 'N/A',
        _ => status.toUpperCase(),
      };
}

/// The steps the PC counted, what Monday is doing now (docs/adr/0023) and how the tests of the code it changed stand; nothing for a task that
/// is over and was never counted nor tested.
class TaskProgress extends StatelessWidget {
  const TaskProgress(this.task, {super.key});
  final Task task;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final total = task.progressTotal ?? 0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (total > 0) ...[
          const SizedBox(height: 12),
          FillBar((task.progressDone ?? 0) / total, color: stateColor('running')),
          const SizedBox(height: 4),
          Text('${task.progressDone ?? 0} of $total ${total == 1 ? 'step' : 'steps'}', style: t.bodySmall?.copyWith(color: Tokens.textNav)), // (readable on a light, too)
        ],
        if (task.live && (task.now.isNotEmpty || total <= 0)) ...[
          SizedBox(height: total > 0 ? 4 : 8),
          Text(task.now.isNotEmpty ? task.now : 'Working…', style: t.bodySmall?.copyWith(color: stateColor('running'))),
        ],
        if (task.testsLine?.isNotEmpty ?? false) ...[
          const SizedBox(height: 8),
          Text(task.testsLine!, style: t.bodySmall),
        ],
      ],
    );
  }
}

class TaskError extends StatelessWidget {
  const TaskError(this.task, {super.key});
  final Task task;
  @override
  Widget build(BuildContext context) => task.status == 'cancelled'
    ? Text(task.error!, style: Theme.of(context).textTheme.bodySmall) // (stopped by the owner: told, not alarmed)
    : Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(color: Tokens.redBg, borderRadius: BorderRadius.circular(Tokens.radiusField)),
        child: Text(task.error!, style: Theme.of(context).textTheme.bodySmall?.copyWith(color: Tokens.redText)),
      );
}

/// A task's last line: Stop while it runs, the owner's 👍 / 👎 once it is over (2026-12-01).
class TaskEnd extends StatelessWidget {
  const TaskEnd(this.task, {super.key});
  final Task task;

  @override
  Widget build(BuildContext context) {
    if (!task.live) return task.status.isEmpty ? const SizedBox.shrink() : _Thumbs(task: task);
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Align(
        alignment: Alignment.centerRight,
        child: OutlinedButton.icon(
          onPressed: () => _stop(context),
          style: OutlinedButton.styleFrom(foregroundColor: Tokens.redText, iconColor: Tokens.redText),
          icon: const Icon(Icons.stop_rounded, size: 18),
          label: const Text('Stop'),
        ),
      ),
    );
  }

  Future<void> _stop(BuildContext context) async {
    HapticFeedback.mediumImpact();
    final err = await context.read<Session>().stop(task.id);
    if (err != null) HapticFeedback.heavyImpact();
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(err == null ? 'Stop sent to the PC' : 'Not stopped: $err')));
    }
  }
}

/// 👍 / 👎 on a finished task: Monday keeps it as evidence for learning (core/feedback.py). A 👎 asks, optionally, what it should
/// have done: those words go to that project's agents as a correction. The thumb lights once the PC kept it.
class _Thumbs extends StatelessWidget {
  const _Thumbs({required this.task});
  final Task task;

  @override
  Widget build(BuildContext context) {
    final v = task.verdict;
    return Row(
      mainAxisAlignment: MainAxisAlignment.end,
      children: [
        Flexible(child: Text(v == null ? 'How did it go?' : 'Thanks, noted', textAlign: TextAlign.right, style: Theme.of(context).textTheme.bodySmall)),
        IconButton(
          tooltip: 'It went well',
          onPressed: () => _rate(context, true),
          icon: Icon(v == 'good' ? Icons.thumb_up : Icons.thumb_up_outlined, size: 20, color: v == 'good' ? Tokens.greenText : null),
        ),
        IconButton(
          tooltip: 'It went badly',
          onPressed: () => _rate(context, false),
          icon: Icon(v == 'bad' ? Icons.thumb_down : Icons.thumb_down_outlined, size: 20, color: v == 'bad' ? Tokens.redText : null),
        ),
      ],
    );
  }

  Future<void> _rate(BuildContext context, bool good) async {
    var note = '';
    if (!good) {
      final words = await _whatWentWrong(context);
      if (words == null) return; // Cancel: nothing sent
      note = words;
    }
    if (!context.mounted) return;
    HapticFeedback.mediumImpact();
    final err = await context.read<Session>().rate(task, good, note: note);
    if (err != null) HapticFeedback.heavyImpact();
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(err != null ? 'Not saved: $err' : good ? 'Noted: it went well' : 'Noted: it went badly')));
    }
  }

  static Future<String?> _whatWentWrong(BuildContext context) {
    // ponytail: not disposed: the dialog's closing animation still draws the field after pop returns; it has no listeners, GC takes it
    final c = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('What went wrong?'),
        content: TextField(
          controller: c,
          autofocus: true,
          maxLines: 3,
          maxLength: 300,
          decoration: const InputDecoration(hintText: 'Optional: what should it have done?'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, c.text.trim()), child: const Text('Send 👎')),
        ],
      ),
    );
  }
}

/// A step's sign and its colour, the window's: done, done but not seen to work (!), running, failed, stopped, still to come.
(String, Color) stepSign(Step step) => switch (step.status) {
      'done' => (step.verified == 'false' ? '!' : '✓', step.verified == 'false' ? Tokens.amber : Tokens.greenText),
      'running' => ('●', stateColor('running')),
      'failed' => ('✕', Tokens.redText),
      'stopped' => ('■', Tokens.textMuted), // stopped or interrupted under it (core/remote.py STEP_WORDS), not still to come
      _ => ('○', Tokens.textOff),
    };

class _StepLine extends StatelessWidget {
  const _StepLine({required this.step});
  final Step step;
  @override
  Widget build(BuildContext context) {
    final (glyph, color) = stepSign(step);
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 16, child: Text(glyph, style: TextStyle(color: color, fontWeight: FontWeight.w700))),
          Expanded(child: Text(step.words, style: t.bodySmall?.copyWith(color: Tokens.textNav))),
          if (step.took != null) Text('${step.took!.toStringAsFixed(1)} s', style: t.bodySmall),
        ],
      ),
    );
  }
}
