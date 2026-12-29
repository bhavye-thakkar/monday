// A permission request the PC is waiting on (router.permit asked). One card, Allow or Deny, the risk word as the PC gave it.
// Only a phone whose approve capability is on can answer; otherwise the card says it is the PC's window that decides.
// Since 2026-12-02 a calm dark panel with an amber light (Coucou 0.9.1, MIT: Sheets.kt, ApprovalCard.swift). It stays above the pages, where
// it was: a sheet from the bottom would put Allow under a finger on its way to Send.
import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/device.dart';
import '../core/models.dart';
import '../core/prefs.dart';
import '../core/session.dart';
import '../theme.dart';
import 'ask_parts.dart';
import 'pet.dart';

const guardMs = 600;

/// A card that just came up can't be answered by a tap meant for what was there before it: for its first 600 ms a press does nothing (the
/// buttons look and stay as they are, and the next press counts). Kept by the request's id: the same request drawn again keeps its time
/// (Coucou 0.9.1, MIT: NotchViews.swift).
class AnswerGuard {
  static final _clock = Stopwatch()..start();
  static int Function() now = () => _clock.elapsedMilliseconds; // (a test sets its own: on a busy PC its taps came after the 600 ms)
  String? _id;
  int? _shown;
  void show(String id) {
    if (id == _id) return;
    _id = id;
    restart();
  }

  void restart() => _shown = now();
  bool get early => _shown == null || now() - _shown! < guardMs;
}

class ApprovalBanner extends StatefulWidget {
  const ApprovalBanner({super.key, required this.session});
  final Session session;
  @override
  State<ApprovalBanner> createState() => _ApprovalBannerState();
}

class _ApprovalBannerState extends State<ApprovalBanner> {
  Approval? _sending; // the one whose answer is on its way: its card stays (the PC's event may take it off the list before the reply comes)
  bool? _took; // what the PC took, allow or deny, while its check shows
  Timer? _done;
  String _last = ''; // the request that showed last
  final _guard = AnswerGuard();
  final _early = <int>{}; // the presses under way that began while the guard was up: they stay nothing, however late they end
  bool _top = true; // no page or sheet over the card
  final _drafts = <String, AskDraft>{}; // what the owner picked and wrote for an agent's ask, by its id: a redraw never clears it
  late final AppLifecycleListener _life;

  @override
  void initState() {
    super.initState();
    _life = AppLifecycleListener(onResume: _guard.restart); // back in the app: a card that came up meanwhile is new to the owner
  }

  @override
  void dispose() {
    _life.dispose();
    _done?.cancel();
    for (final d in _drafts.values) {
      d.dispose();
    }
    super.dispose();
  }

