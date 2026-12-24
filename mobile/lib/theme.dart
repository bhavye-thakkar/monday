// Monday's visual world on the phone. Since 2026-12-02 its surfaces, type steps, pills and springs follow Coucou 0.9.1's phone apps
// (MIT; design-ref/PLAN-2026-12-02-coucou-091.md): a true black page, one panel grey, one row grey, one white pill for the main action.
// The state colours are Monday's own. Dark, like the window; light only when the owner picks it (Settings → This phone's look); every colour
// maps to a real state, nothing decorates.
import 'dart:math' as math;

import 'package:flutter/cupertino.dart' show CupertinoPageTransition;
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/services.dart';

abstract final class Tokens {
  static bool light = false; // set by main.dart, which then draws everything again

  /// The dark look's colour and the light look's (its values: Coucou 0.9.1, MIT: Tokens.kt; test/contrast_test.dart reads them all).
  static Color _c(int dark, int bright) => Color(light ? bright : dark);
  static Color get rail => _c(0xFF000000, 0xFFF4F5F7); // the page
  static Color get railGone => _c(0x00000000, 0x00F4F5F7); // where the page fades out
  static Color get card => _c(0xFF141518, 0xFFFFFFFF); // panels, sheets, the tab bar
  static Color get hero => _c(0xFF0E0F12, 0xFFFFFFFF); // Home's panel, under the phone's own bar
  static Color get edge => _c(0xFF26282D, 0xFFD8DBE0);
  static Color get fieldEdge => _c(0xFF2B3034, 0xFFD8DBE0);
  static Color get button => _c(0xFF292A2D, 0xFFE4E6EA);
  static Color get chip => _c(0xFF1D1F23, 0xFFECEEF1); // rows, chips, fields, the selected tab, the owner's own words
  static Color get tile => _c(0xFF34363B, 0xFFE4E6EA); // under an agent's picture
  static Color get own => _c(0xFF12294A, 0xFFDDE9FB); // the owner's words on a task's page
  static Color get chipEdge => _c(0xFF333438, 0xFFD8DBE0);
  static Color get primary => _c(0xFFF5F6F8, 0xFF14161A); // the one main action
  static Color get onPrimary => _c(0xFF0B0C0E, 0xFFF5F6F8);
  static Color get text => _c(0xFFF5F5F6, 0xFF14161A);
  static Color get textNav => _c(0xFFC8CACD, 0xFF3A3F47);
  static Color get textMuted => _c(0xFF9A9DA3, 0xFF575D67);
  static Color get textOff => _c(0xFF6E737C, 0xFF666C76);
  static Color get icon => _c(0xFFB9BCC2, 0xFF4A505A);
  static Color get orange => _c(0xFFF08C40, 0xFFA8480A);
  static Color get onOrange => _c(0xFF1B1208, 0xFFFFFFFF);
  static Color get selected => _c(0x55F08C40, 0x55A8480A); // words picked out
  static Color get green => _c(0xFF2CDC60, 0xFF0B7A55);
  static Color get greenText => _c(0xFF3ECF6E, 0xFF0B7A55);
  static Color get red => _c(0xFFF0445A, 0xFFB3261E);
  static Color get redText => _c(0xFFFF6B7A, 0xFFB3261E);
  static Color get redBg => _c(0xFF341418, 0xFFFDECEE);
  static Color get amber => _c(0xFFF0A040, 0xFF8A5A08);
  static Color get amberBg => _c(0xFF3A2A14, 0xFFFDF3E1);
  static Color get blue => _c(0xFF5AA9FF, 0xFF1D5FBF);
  static Color get veil => _c(0x12FFFFFF, 0x0A000000); // a command's ground on a lit panel
  static Color get sheetEdge => _c(0x0FFFFFFF, 0xFFD8DBE0);
  static Color get handle => _c(0x739A9DA3, 0x73575D67);
  static const behind = Color(0x8C000000); // over the page, behind a sheet
  static const knob = Color(0xFFFFFFFF);
  static const onBlack = Color(0xFFF5F5F6); // on the PC's picture, which is on black in both looks
  static const tintAsk = Color(0xFFF5A524); // the light under a panel: the notch's own (core/qtnotch.py CARD_TINTS)
  static const tintDone = Color(0xFF34D399);
  static const tintFailed = Color(0xFFF4505E);
  static const tintRunning = Color(0xFF3B9EFF);

