// What one of the owner's own agents asks can hold more than yes or no (docs/adr/0055): questions with options, and a note for the agent.
// The card and its buttons are approvals.dart's; here are only the parts in its scrolling middle.
import 'package:flutter/material.dart';

import '../core/models.dart';
import '../theme.dart';

/// What the owner picked and wrote for one ask, until it is answered or gone.
class AskDraft {
  final picks = <String, Set<String>>{}; // question → labels
  final own = <String, TextEditingController>{}; // question → their own words
  final note = TextEditingController();
  bool noteOpen = false;
  TextEditingController ownFor(String q) => own.putIfAbsent(q, TextEditingController.new);
  void dispose() {
    note.dispose();
    for (final c in own.values) {
      c.dispose();
    }
  }
}

/// Every question answered → {question: 'a, b, own words'}, joined as the PC does it; else null.
Map<String, String>? askAnswers(List<AskQuestion> qs, AskDraft? d) {
  if (d == null) return null;
  final out = <String, String>{};
  for (final q in qs) {
    final words = d.own[q.question]?.text.trim() ?? '';
    final all = [
      for (final (label, _) in q.options)
        if (d.picks[q.question]?.contains(label) ?? false) label,
      if (words.isNotEmpty) words,
    ];
    if (all.isEmpty) return null;
    out[q.question] = all.join(', ');
  }
  return out;
}

class AskQuestions extends StatelessWidget {
  const AskQuestions({super.key, required this.questions, required this.draft, required this.onChanged});
  final List<AskQuestion> questions;
  final AskDraft draft;
  final VoidCallback onChanged;

  void _pick(AskQuestion q, String label) {
    final has = draft.picks.putIfAbsent(q.question, () => {});
    if (q.multi) {
      has.contains(label) ? has.remove(label) : has.add(label);
    } else {
      has
        ..clear()
        ..add(label);
      draft.ownFor(q.question).clear(); // one answer: a pick or their own words
    }
    onChanged();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      for (final q in questions) ...[
        const SizedBox(height: 14),
        Text(q.question, style: t.titleMedium),
        if (q.multi) Text('Choose any that fit', style: t.labelSmall?.copyWith(color: Tokens.textNav)),
        for (final (label, about) in q.options) _option(t, q, label, about),
        const SizedBox(height: 8),
        TextField(
          controller: draft.ownFor(q.question),
          maxLength: 500,
          decoration: const InputDecoration(hintText: 'Your own answer', counterText: ''),
          onChanged: (words) {
            if (!q.multi && words.trim().isNotEmpty) draft.picks[q.question]?.clear();
            onChanged();
          },
        ),
      ],
    ]);
  }

  Widget _option(TextTheme t, AskQuestion q, String label, String about) {
    final on = draft.picks[q.question]?.contains(label) ?? false;
    final icon = q.multi
        ? (on ? Icons.check_box_rounded : Icons.check_box_outline_blank_rounded)
        : (on ? Icons.radio_button_checked_rounded : Icons.radio_button_unchecked_rounded);
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Semantics(
        button: true,
        selected: on,
        child: Material(
          color: on ? Tokens.button : Tokens.veil,
          borderRadius: BorderRadius.circular(12),
          child: InkWell(
            borderRadius: BorderRadius.circular(12),
            onTap: () => _pick(q, label),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 48),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                child: Row(children: [
                  Icon(icon, size: 20, color: on ? Tokens.text : Tokens.textNav),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
                      Text(label, style: t.bodyMedium),
                      if (about.isNotEmpty) Text(about, style: t.bodySmall?.copyWith(color: Tokens.textNav)),
                    ]),
                  ),
                ]),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// A few words for the agent. Enter sends nothing: Deny and Allow decide.
class AskNote extends StatelessWidget {
  const AskNote({super.key, required this.draft, required this.canNote, required this.onChanged});
  final AskDraft draft;
  final bool canNote;
  final VoidCallback onChanged;
  @override
  Widget build(BuildContext context) {
    if (!draft.noteOpen) {
      return TextButton.icon(
        onPressed: () {
          draft.noteOpen = true;
          onChanged();
        },
        icon: const Icon(Icons.edit_note_rounded, size: 20),
        label: const Text('Add a note'),
      );
    }
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: TextField(
        controller: draft.note,
        maxLength: 500,
        minLines: 1,
        maxLines: 4,
        decoration: InputDecoration(hintText: canNote ? 'Goes with your answer' : 'With Deny: what to do instead', counterText: ''),
        onChanged: (_) => onChanged(),
      ),
    );
  }
}
