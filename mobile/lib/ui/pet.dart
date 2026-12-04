// Monday's own pal on the phone (2026-12-02): the desktop banner's blob (app/core/qtkit.py PetArt._blob and _face) in the same 100 x 100 box:
// a rounded body, two round eyes, a small smile, cheeks; on Monday itself its witch's hat (the notch's Wisp), on an agent's a green sprout. Its face and its badge say the real state, as the words beside it do (so it is
// silent for a screen reader). It breathes and blinks slowly; with motion off, or on a page out of sight, it stands still.
import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../theme.dart';

/// Its face: what it is asleep for, or the state a word of the PC's stands for.
enum Mood { idle, working, asking, done, failed, asleep }

Mood moodOf(String state) {
  final c = stateColor(state);
  if (c == Tokens.blue) return Mood.working;
  if (c == Tokens.amber) return Mood.asking;
  if (c == Tokens.redText) return Mood.failed;
  if (c == Tokens.greenText) return Mood.done;
  return Mood.idle;
}

/// The colour of an agent's pal by its kind, or by a task's own agent (the desktop's own pal colours, qtkit.py PALS); Monday itself is white.
Color palColor(String kind) => switch (kind) {
      'coder' || 'codex' || 'claude_code' || 'gemini_cli' || 'kilo' || 'grok_build' => const Color(0xFF8B6CF0),
      'computer' => const Color(0xFF3CD6E0),
      'research' => const Color(0xFFE865C0),
      'bot' => const Color(0xFFF0954A),
      'watched' => const Color(0xFF9AA0A6),
      _ => const Color(0xFFF6F7F9),
    };

class Pal extends StatelessWidget {
  const Pal(this.mood, {super.key, this.size = 108, this.color = const Color(0xFFF6F7F9), this.badge = true});
  final Mood mood;
  final double size;
  final Color color;
  final bool badge;

  @override
  Widget build(BuildContext context) {
    final moves = TickerMode.of(context) && !MediaQuery.disableAnimationsOf(context);
    return ExcludeSemantics(
      child: RepaintBoundary(
        child: CustomPaint(size: Size.square(size), painter: PalPainter(mood, color, moves ? beat : null, badge: badge, light: Tokens.light)),
      ),
    );
  }
}

/// The one clock of every pal in sight, 15 times a second: it runs only while one listens and the app is on the screen.
final beat = Beat._();

class Beat extends ChangeNotifier {
  Beat._();
  static const _step = Duration(milliseconds: 66);
  Timer? _timer;
  AppLifecycleListener? _life;
  double now = 0; // seconds
  bool get runs => _timer != null;

  void _go() {
    if (!hasListeners) return;
    _timer ??= Timer.periodic(_step, (_) {
      now += 0.066;
      notifyListeners();
    });
  }

  void _stop() {
    _timer?.cancel();
    _timer = null;
  }

  @override
  void addListener(VoidCallback listener) {
    super.addListener(listener);
    _life ??= AppLifecycleListener(onHide: _stop, onShow: _go);
    _go();
  }

  @override
  void removeListener(VoidCallback listener) {
    super.removeListener(listener);
    if (!hasListeners) _stop();
  }
}

class PalPainter extends CustomPainter {
  const PalPainter(this.mood, this.color, this.clock, {this.badge = true, this.light = false}) : super(repaint: clock);
  final Mood mood;
  final Color color;
  final Beat? clock; // null: it stands still
  final bool badge, light;

  static const _ink = Color(0xFF16181B);

  /// What each state's light and badge are; a pal at rest has none.
  static Color? glow(Mood m) => switch (m) {
        Mood.working => const Color(0xFF3D8FE8),
        Mood.asking => const Color(0xFFF0A040),
        Mood.done => const Color(0xFF2FB98A),
        Mood.failed => const Color(0xFFE0505E),
        _ => null,
      };

  static Color _mix(Color a, Color b, double t) => Color.lerp(a, b, t)!;