  static const tintRest = Color(0xFF4C5566); // nobody at work, or idle: a light of no state

  static const radiusCard = 20.0;
  static const radiusField = 14.0;
  static const radiusChip = 999.0;
  static const gutter = 16.0;
  static TextStyle get mono => TextStyle(fontFamily: 'monospace', fontSize: 12, height: 18 / 12, color: text); // commands and code

  /// The phone's own bars over and under the app.
  static SystemUiOverlayStyle get bars => light
      ? SystemUiOverlayStyle.dark.copyWith(systemNavigationBarColor: rail, systemNavigationBarIconBrightness: Brightness.dark)
      : SystemUiOverlayStyle.light;
}

ThemeData mondayTheme() {
  final brightness = Tokens.light ? Brightness.light : Brightness.dark;
  final scheme = ColorScheme(
    brightness: brightness,
    primary: Tokens.orange,
    onPrimary: Tokens.onOrange,
    secondary: Tokens.green,
    onSecondary: Tokens.onOrange,
    error: Tokens.red,
    onError: Tokens.text,
    surface: Tokens.card,
    onSurface: Tokens.text,
    surfaceContainerHighest: Tokens.chip,
    outline: Tokens.edge,
  );
  final base = ThemeData(useMaterial3: true, colorScheme: scheme, brightness: brightness);
  final text = base.textTheme.apply(bodyColor: Tokens.text, displayColor: Tokens.text);
  TextStyle step(TextStyle? s, double size, double line, FontWeight w, [Color? c]) =>
      s!.copyWith(fontSize: size, height: line / size, fontWeight: w, letterSpacing: 0, color: c ?? Tokens.text);
  final body = step(text.bodyMedium, 15, 22, FontWeight.w400);
  final small = step(text.bodySmall, 13, 18, FontWeight.w400, Tokens.textMuted);
  final button = step(text.labelLarge, 15, 22, FontWeight.w600);
  // A pill: fully round, 48 high, no border; one that can't be pressed now is the same pill, dimmed.
  ButtonStyle pill(Color bg, Color fg, Color fgOff) => FilledButton.styleFrom(
        backgroundColor: bg,
        foregroundColor: fg,
        disabledBackgroundColor: bg.withValues(alpha: 0.4),
        disabledForegroundColor: fgOff,
        iconColor: fg, // (without it an icon in a pill takes the theme's orange)
        disabledIconColor: fgOff,
        minimumSize: const Size(48, 48),
        padding: const EdgeInsets.symmetric(horizontal: 22),
        shape: const StadiumBorder(),
        textStyle: button,
      );
  OutlineInputBorder field(Color edge) =>
      OutlineInputBorder(borderRadius: BorderRadius.circular(Tokens.radiusField), borderSide: BorderSide(color: edge));
  return base.copyWith(
    scaffoldBackgroundColor: Tokens.rail,
    pageTransitionsTheme: const PageTransitionsTheme(builders: {TargetPlatform.android: _Push()}),
    canvasColor: Tokens.rail,
    // Seven steps and no others: 28, 20, 16, 15, 13, 12 and the mono.
    textTheme: text.copyWith(
      headlineMedium: step(text.headlineMedium, 28, 34, FontWeight.w700),
      titleLarge: step(text.titleLarge, 20, 26, FontWeight.w700),
      titleMedium: step(text.titleMedium, 16, 22, FontWeight.w600),
      bodyLarge: body, // (a text field's own words)
      bodyMedium: body,
      bodySmall: small,
      labelLarge: button,
      labelSmall: step(text.labelSmall, 12, 16, FontWeight.w600, Tokens.textMuted),
    ),
    appBarTheme: AppBarTheme(
      backgroundColor: Colors.transparent,
      foregroundColor: Tokens.text,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: true,
      systemOverlayStyle: Tokens.light ? Tokens.bars : null, // (its own guess reads a see-through bar as black)
      titleTextStyle: step(text.titleMedium, 16, 22, FontWeight.w600),
    ),
    actionIconTheme: ActionIconThemeData(backButtonIconBuilder: (_) => const RoundIcon(Icons.arrow_back_ios_new_rounded)),
    dividerTheme: DividerThemeData(color: Tokens.edge, thickness: 1, space: 1),
    listTileTheme: ListTileThemeData(
      titleTextStyle: button,
      subtitleTextStyle: small,
      iconColor: Tokens.icon,
      minTileHeight: 56,
      minVerticalPadding: 12,
      contentPadding: const EdgeInsets.symmetric(horizontal: 16),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: Tokens.chip,
      side: BorderSide(color: Tokens.edge),
      shape: const StadiumBorder(),
      labelStyle: step(text.labelMedium, 12, 16, FontWeight.w600),
    ),
    // An empty icon makes the small "off" thumb as big as the "on" one; Material's own motion carries it across.
    switchTheme: SwitchThemeData(
      thumbColor: WidgetStateProperty.resolveWith((s) =>
          (Tokens.light && !s.contains(WidgetState.selected) ? Tokens.textMuted : Tokens.knob).withValues(alpha: s.contains(WidgetState.disabled) ? 0.4 : 1)),
      thumbIcon: const WidgetStatePropertyAll(Icon(null)),
      trackColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected)
          ? Tokens.greenText.withValues(alpha: s.contains(WidgetState.disabled) ? 0.4 : 1)
          : Tokens.chip),
      trackOutlineColor: WidgetStateProperty.resolveWith((s) => s.contains(WidgetState.selected) ? Colors.transparent : Tokens.chipEdge),
      trackOutlineWidth: const WidgetStatePropertyAll(1),
    ),
    cardTheme: CardTheme(
      color: Tokens.card,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(Tokens.radiusCard),
        side: BorderSide(color: Tokens.edge),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Tokens.chip,
      hintStyle: TextStyle(color: Tokens.textOff),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
      border: field(Tokens.fieldEdge),
      enabledBorder: field(Tokens.fieldEdge),
      focusedBorder: field(Tokens.textMuted), // a light edge, never a coloured one; the caret stays orange
    ),
    filledButtonTheme: FilledButtonThemeData(style: pill(Tokens.primary, Tokens.onPrimary, Tokens.onPrimary)),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: pill(Tokens.button, Tokens.text, Tokens.text.withValues(alpha: 0.4)).copyWith(side: const WidgetStatePropertyAll(BorderSide.none)),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: Tokens.textNav, iconColor: Tokens.textNav, minimumSize: const Size(48, 48), shape: const StadiumBorder(), textStyle: button),
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: Tokens.button,
      contentTextStyle: body,
      actionTextColor: Tokens.orange, // (its own default is the dark of the text on orange: "Open" couldn't be read)
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Tokens.radiusField)),
    ),
    dialogTheme: DialogTheme(titleTextStyle: step(text.titleLarge, 20, 26, FontWeight.w700), contentTextStyle: body),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: Tokens.card,
      surfaceTintColor: Colors.transparent,
      modalBarrierColor: Tokens.behind,
      showDragHandle: true,
      dragHandleSize: const Size(36, 4),
      dragHandleColor: Tokens.handle,
      shape: RoundedRectangleBorder(
        borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
        side: BorderSide(color: Tokens.sheetEdge),
      ),
    ),
    textSelectionTheme: TextSelectionThemeData(
      cursorColor: Tokens.orange,
      selectionColor: Tokens.selected,
      selectionHandleColor: Tokens.orange,
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(
      color: Tokens.orange,
      linearTrackColor: Tokens.button,
      linearMinHeight: 8,
      refreshBackgroundColor: Tokens.chip,
    ),
  );
}