  Future<void> _decide(Approval a, bool allow) async {
    if (_early.isNotEmpty || _guard.early || _sending?.id == a.id) return; // too soon, or its answer is already on its way
    HapticFeedback.mediumImpact();
    setState(() {
      _sending = a;
      _took = null;
    });
    final no = allow && prefs.lockAllow && Device.android ? await _locked(a) : null;
    if (!mounted) return;
    if (no != null) {
      if (identical(_sending, a)) setState(() => _sending = null);
      if (no.isNotEmpty) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(no)));
      return; // (nothing was sent)
    }
    final d = _drafts[a.id];
    final err = await widget.session.decide(a, allow, answers: allow && a.questions.isNotEmpty ? askAnswers(a.questions, d) : null, note: d?.note.text.trim() ?? '');
    if (!mounted) return;
    final why = widget.session.noteWhy;
    if (err == null && why != null) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Answered, but your note did not go: $why')));
    if (identical(_sending, a)) {
      // (the owner may be answering the next one by now)
      setState(() {
        _sending = null;
        if (err == null) _took = allow; // (only now: the PC's own answer)
      });
    }
    if (err != null) {
      HapticFeedback.heavyImpact();
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Not answered: $err')));
      return;
    }
    _done?.cancel();
    _done = Timer(const Duration(milliseconds: 1400), () => setState(() => _took = null));
  }

  /// The phone's screen lock before an Allow, when the owner switched that on (Settings): null = it opened and the request still waits,
  /// else why nothing is sent ('' = they left it).
  Future<String?> _locked(Approval a) async {
    final words = a.what.replaceAll('\n', ' ');
    switch (await Device.confirmOwner('Allow this on the PC?', words.length > 120 ? '${words.substring(0, 119)}…' : words)) {
      case 'yes':
        return widget.session.approvals.any((x) => x.id == a.id) ? null : 'That request is already gone.';
      case 'none':
        return "This phone has no screen lock, so it can't allow here. Set one, or answer on the PC.";
      default:
        return '';
    }
  }

  @override
  Widget build(BuildContext context) {
    final waiting = widget.session.approvals;
    // another request never waits for the one just answered: it shows at once, and the check only when nothing else asks
    final a = waiting.isEmpty ? _sending : waiting.first;
    final took = waiting.isEmpty ? _took : null;
    _drafts.removeWhere((id, d) {
      final gone = id != a?.id && !waiting.any((x) => x.id == id);
      if (gone) WidgetsBinding.instance.addPostFrameCallback((_) => d.dispose()); // (its fields are still on the screen in this frame)
      return gone;
    });
    if (took == null && a != null) {
      _last = a.id;
      _guard.show(a.id);
    }
    final top = ModalRoute.isCurrentOf(context) ?? true;
    if (top && !_top) _guard.restart(); // what lay over the card is gone: a request that came up under it is new to the owner
    _top = top;
    final Widget card;
    if (took != null) {
      card = _Took(allowed: took);
    } else if (a != null) {
      card = LayoutBuilder(builder: (context, box) => _ask(context, a, waiting.isEmpty ? 0 : waiting.length - 1, box.maxHeight));
    } else {
      card = const SizedBox(width: double.infinity);
    }
    if (MediaQuery.disableAnimationsOf(context)) return card;
    return AnimatedSize(
      key: ValueKey(_last), // a new request has its whole height, and its buttons, from the first frame; only leaving glides
      duration: const Duration(milliseconds: 320),
      curve: Curves.easeOutCubic,
      alignment: Alignment.topCenter,
      child: TweenAnimationBuilder<double>(
        key: ValueKey(took != null ? 'took' : a?.id ?? ''),
        tween: Tween(begin: 0, end: 1),
        duration: const Duration(milliseconds: 500),
        curve: const SpringCurve(157.9, 0.7, 0.5),
        builder: (_, v, child) => Opacity(opacity: v.clamp(0, 1), child: Transform.scale(scale: 0.96 + 0.04 * v, alignment: Alignment.topCenter, child: child)),
        child: card,
      ),
    );
  }

  Widget _ask(BuildContext context, Approval a, int more, double left) {
    final t = Theme.of(context).textTheme;
    final can = widget.session.hello?.canApprove ?? false;
    final draft = a.ask ? _drafts.putIfAbsent(a.id, AskDraft.new) : null;
    final ready = a.questions.isEmpty || askAnswers(a.questions, draft) != null;
    // a note goes with a yes only where the PC can pass it on; else the owner clears it or says no
    final noteStops = a.ask && !a.canNote && draft!.note.text.trim().isNotEmpty;
    final at = a.what.indexOf(': '); // "Run a command: command: npm test": what it is, then exactly what (core/remote.py _approval)
    final title = at < 0 ? a.what : a.what.substring(0, at);
    // what the keyboard leaves (the Scaffold hides it from its body's MediaQuery; the Shell rebuilds this when it comes and goes), and what
    // the Shell leaves over a message box: 12 under the card and its edge are not the card's room
    final view = MediaQuery.sizeOf(context).height - MediaQueryData.fromView(View.of(context)).viewInsets.bottom;
    final room = math.min(view * 0.46, math.max(0.0, left - 14));
    final tight = room < MediaQuery.textScalerOf(context).scale(13) * 17; // the buttons and as much of what is asked as fits
    final who = widget.session.agents.where((x) => a.taskId != null && x.taskId == a.taskId).firstOrNull;
    final head = Row(children: [
      Pal(Mood.asking, size: tight ? 48 : 76, color: palColor(who?.kind ?? '')),
      const SizedBox(width: 12),
      Expanded(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Text(a.ask ? '${a.agent ?? 'An agent'} asks' : 'Monday asks', style: t.bodySmall?.copyWith(color: Tokens.amber, fontWeight: FontWeight.w600)),
            _RiskChip(a.risk),
            if (more > 0) Text('+$more more', style: t.labelSmall?.copyWith(color: Tokens.amber)),
          ]),
          const SizedBox(height: 4),
          Text(title, style: title.length > 80 ? t.titleMedium : t.titleLarge),
        ]),
      ),
    ]);
    final words = [
      if (at >= 0)
        Container(
          width: double.infinity,
          margin: const EdgeInsets.only(top: 10),
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(color: Tokens.veil, borderRadius: BorderRadius.circular(12)),
          child: Text(a.what.substring(at + 2), style: Tokens.mono),
        ),
      if (a.flags.isNotEmpty) ...[
        const SizedBox(height: 8),
        Text('Worth a second look: ${a.flags.join(', ')}', style: t.bodySmall?.copyWith(color: Tokens.amber)),
      ],
      if (a.place.isNotEmpty) ...[
        const SizedBox(height: 8),
        Text(a.place, style: t.bodySmall?.copyWith(color: Tokens.textNav)),
      ],
      if (a.questions.isNotEmpty) AskQuestions(questions: a.questions, draft: draft!, onChanged: () => setState(() {})),
      if (a.ask && a.questions.isEmpty) AskNote(draft: draft!, canNote: a.canNote, onChanged: () => setState(() {})),
      if (a.taskId != null) ...[
        const SizedBox(height: 8),
        Text('Task ${a.taskId}${a.agent != null ? ' · ${a.agent}' : ''}', style: t.bodySmall?.copyWith(color: Tokens.textNav)),
      ],
    ];
    return Padding(
      key: ValueKey(a.id), // another request is another card: a press begun on the one before never ends on it
      padding: const EdgeInsets.fromLTRB(Tokens.gutter, 0, Tokens.gutter, 12),
      child: WashCard(
        tint: Tokens.tintAsk,
        child: ConstrainedBox(
          // a long request scrolls; Deny and Allow never leave the screen
          constraints: BoxConstraints(maxHeight: room),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Flexible(
                  child: _Words(
                    key: ValueKey(a.id),
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [head, ...words]),
                  ),
                ),
                const SizedBox(height: 12),
                if (can)
                  Listener(
                    onPointerDown: (e) {
                      if (_guard.early) _early.add(e.pointer);
                    },
                    onPointerUp: (e) => scheduleMicrotask(() => _early.remove(e.pointer)), // (after the button's own tap)
                    onPointerCancel: (e) => _early.remove(e.pointer),
                    child: ListenableBuilder(
                      listenable: prefs,
                      builder: (context, _) {
                        final lock = prefs.lockAllow && Device.android; // as _decide: what the press will do
                        return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Row(
                            children: [
                              Expanded(child: Pressable(child: OutlinedButton(onPressed: () => _decide(a, false), child: FittedBox(fit: BoxFit.scaleDown, child: Text(a.plan ? 'Change plan' : 'Deny'))))),
                              const SizedBox(width: 10),
                              Expanded(
                                child: Pressable(
                                  child: FilledButton(
                                    onPressed: ready && !noteStops ? () => _decide(a, true) : null,
                                    child: FittedBox(
                                      fit: BoxFit.scaleDown, // (one line at any text size)
                                      child: Row(mainAxisSize: MainAxisSize.min, children: [
                                        if (lock) ...[const Icon(Icons.lock_outline_rounded, size: 18), const SizedBox(width: 8)],
                                        Text(a.questions.isNotEmpty ? 'Send' : 'Allow'),
                                      ]),
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                          if (lock && !tight)
                            Padding(
                              padding: const EdgeInsets.only(top: 10),
                              child: Text("Allow asks for this phone's screen lock. Deny does not.", style: t.labelSmall?.copyWith(color: Tokens.textNav)),
                            ),
                        ]);
                      },
                    ),
                  )
                else
                  Text('Approving from this phone is switched off on the PC. Answer in Monday\'s window.', style: t.bodySmall?.copyWith(color: Tokens.amber)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// What is asked, whole: longer than its card it scrolls, and the bar beside it stays, so nobody allows words they didn't know were there.
class _Words extends StatefulWidget {
  const _Words({super.key, required this.child});
  final Widget child;
  @override
  State<_Words> createState() => _WordsState();
}

class _WordsState extends State<_Words> {
  final _scroll = ScrollController();

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) =>
      Scrollbar(controller: _scroll, thumbVisibility: true, child: SingleChildScrollView(controller: _scroll, child: widget.child));
}

/// The PC took the answer and nothing else asks: a ring and a check that draw themselves, or a red cross, for a moment.
class _Took extends StatelessWidget {
  const _Took({required this.allowed});
  final bool allowed;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(Tokens.gutter, 0, Tokens.gutter, 12),
      child: WashCard(
        tint: allowed ? Tokens.tintDone : Tokens.tintFailed,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Row(children: [
            if (allowed) const DrawnCheck() else Icon(Icons.cancel_rounded, size: 34, color: Tokens.redText),
            const SizedBox(width: 12),
            Expanded(
              child: Semantics(
                liveRegion: true,
                child: Text(allowed ? 'Allowed' : 'Denied', style: t.titleMedium), // (the sign has the colour: green words on the green light can't be read)
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

/// A green ring draws itself, then the check in it (Coucou 0.9.1, MIT: AppleStyle.swift DrawnCheckmark).
class DrawnCheck extends StatelessWidget {
  const DrawnCheck({super.key, this.size = 34});
  final double size;
  @override
  Widget build(BuildContext context) => TweenAnimationBuilder<double>(
        tween: Tween(begin: MediaQuery.disableAnimationsOf(context) ? 0.65 : 0, end: 0.65),
        duration: const Duration(milliseconds: 650),
        builder: (_, s, __) => CustomPaint(size: Size.square(size), painter: _Check(s)),
      );
}

class _Check extends CustomPainter {
  const _Check(this.s);
  final double s; // seconds since it began: the ring takes 0.45, the check 0.3 from 0.35
  @override
  void paint(Canvas canvas, Size size) {
    double part(double from, double over) => Curves.easeOut.transform(((s - from) / over).clamp(0.0, 1.0));
    final d = size.width;
    final pen = Paint()
      ..color = Tokens.greenText
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..strokeWidth = d * 0.07;
    canvas.drawArc((Offset.zero & size).deflate(d * 0.035), -1.5708, 6.2832 * part(0, 0.45), false, pen);
    final r = (Offset.zero & size).deflate(d * 0.28);
    final tick = (Path()
          ..moveTo(r.left, r.center.dy + r.height * 0.05)
          ..lineTo(r.left + r.width * 0.38, r.bottom - r.height * 0.12)
          ..lineTo(r.right, r.top + r.height * 0.12))
        .computeMetrics()
        .first;
    canvas.drawPath(tick.extractPath(0, tick.length * part(0.35, 0.3)), pen..strokeWidth = d * 0.08);
  }

  @override
  bool shouldRepaint(_Check old) => old.s != s;
}

class _RiskChip extends StatelessWidget {
  const _RiskChip(this.risk);
  final String risk;
  @override
  Widget build(BuildContext context) {
    final high = risk.toUpperCase() == 'HIGH';
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: high ? Tokens.redBg : Tokens.button,
        borderRadius: BorderRadius.circular(Tokens.radiusChip),
        border: high ? Border.all(color: Tokens.red) : null,
      ),
      child: Text(risk.isEmpty ? 'Risk ?' : said(risk), style: Theme.of(context).textTheme.labelSmall?.copyWith(color: high ? Tokens.redText : Tokens.text)),
    );
  }
}