  @override
  void paint(Canvas canvas, Size size) {
    final t = clock?.now ?? 0;
    final swing = clock == null ? 0.0 : 1.0;
    final k = size.width / 100;
    canvas.save();
    canvas.scale(k);
    final bob = mood == Mood.working ? math.sin(t * 2.1) * 1.4 : 0.0;
    canvas.translate(50, 54 + bob * swing);
    final breath = 1 + math.sin(t * (mood == Mood.asleep ? 1.1 : 1.7)) * 0.025 * swing;
    canvas.save();
    canvas.translate(0, 28);
    canvas.scale(1 / math.sqrt(breath), breath); // it stands on its feet
    canvas.translate(0, -28);
    _body(canvas);
    _top(canvas);
    canvas.save();
    if (_hat) canvas.translate(0, 9); // under the brim
    _face(canvas, t, swing);
    canvas.restore();
    canvas.restore();
    if (badge) _badge(canvas, t);
    canvas.restore();
  }

  void _body(Canvas canvas) {
    const box = Rect.fromLTWH(-34, -28, 68, 56);
    final body = RRect.fromRectAndRadius(box, const Radius.circular(24));
    final lit = glow(mood);
    final under = lit == null ? _mix(color, const Color(0xFF6E7684), 0.28) : _mix(color, lit, 0.42);
    canvas.drawRRect(
        body,
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [_mix(color, Colors.white, 0.35), color, under],
            stops: const [0, 0.42, 1],
          ).createShader(box));
    canvas.save();
    canvas.clipRRect(body);
    // a soft light from above, and the darker turn of its sides
    canvas.drawRect(
        box,
        Paint()
          ..shader = RadialGradient(colors: [Colors.white.withValues(alpha: 0.55), Colors.white.withValues(alpha: 0)])
              .createShader(Rect.fromCircle(center: const Offset(-12, -24), radius: 26)));
    canvas.drawRRect(
        body,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 6
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 3)
          ..color = _mix(under, Colors.black, 0.35).withValues(alpha: 0.35));
    canvas.restore();
    if (light) {
      canvas.drawRRect(
          body,
          Paint()
            ..style = PaintingStyle.stroke
            ..strokeWidth = 1
            ..color = const Color(0x2E14161A)); // a white pal on a white card
    }
  }

  bool get _hat => color == palColor('');

  /// What it wears: app/core/qtkit.py's `_witch` hat, or the pals' sprout, in the same numbers.
  void _top(Canvas canvas) {
    if (!_hat) {
      canvas.drawLine(
          const Offset(0, -26),
          const Offset(0, -38),
          Paint()
            ..color = const Color(0xFF3E8E2E)
            ..style = PaintingStyle.stroke
            ..strokeWidth = 2.4
            ..strokeCap = StrokeCap.round);
      canvas.drawPath(
          Path()
            ..moveTo(0, -37)
            ..cubicTo(-6, -46, -15, -45, -17, -40)
            ..cubicTo(-11, -36, -4, -35, 0, -37)
            ..cubicTo(6, -47, 16, -47, 18, -42)
            ..cubicTo(12, -37, 5, -35, 0, -37),
          Paint()..color = const Color(0xFF6FCF4A));
      return;
    }
    const hat = Color(0xFF5524A4), brim = Rect.fromLTWH(-46, -29, 92, 23);
    canvas.drawOval(brim.translate(0, 3), Paint()..color = _mix(hat, Colors.black, 0.45)); // the brim's underside, showing in front
    canvas.drawOval(
        brim, Paint()..shader = RadialGradient(colors: [_mix(hat, Colors.white, 0.2), _mix(hat, Colors.black, 0.1)]).createShader(brim));
    canvas.save();
    canvas.translate(0, -16);
    canvas.rotate(5 * math.pi / 180);
    canvas.translate(0, 18); // (2 lower than the notch's: its tip stays in the box while the pal breathes)
    canvas.drawPath(
        Path()
          ..moveTo(-17, -18)
          ..cubicTo(-12, -26, -6, -40, 2, -48)
          ..cubicTo(8, -53.5, 17, -53.5, 21.5, -47.5)
          ..cubicTo(15.5, -49, 11, -46, 9, -41)
          ..cubicTo(11, -32, 14, -24, 18, -18)
          ..cubicTo(8, -12, -7, -12, -17, -18),
        Paint()
          ..shader = LinearGradient(colors: [_mix(hat, Colors.white, 0.14), _mix(hat, Colors.black, 0.3)]).createShader(const Rect.fromLTWH(-17, -54, 36, 42)));
    canvas.drawPath(
        Path()
          ..moveTo(-15.4, -23.5)
          ..cubicTo(-7, -17.5, 8, -17.5, 16.4, -23.5)
          ..lineTo(18, -18)
          ..cubicTo(8, -12, -7, -12, -17, -18)
          ..close(),
        Paint()..color = const Color(0xFFF97114));
    canvas.drawRect(
        const Rect.fromLTWH(8.5, -20.3, 5, 5),
        Paint()
          ..color = const Color(0xFFFFC954)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.5); // the buckle
    canvas.restore();
  }

  void _face(Canvas canvas, double t, double swing) {
    const ex = 13.0, ey = -3.0, my = 9.0;
    final pen = Paint()
      ..color = _ink
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3.2
      ..strokeCap = StrokeCap.round;
    final fill = Paint()..color = _ink;
    final blink = swing > 0 && t > 1 && t % 4.3 < 0.14;
    for (final s in const [-1.0, 1.0]) {
      final at = Offset(s * ex, ey);
      switch (mood) {
        case Mood.done:
          canvas.drawArc(Rect.fromCenter(center: at.translate(0, 1), width: 10, height: 9), math.pi, math.pi, false, pen); // ^ ^
        case Mood.asleep:
          canvas.drawArc(Rect.fromCenter(center: at.translate(0, -1), width: 10, height: 7), 0, math.pi, false, pen);
        case Mood.failed:
          canvas.drawLine(at.translate(s * 4, 1), at.translate(-s * 4, -2.5), pen);
        default:
          if (blink) {
            canvas.drawLine(at.translate(-4, 0), at.translate(4, 0), pen);
          } else {
            final r = mood == Mood.asking ? 5.6 : 4.6;
            final look = mood == Mood.working ? math.sin(t * 1.3) * 3 * swing : 0.0; // along the work
            canvas.drawCircle(at.translate(look, 0), r, fill);
            canvas.drawCircle(at.translate(look - r * 0.3, -r * 0.35), r * 0.3, Paint()..color = const Color(0xE6FFFFFF));
          }
      }
      if (mood != Mood.failed) {
        canvas.drawOval(Rect.fromCenter(center: Offset(s * 22.5, ey + 8.5), width: 9.5, height: 6), Paint()..color = const Color(0x73FF7896));
      }
    }
    switch (mood) {
      case Mood.asking:
        canvas.drawCircle(const Offset(0, my + 1), 3, fill);
      case Mood.failed:
        canvas.drawArc(Rect.fromCenter(center: const Offset(0, my + 4), width: 11, height: 8), math.pi * 1.15, math.pi * 0.7, false, pen..strokeWidth = 2.8);
      case Mood.asleep:
        canvas.drawLine(const Offset(-2.5, my + 1), const Offset(2.5, my + 1), pen..strokeWidth = 2.8);
      default:
        canvas.drawArc(Rect.fromCenter(center: const Offset(0, my - 1), width: 10, height: 8), math.pi * 0.14, math.pi * 0.72, false, pen..strokeWidth = 2.8);
    }
  }

  /// At its upper left: three dots at work, ! when it asks, a check, a cross.
  void _badge(Canvas canvas, double t) {
    final c = glow(mood);
    if (c == null) return;
    const at = Offset(-27, -22);
    final pen = Paint()
      ..color = mood == Mood.asking ? const Color(0xFF1B1208) : Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.4
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    if (mood == Mood.working) {
      canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromCenter(center: at, width: 25, height: 13), const Radius.circular(6.5)), Paint()..color = c);
      for (var i = 0; i < 3; i++) {
        final on = clock == null || (t * 2.5).floor() % 3 == i; // one lit after another, as the dots of a reply to come
        canvas.drawCircle(at.translate((i - 1) * 6.5, 0), 2, Paint()..color = Colors.white.withValues(alpha: on ? 1 : 0.6));
      }
      return;
    }
    canvas.drawCircle(at, 8.5, Paint()..color = c);
    switch (mood) {
      case Mood.asking:
        canvas.drawLine(at.translate(0, -4), at.translate(0, 0.8), pen);
        canvas.drawCircle(at.translate(0, 4.2), 1.4, Paint()..color = pen.color);
      case Mood.done:
        canvas.drawPath(Path()..addPolygon([at.translate(-3.6, 0.2), at.translate(-1, 2.9), at.translate(3.7, -2.7)], false), pen);
      default:
        canvas.drawLine(at.translate(-2.8, -2.8), at.translate(2.8, 2.8), pen);
        canvas.drawLine(at.translate(2.8, -2.8), at.translate(-2.8, 2.8), pen);
    }
  }

  @override
  bool shouldRepaint(PalPainter oldDelegate) =>
      oldDelegate.mood != mood || oldDelegate.color != color || oldDelegate.clock != clock || oldDelegate.badge != badge || oldDelegate.light != light;
}

