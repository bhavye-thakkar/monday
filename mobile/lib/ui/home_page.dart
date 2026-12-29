// Home, the page the app opens on (2026-12-02; the look follows Coucou 0.9.1's phone, MIT: HomePanel.kt, UsagePanel.kt, RecapPanel.kt): a
// panel hanging from the top of the phone (its first line, the connection, is the Shell's) with who is working and what they do now, in the
// light of the real state; the others; a new task and the way to the Agents and Services pages; then the numbers the PC holds: the plan
// limits, this week, the last decisions (GET /remote/home). Only what the PC said, with its time; a part it didn't give isn't there.
import 'dart:async';

import 'package:flutter/material.dart' hide Step;
import 'package:provider/provider.dart';

import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';
import 'agents_page.dart';
import 'chat_page.dart' show plainWords, whenWords;
import 'clips_page.dart';
import 'decisions_page.dart';
import 'files_page.dart';
import 'mcp_page.dart';
import 'media_card.dart';
import 'new_task_sheet.dart';
import 'notes_page.dart';
import 'pet.dart';
import 'screen_page.dart';
import 'tasks_page.dart' show TaskScreen;

/// The one shown big: the one picked while it is still there, else the most urgent. A failed one stands after one at work: the PC keeps its
/// row for ten minutes, and it must not cover who works now.
AgentRow? heroOf(List<AgentRow> rows, String? picked) {
  for (final is_ in <bool Function(AgentRow)>[
    (a) => a.id == picked,
    (a) => a.waitingForApproval,
    (a) => a.state == 'working',
    (a) => a.state == 'failed',
    (a) => a.state == 'done',
    (a) => true,
  ]) {
    final a = rows.where(is_).firstOrNull;
    if (a != null) return a;
  }
  return null;
}

/// What it does now, in the PC's words.
String agentLine(Session s, AgentRow a) {
  final ask = a.waitingForApproval && a.taskId != null ? s.approvals.where((x) => x.taskId == a.taskId).firstOrNull : null;
  if (ask != null) return ask.what;
  return switch (a.state) {
    'done' => plainWords((a.result ?? '').trim().split('\n').first),
    'failed' => a.error ?? '',
    'working' => a.step.isNotEmpty ? a.step : (s.tasks[a.taskId]?.now.isNotEmpty ?? false ? s.tasks[a.taskId]!.now : 'Working…'),
    _ => a.step,
  };
}