/// How a bottom sheet comes and goes (Android's "Remove animations" shortens it by itself).
// ponytail: Flutter 3.27 fixes a sheet's own curve (it ignores AnimationStyle.curve): it settles softly but never overshoots. A route of our
// own with SpringCurve(400, .72, .5) if the owner misses the bounce
final sheetRise = AnimationStyle(duration: const Duration(milliseconds: 420), reverseDuration: const Duration(milliseconds: 220));

/// A spring of mass 1 as a curve (SwiftUI's and Compose's springs); [seconds] is the animation's own duration.
class SpringCurve extends Curve {
  const SpringCurve(this.stiffness, this.ratio, this.seconds);
  final double stiffness, ratio, seconds;
  @override
  double transformInternal(double t) =>
      SpringSimulation(SpringDescription.withDampingRatio(mass: 1, stiffness: stiffness, ratio: ratio), 0, 1, 0).x(t * seconds);
}

/// Gives a little under the finger (Coucou 0.9.1, MIT: AppleStyle.swift PressableButtonStyle). Only a look: the child does the work.
class Pressable extends StatefulWidget {
  const Pressable({super.key, required this.child, this.enabled = true});
  final Widget child;
  final bool enabled;
  @override
  State<Pressable> createState() => _PressableState();
}

class _PressableState extends State<Pressable> {
  static const _d = Duration(milliseconds: 250);
  bool _down = false;