/// A pal on a rounded grey tile: an agent's picture where the pal is small (a task's page, the agents' rows).
class PalTile extends StatelessWidget {
  const PalTile(this.mood, {super.key, this.size = 84, this.color = const Color(0xFFF6F7F9), this.badge = true});
  final Mood mood;
  final double size;
  final Color color;
  final bool badge;
  @override
  Widget build(BuildContext context) => Container(
        width: size,
        height: size,
        alignment: Alignment.center,
        decoration: BoxDecoration(color: Tokens.tile, borderRadius: BorderRadius.circular(size * 0.26)),
        child: Pal(mood, size: size * 0.92, color: color, badge: badge),
      );
}

/// A page with nothing on it yet: the pal asleep, what is missing, and what would fill it (Coucou 0.9.1, MIT: ChatScreen.kt ChatEmpty).
class Blank extends StatelessWidget {
  const Blank({super.key, this.mood = Mood.asleep, required this.title, required this.line});
  final Mood mood;
  final String title, line;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 32),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Pal(mood, size: 120, badge: false),
        const SizedBox(height: 16),
        Text(title, textAlign: TextAlign.center, style: t.titleLarge),
        const SizedBox(height: 8),
        Text(line, textAlign: TextAlign.center, style: t.bodyMedium?.copyWith(color: Tokens.textMuted)),
      ]),
    );
  }
}