class HomePage extends StatefulWidget {
  const HomePage({super.key, required this.open});
  final ValueChanged<String> open; // another tab, by its name
  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  String? _picked; // the agent tapped (until it is gone)
  final _sound = GlobalKey<MediaCardState>();

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final hero = heroOf(s.agents, _picked);
    final others = s.agents.where((a) => a.id != hero?.id).toList();
    final h = s.home;
    final can = s.hello?.canControl ?? false;
    return RefreshIndicator(
      color: Tokens.orange,
      onRefresh: () => Future.wait([s.refreshAgents(), s.refreshHome(), if (_sound.currentState case final m?) m.load()]),
      child: ListView(
        padding: EdgeInsets.only(bottom: 16 + MediaQuery.paddingOf(context).bottom),
        children: [
          _Panel(hero),
          const SizedBox(height: 12),
          if (others.isNotEmpty) ...[
            _in(Card(
              clipBehavior: Clip.antiAlias,
              child: Column(children: [
                for (final (i, a) in others.indexed) ...[
                  if (i > 0) const Divider(),
                  _OtherAgent(a, onTap: () => setState(() => _picked = a.id)),
                ],
              ]),
            )),
            const SizedBox(height: 12),
          ],
          _in(Card(
            clipBehavior: Clip.antiAlias,
            child: Column(children: [
              if (s.online && can && (h?.canUnlock ?? false)) ...[
                _go('Unlock my PC', 'It is locked now', Icons.lock_open_rounded, _unlock),
                const Divider(),
              ],
              if (s.online && can)
                _go('New task', 'Say what, in which project, and who', Icons.add_rounded, () async {
                  final sent = await newTask(context);
                  if (sent) widget.open('Chat'); // where the message, its card and any question appear as ever
                })
              else if (s.online)
                Padding(
                  padding: const EdgeInsets.all(16),
                  child: Text('Sending prompts from this phone is switched off on the PC.', style: Theme.of(context).textTheme.bodySmall),
                ),
              if (s.online) const Divider(),
              _go('Agents', s.agents.isEmpty ? 'None at work now' : 'All ${s.agents.length}, with their steps and tools', Icons.smart_toy_outlined, () => _push(const AgentsPage())),
              const Divider(),
              _go('Services', 'What Monday is connected to, and its tools', Icons.extension_outlined, s.online ? () => _push(const McpPage.services()) : null),
              const Divider(),
              _go('Clipboard', 'What you copied on the PC, and text for it', Icons.content_paste_rounded, s.online ? () => _push(const ClipsPage()) : null),
              const Divider(),
              _go('Notes', 'Read them, change them, write a new one', Icons.sticky_note_2_outlined, s.online ? () => _push(const NotesPage()) : null),
              const Divider(),
              _go('Files on the PC', 'What Monday made, and your folders', Icons.folder_outlined, s.online ? () => _push(const FilesPage()) : null),
            ]),
          )),
          if (s.online && can) _in(MediaCard(key: _sound)),
          if (h != null && h.usage.isNotEmpty) ...[
            _in(homeHead(context, 'Plan limits')),
            _in(Card(
              child: Column(children: [
                for (final (i, c) in h.usage.indexed) ...[if (i > 0) const Divider(), _Plan(c)],
              ]),
            )),
          ],
          if (h?.week != null) ...[_in(homeHead(context, 'This week', trailing: 'as of ${whenWords(h!.at)}')), _in(_Week(h))],
          if (h?.decisions?.isNotEmpty ?? false) ...[
            _in(homeHead(context, 'Recent decisions', onAll: () => _push(const DecisionsPage()))),
            _in(Card(
              clipBehavior: Clip.antiAlias,
              child: Column(children: [
                for (final (i, d) in h!.decisions!.indexed) ...[
                  if (i > 0) const Divider(),
                  DecisionRow(d, onTap: () => _push(const DecisionsPage())),
                ],
              ]),
            )),
          ],
        ],
      ),
    );
  }

  /// The PC opened from here (docs/adr/0072): asked once more, as a pocket can tap too; the words go the way of any other, and the answer stands in the chat.
  Future<void> _unlock() async {
    final s = context.read<Session>();
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Unlock your PC?'),
        content: const Text('Its screen opens for whoever is in front of it.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Unlock')),
        ],
      ),
    );
    if (yes != true || !mounted) return;
    unawaited(s.send('unlock my PC'));
    widget.open('Chat');
  }

  /// Everything under the panel keeps the page's gutter.
  Widget _in(Widget part) => Padding(padding: const EdgeInsets.symmetric(horizontal: Tokens.gutter), child: part);

  Widget _go(String title, String line, IconData icon, VoidCallback? onTap) => ListTile(
        leading: Icon(icon, size: 22),
        title: Text(title),
        subtitle: Text(line),
        trailing: const Icon(Icons.chevron_right_rounded),
        onTap: onTap,
      );

  void _push(Widget page) => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => page));
}

/// A part's title over its card, with its time or the way to all of it at the right.
Widget homeHead(BuildContext context, String title, {String? trailing, VoidCallback? onAll}) {
  final t = Theme.of(context).textTheme;
  return Padding(
    padding: onAll == null ? const EdgeInsets.fromLTRB(4, 20, 4, 8) : const EdgeInsets.fromLTRB(4, 6, 0, 0), // (See all: 48 to touch)
    child: Row(children: [
      Expanded(child: Semantics(header: true, child: Text(title, style: t.labelSmall))),
      if (trailing != null) Text(trailing, style: t.labelSmall?.copyWith(fontWeight: FontWeight.w400)),
      if (onAll != null)
        TextButton(
          onPressed: onAll,
          style: TextButton.styleFrom(foregroundColor: Tokens.textMuted, textStyle: t.labelSmall, padding: const EdgeInsets.symmetric(horizontal: 4)),
          child: const Text('See all'),
        ),
    ]),
  );
}