  void _set(bool v) {
    if (mounted && _down != v) setState(() => _down = v); // (the card can go from under the finger)
  }

  @override
  Widget build(BuildContext context) {
    final pressed = _down && widget.enabled && !MediaQuery.disableAnimationsOf(context);
    return Listener(
      onPointerDown: (_) => _set(true),
      onPointerUp: (_) => _set(false),
      onPointerCancel: (_) => _set(false),
      child: AnimatedScale(
        scale: pressed ? 0.96 : 1,
        duration: _d,
        curve: const SpringCurve(631.7, 0.7, 0.25),
        child: AnimatedOpacity(opacity: pressed ? 0.85 : 1, duration: _d, curve: Curves.easeOut, child: widget.child),
      ),
    );
  }
}

/// The coloured dot of a state; the words beside it say the same.
class Dot extends StatelessWidget {
  const Dot(this.color, {super.key});
  final Color color;
  @override
  Widget build(BuildContext context) => Container(width: 8, height: 8, decoration: BoxDecoration(color: color, shape: BoxShape.circle));
}

/// An icon on a round grey ground: a sub-page's Back and the buttons beside a page's title (inside an IconButton, which does the work).
class RoundIcon extends StatelessWidget {
  const RoundIcon(this.icon, {super.key});
  final IconData icon;
  @override
  Widget build(BuildContext context) => Container(
        width: 40,
        height: 40,
        decoration: BoxDecoration(color: Tokens.chip, shape: BoxShape.circle, border: Border.all(color: Tokens.chipEdge)),
        child: Icon(icon, size: 22, color: Tokens.text),
      );
}

/// A new page comes in from the right over the one before, which gives way a little (Coucou 0.9.1, MIT: HomeView.swift's push). No swipe from
/// the edge: the PC's screen needs its whole width.
class _Push extends PageTransitionsBuilder {
  const _Push();
  @override
  Widget buildTransitions<T>(PageRoute<T> route, BuildContext context, Animation<double> animation, Animation<double> secondaryAnimation, Widget child) =>
      CupertinoPageTransition(primaryRouteAnimation: animation, secondaryRouteAnimation: secondaryAnimation, linearTransition: false, child: child);
}

/// A real count as a bar, 8 high; it fills to where it stands (at once with motion off).
class FillBar extends StatelessWidget {
  const FillBar(this.value, {super.key, required this.color});
  final double value; // 0..1
  final Color color;
  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.disableAnimationsOf(context);
    return TweenAnimationBuilder<double>(
      tween: Tween(begin: still ? value : 0, end: value),
      duration: still ? Duration.zero : const Duration(milliseconds: 600),
      curve: Curves.easeOutCubic,
      builder: (_, v, __) => LinearProgressIndicator(value: v, borderRadius: BorderRadius.circular(4), color: color),
    );
  }
}