/// The light of a state behind the top of a page, drifting slowly (Coucou 0.9.1, MIT: AppleStyle.swift AgentBackdrop); none without one.
class Backdrop extends StatelessWidget {
  const Backdrop(this.tint, {super.key});
  final Color? tint;
  @override
  Widget build(BuildContext context) {
    final moves = TickerMode.of(context) && !MediaQuery.disableAnimationsOf(context);
    return IgnorePointer(
      child: RepaintBoundary(child: tint == null ? null : CustomPaint(painter: _Backdrop(tint!, moves ? beat : null, Tokens.light ? 0.2 : 0.32), size: Size.infinite)),
    );
  }
}

class _Backdrop extends CustomPainter {
  const _Backdrop(this.color, this.clock, this.strength) : super(repaint: clock);
  final Color color;
  final Beat? clock;
  final double strength;
  @override
  void paint(Canvas canvas, Size size) {
    final t = clock?.now ?? 0;
    void glow(double x, double y, double r, double a) {
      final at = Rect.fromCircle(center: Offset(size.width * x, size.height * y), radius: size.width * r);
      canvas.drawRect(Offset.zero & size, Paint()..shader = RadialGradient(colors: [color.withValues(alpha: a), color.withValues(alpha: 0)]).createShader(at));
    }

    glow(0.2 + 0.1 * math.sin(t * 0.31), -0.1, 0.85, strength);
    glow(0.85 + 0.08 * math.cos(t * 0.27), -0.15, 0.7, strength * 0.7);
  }

  @override
  bool shouldRepaint(_Backdrop old) => old.color != color || old.clock != clock || old.strength != strength;
}