/// How high the Shell's line over the panel is (the two are one panel: one light).
const homeLine = 36.0;

/// The panel hanging from the top of the phone, round at its bottom only, with the light of the state of who is in it.
class _Panel extends StatelessWidget {
  const _Panel(this.a);
  final AgentRow? a;

  static const _round = BorderRadius.vertical(bottom: Radius.circular(30));

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final a = this.a, still = MediaQuery.disableAnimationsOf(context);
    return DecoratedBox(
      position: DecorationPosition.foreground,
      decoration: ShapeDecoration(shape: _Hem(Tokens.sheetEdge)),
      child: ClipRRect(
        borderRadius: _round,
        child: ColoredBox(
          color: Tokens.hero,
          child: Wash(
            tint: (a == null ? null : tintOf(a.waitingForApproval ? 'waiting' : a.state)) ?? Tokens.tintRest,
            dark: 0.5,
            above: homeLine + MediaQuery.viewPaddingOf(context).top,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 18),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                // another agent comes up as a card does: it grows into place
                AnimatedSwitcher(
                  duration: still ? Duration.zero : const Duration(milliseconds: 500),
                  reverseDuration: still ? Duration.zero : const Duration(milliseconds: 120),
                  layoutBuilder: (now, old) => Stack(alignment: Alignment.topLeft, children: [...old, if (now != null) now]),
                  transitionBuilder: (child, v) => FadeTransition(
                    opacity: CurvedAnimation(parent: v, curve: const Interval(0, 0.5)),
                    child: ScaleTransition(
                        scale: Tween(begin: 0.94, end: 1.0).animate(CurvedAnimation(parent: v, curve: const SpringCurve(157.9, 0.8, 0.5))), alignment: Alignment.centerLeft, child: child),
                  ),
                  child: a == null ? _None(s, key: const ValueKey('none')) : _Hero(a, key: ValueKey(a.id)),
                ),
                const SizedBox(height: 8),
                Row(children: [
                  if (a?.taskId == null)
                    const Spacer()
                  else
                    Expanded(
                      child: Align(
                        alignment: Alignment.centerLeft,
                        child: Pressable(
                          child: OutlinedButton.icon(
                            onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => TaskScreen(taskId: a!.taskId!))),
                            icon: const Icon(Icons.chevron_right_rounded, size: 20),
                            label: const Text('Details'),
                          ),
                        ),
                      ),
                    ),
                  PcButtons(s),
                ]),
              ]),
            ),
          ),
        ),
      ),
    );
  }
}

/// The thin edge of the panel's sides and bottom; its top is the screen's.
class _Hem extends OutlinedBorder {
  const _Hem(this.color);
  final Color color;
  @override
  OutlinedBorder copyWith({BorderSide? side}) => this;
  @override
  ShapeBorder scale(double t) => this;
  @override
  Path getOuterPath(Rect rect, {TextDirection? textDirection}) => Path()..addRect(rect);
  @override
  Path getInnerPath(Rect rect, {TextDirection? textDirection}) => getOuterPath(rect);
  @override
  void paint(Canvas canvas, Rect rect, {TextDirection? textDirection}) {
    final r = rect.deflate(0.5);
    canvas.drawPath(
        Path()
          ..moveTo(r.left, rect.top)
          ..lineTo(r.left, r.bottom - 30)
          ..arcToPoint(Offset(r.left + 30, r.bottom), radius: const Radius.circular(30), clockwise: false)
          ..lineTo(r.right - 30, r.bottom)
          ..arcToPoint(Offset(r.right, r.bottom - 30), radius: const Radius.circular(30), clockwise: false)
          ..lineTo(r.right, rect.top),
        Paint()
          ..style = PaintingStyle.stroke
          ..shader = LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: [color.withValues(alpha: 0), color], stops: const [0, 0.5])
              .createShader(rect)); // (it begins softly: over it the connection's line has none)
  }
}