/// A panel with a soft light of [tint] rising from under its bottom edge.
class WashCard extends StatelessWidget {
  const WashCard({super.key, required this.tint, required this.child});
  final Color? tint; // null: a plain panel
  final Widget child;
  @override
  Widget build(BuildContext context) => Card(clipBehavior: Clip.antiAlias, child: Wash(tint: tint, child: child));
}

/// The light itself (Coucou 0.9.1, MIT: DesignSystem.kt drawWash): another state's colour comes over the one before.
class Wash extends StatelessWidget {
  const Wash({super.key, required this.tint, required this.child, this.dark = 0.45, this.above = 0});
  final Color? tint;
  final double dark; // how strong in the dark look
  final double above; // the panel goes on this far over the child (Home's own line): the light is the whole panel's
  final Widget child;
  @override
  Widget build(BuildContext context) => TweenAnimationBuilder<Color?>(
        tween: ColorTween(end: (tint ?? Colors.transparent).withValues(alpha: tint == null ? 0 : (Tokens.light ? 0.28 : dark))),
        duration: MediaQuery.disableAnimationsOf(context) ? Duration.zero : const Duration(milliseconds: 500),
        curve: Curves.easeOut,
        builder: (_, c, child) => CustomPaint(painter: _Wash(c!, above), child: child),
        child: child,
      );
}

class _Wash extends CustomPainter {
  const _Wash(this.color, this.above);
  final Color color;
  final double above;
  @override
  void paint(Canvas canvas, Size size) {
    if (color.a == 0) return;
    final under = (size.height + above) * 1.3 - above;
    // (a panel that goes on above: the light is gone where the child begins, so no seam shows there)
    final light = Rect.fromCircle(center: Offset(size.width / 2, under), radius: above > 0 ? math.min(size.width * 0.85, under) : size.width * 0.85);
    canvas.drawRect(
        Offset.zero & size, Paint()..shader = RadialGradient(colors: [color, color.withValues(alpha: 0)]).createShader(light));
  }

  @override
  bool shouldRepaint(_Wash old) => old.color != color || old.above != above;
}

/// A state's word as it is shown: RUNNING is "Running" (the code goes on comparing the word itself).
String said(String w) => w.isEmpty || w == 'N/A' ? w : w[0].toUpperCase() + w.substring(1).toLowerCase().replaceAll('_', ' ');

/// The light under a panel about something in this state; none when the state asks for none.
Color? tintOf(String state) => {
      Tokens.blue: Tokens.tintRunning,
      Tokens.greenText: Tokens.tintDone,
      Tokens.amber: Tokens.tintAsk,
      Tokens.redText: Tokens.tintFailed,
    }[stateColor(state)];

/// The colour of a state word: blue is working, green done, red failed, amber waiting, grey off. (Working was the window's orange until
/// 2026-12-02: on the phone it read as waiting's amber.)
Color stateColor(String state) {
  switch (state) {
    case 'running':
    case 'executing':
    case 'planning':
    case 'thinking':
    case 'working':
    case 'verifying':
      return Tokens.blue;
    case 'done':
    case 'completed':
    case 'succeeded':
    case 'connected':
    case 'online':
    case 'authenticated':
      return Tokens.greenText;
    case 'failed':
    case 'error':
    case 'disconnected':
    case 'offline':
    case 'revoked':
      return Tokens.redText;
    case 'waiting':
    case 'interrupted': // the PC stopped under it; its safe rest can resume (the window's amber, docs/adr/0021)
    case 'waiting_for_permission':
    case 'connecting':
    case 'reconnecting':
    case 'authentication required':
    case 'degraded':
      return Tokens.amber;
    default: // (cancelled too: the owner stopped it, that is no failure; the window's grey)
      return Tokens.textMuted;
  }
}
