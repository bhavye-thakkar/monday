// Short prompts as chips over the message box (2026-12-02; Coucou 0.9.1, MIT: InstructionComposer.swift). A tap puts the words in the box and
// never sends; "Keep" saves what is written as a chip; a long press takes one away.
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';

import '../core/prefs.dart';
import '../theme.dart';

/// [words] in the box: alone in an empty one, else on a new line after what is there.
void addWords(TextEditingController box, String words) {
  final was = box.text.trimRight();
  final text = was.isEmpty ? words : '$was\n$words';
  box.value = TextEditingValue(text: text, selection: TextSelection.collapsed(offset: text.length));
}

class QuickReplies extends StatelessWidget {
  const QuickReplies({super.key, required this.box, required this.focus});
  final TextEditingController box;
  final FocusNode focus;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: Listenable.merge([box, focus, prefs]),
        builder: (context, _) {
          final typed = box.text.trim(), all = prefs.quickReplies;
          final keep = typed.isNotEmpty && typed.length <= kQuickLength && all.length < kQuickMost && !all.contains(typed);
          if (typed.isNotEmpty && !focus.hasFocus || all.isEmpty && !keep) return const SizedBox.shrink();
          return SizedBox(
            height: 48,
            child: ListView(
              scrollDirection: Axis.horizontal,
              padding: const EdgeInsets.symmetric(horizontal: Tokens.gutter),
              children: [
                if (keep) _chip(context, 'Keep', () => prefs.setQuickReplies([typed, ...all]), icon: Icons.add_rounded),
                for (final q in all)
                  _chip(context, q, () {
                    HapticFeedback.selectionClick();
                    addWords(box, q);
                    focus.requestFocus();
                  }, remove: () => _remove(context, q)),
              ],
            ),
          );
        },
      );

  void _remove(BuildContext context, String q) {
    final at = prefs.quickReplies.indexOf(q);
    if (at < 0) return;
    HapticFeedback.mediumImpact();
    prefs.setQuickReplies([...prefs.quickReplies]..removeAt(at));
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      duration: const Duration(seconds: 5),
      content: const Text('Removed'),
      action: SnackBarAction(
        label: 'Undo',
        onPressed: () {
          final now = prefs.quickReplies;
          if (!now.contains(q)) prefs.setQuickReplies([...now]..insert(math.min(at, now.length), q));
        },
      ),
    ));
  }
}

/// The answers to the question Monday asked last (2026-12-28): a tap sends one, as a button on the PC does.
class AnswerChips extends StatelessWidget {
  const AnswerChips({super.key, required this.options, required this.onPick});
  final List<String> options;
  final ValueChanged<String> onPick;

  @override
  Widget build(BuildContext context) => SizedBox(
        height: 48,
        child: ListView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: Tokens.gutter),
          children: [
            for (final o in options)
              _chip(context, o, () {
                HapticFeedback.mediumImpact();
                onPick(o);
              }),
          ],
        ),
      );
}

/// 40 high to see, 48 to touch.
Widget _chip(BuildContext context, String words, VoidCallback onTap, {IconData? icon, VoidCallback? remove}) => Padding(
      padding: const EdgeInsets.only(right: 6),
      child: Semantics(
        button: true,
        customSemanticsActions: remove == null ? null : {const CustomSemanticsAction(label: 'Remove'): remove},
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onTap,
          onLongPress: remove,
          child: Center(
            child: Pressable(
              child: Container(
                height: 40,
                padding: const EdgeInsets.symmetric(horizontal: 14),
                constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.75),
                decoration: BoxDecoration(color: Tokens.card, borderRadius: BorderRadius.circular(Tokens.radiusChip), border: Border.all(color: Tokens.chipEdge)),
                child: Row(mainAxisSize: MainAxisSize.min, children: [
                  if (icon != null) ...[Icon(icon, size: 16, color: Tokens.text), const SizedBox(width: 4)],
                  Flexible(
                    child: Text(words.replaceAll('\n', ' '),
                        maxLines: 1, overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.bodySmall?.copyWith(color: Tokens.text, fontWeight: FontWeight.w500)),
                  ),
                ]),
              ),
            ),
          ),
        ),
      ),
    );