/// The way to the PC's screen, and Retry while it is out of reach: in Home's panel, and beside every other page's title.
class PcButtons extends StatelessWidget {
  const PcButtons(this.s, {super.key});
  final Session s;
  @override
  Widget build(BuildContext context) => Row(mainAxisSize: MainAxisSize.min, children: [
        if (s.online)
          IconButton(
            tooltip: "The PC's screen",
            padding: const EdgeInsets.all(4),
            onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const ScreenPage())),
            icon: const RoundIcon(Icons.desktop_windows_outlined),
          ),
        if (s.state != Connection.connected && s.state != Connection.authRequired)
          IconButton(
            tooltip: 'Retry now',
            padding: const EdgeInsets.all(4),
            onPressed: s.retryNow,
            icon: const RoundIcon(Icons.refresh_rounded),
          ),
      ]);
}

/// Nobody at work: the pal sleeps.
class _None extends StatelessWidget {
  const _None(this.s, {super.key});
  final Session s;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final (title, line) = noAgentWords(s);
    return SizedBox(
      width: double.infinity,
      child: Column(children: [
        const Pal(Mood.asleep, size: 112),
        const SizedBox(height: 4),
        Text(title, textAlign: TextAlign.center, style: t.titleLarge),
        const SizedBox(height: 4),
        Text(line, textAlign: TextAlign.center, style: t.bodySmall),
      ]),
    );
  }
}

class _Hero extends StatelessWidget {
  const _Hero(this.a, {super.key});
  final AgentRow a;
  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final t = Theme.of(context).textTheme;
    final (word, _) = agentWord(a);
    // what it asks stands in the card over it, whole
    final line = a.waitingForApproval && a.taskId != null && s.approvals.firstOrNull?.taskId == a.taskId ? '' : agentLine(s, a);
    final total = a.progressTotal ?? 0;
    final big = MediaQuery.textScalerOf(context).scale(10) > 14; // big text: the words need the pal's room
    return MergeSemantics(
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Pal(moodOf(a.waitingForApproval ? 'waiting' : a.state), size: big ? 72 : 108, color: palColor(a.kind)),
          const SizedBox(width: 14),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(a.name.isEmpty ? a.id : a.name, style: t.titleLarge, maxLines: 2, overflow: TextOverflow.ellipsis),
              const SizedBox(height: 2),
              Text([said(a.kind), if (a.taskId != null) a.taskId!].where((w) => w.isNotEmpty).join(' · '), style: t.bodySmall),
              const SizedBox(height: 6),
              Text(word, style: t.titleMedium),
              if (line.isNotEmpty) ...[
                const SizedBox(height: 2),
                Text(line, maxLines: 3, overflow: TextOverflow.ellipsis, style: t.bodySmall?.copyWith(color: a.state == 'failed' ? Tokens.redText : Tokens.textNav)),
              ],
            ]),
          ),
        ]),
        if (total > 0) ...[
          const SizedBox(height: 12),
          FillBar((a.progressDone ?? 0) / total, color: stateColor('running')),
          const SizedBox(height: 4),
          Text('${a.progressDone ?? 0} of $total', style: t.bodySmall?.copyWith(color: Tokens.textNav)),
          const SizedBox(height: 4),
        ],
      ]),
    );
  }
}

/// Another agent: its small pal, its name, its state and what it does in grey, and the state's dot.
class _OtherAgent extends StatelessWidget {
  const _OtherAgent(this.a, {required this.onTap});
  final AgentRow a;
  final VoidCallback onTap;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final (word, c) = agentWord(a);
    final line = agentLine(context.watch<Session>(), a);
    return Semantics(
      button: true,
      child: InkWell(
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 64),
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
          child: Row(children: [
            Pal(moodOf(a.waitingForApproval ? 'waiting' : a.state), size: 40, color: palColor(a.kind), badge: false),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(a.name.isEmpty ? a.id : a.name, style: t.labelLarge, maxLines: 2, overflow: TextOverflow.ellipsis),
                Text([word, if (line.isNotEmpty) line].join(' · '), style: t.bodySmall, maxLines: 2, overflow: TextOverflow.ellipsis),
              ]),
            ),
            const SizedBox(width: 12),
            Dot(c),
          ]),
        ),
      ),
    );
  }
}

/// One tool's plan limits: a bar only where the tool gave a %, the words always.
class _Plan extends StatelessWidget {
  const _Plan(this.c);
  final PlanCard c;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        SizedBox(
          width: double.infinity,
          child: Wrap(alignment: WrapAlignment.spaceBetween, crossAxisAlignment: WrapCrossAlignment.center, spacing: 12, children: [
            Text([c.name, if (c.plan.isNotEmpty) said(c.plan)].join(' · '), style: t.titleMedium),
            Text([if (c.status != 'ok' && c.windows.isNotEmpty) c.words, if (c.age.isNotEmpty) c.age].join(' · '), style: t.bodySmall),
          ]),
        ),
        if (c.windows.isEmpty) Padding(padding: const EdgeInsets.only(top: 4), child: Text(c.note.isEmpty ? c.words : c.note, style: t.bodySmall)),
        for (final w in c.windows) ...[
          const SizedBox(height: 10),
          SizedBox(
            width: double.infinity,
            child: Wrap(alignment: WrapAlignment.spaceBetween, spacing: 12, children: [Text(w.name), Text(w.value)]),
          ),
          if (w.used != null) ...[
            const SizedBox(height: 4),
            ExcludeSemantics(child: FillBar(w.used! / 100, color: switch (w.heat) { 'full' => Tokens.redText, 'high' => Tokens.amber, _ => Tokens.greenText })),
          ],
          const SizedBox(height: 4),
          Text(w.resets, style: t.bodySmall),
        ],
      ]),
    );
  }
}

class _Week extends StatelessWidget {
  const _Week(this.h);
  final HomeInfo h;

  static String _worked(num s) {
    final m = (s / 60).round();
    return m < 60 ? '$m min' : '${m ~/ 60} h ${m % 60} min';
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    String cell(Map<String, dynamic>? of, String key) {
      final v = of?[key];
      return v is! num ? '' : key == 'worked_s' ? _worked(v) : '$v'; // (not said by the PC: left empty, never a 0)
    }

    Widget right(String words, TextStyle? style) => Expanded(flex: 2, child: Text(words, textAlign: TextAlign.right, style: style));
    final rows = [
      for (final (label, key) in const [('Tasks done', 'done'), ('Tasks failed', 'failed'), ('Worked', 'worked_s'), ('Allowed', 'granted'), ('Denied', 'denied')])
        if (cell(h.week, key).isNotEmpty) (label, cell(h.today, key), cell(h.week, key)),
    ];
    final asked = cell(h.week, 'requests'), today = cell(h.today, 'requests');
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          // the week's first number big, as a service's card has its own (ServicesPanel.kt)
          if (asked.isNotEmpty) ...[
            Text('$asked request${asked == '1' ? '' : 's'}', style: t.titleLarge),
            if (today.isNotEmpty) Text('$today today', style: t.bodySmall),
            const SizedBox(height: 10),
          ],
          Row(children: [const Expanded(flex: 3, child: SizedBox.shrink()), right('Today', t.labelSmall), right('Week', t.labelSmall)]),
          for (final (label, today, week) in rows)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: MergeSemantics(
                child: Row(children: [Expanded(flex: 3, child: Text(label, style: t.bodyMedium)), right(today, t.bodySmall), right(week, t.bodyMedium)]),
              ),
            ),
        ]),
      ),
    );
  }
}
