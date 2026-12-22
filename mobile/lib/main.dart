// Monday companion: a remote client of the owner's PC. It pairs once with a code shown in Monday's window, keeps a revocable
// device credential, and shows the PC's own conversation, tasks, agents and approvals as the PC reports them. It is not an
// assistant of its own: every prompt goes to the PC's Monday Core, which decides (Jev) and executes (Hermes and the tools).
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import 'core/notices.dart';
import 'core/prefs.dart';
import 'core/session.dart';
import 'theme.dart';
import 'ui/pair_screen.dart';
import 'ui/shell.dart';

// Android's check starts here, by name, without a screen (Notes.kt Check)
@pragma('vm:entry-point')
void noticesMain() => checkNotices();

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await prefs.load();
  final session = Session();
  session.start();
  runApp(ChangeNotifierProvider.value(value: session, child: const CompanionApp()));
}

class CompanionApp extends StatefulWidget {
  const CompanionApp({super.key});
  @override
  State<CompanionApp> createState() => _CompanionAppState();
}

class _CompanionAppState extends State<CompanionApp> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    prefs.addListener(_look);
    Tokens.light = _light;
  }

  @override
  void dispose() {
    prefs.removeListener(_look);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  bool get _light =>
      prefs.look == 'light' ||
      prefs.look == 'phone' && WidgetsBinding.instance.platformDispatcher.platformBrightness == Brightness.light;

  /// Dark or light (Settings → This phone's look): everything there is drawn again at once, where it is, so what is written in a box stays.
  void _look() {
    if (_light == Tokens.light) return;
    setState(() => Tokens.light = _light);
    void again(Element e) {
      e.markNeedsBuild(); // (the constant widgets too: they read the colours as they build)
      e.visitChildren(again);
    }

    (context as Element).visitChildren(again);
  }

  @override
  void didChangePlatformBrightness() => _look();

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    // Back in the foreground: the stream may have died while the phone slept; reconnect and replay what was missed.
    if (s == AppLifecycleState.resumed) {
      final session = context.read<Session>();
      if (session.paired && session.state != Connection.authRequired) session.retryNow();
    }
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Monday',
      theme: mondayTheme(),
      themeAnimationStyle: AnimationStyle.noAnimation,
      builder: (_, page) => AnnotatedRegion<SystemUiOverlayStyle>(value: Tokens.bars, child: page!),
      debugShowCheckedModeBanner: false,
      home: Consumer<Session>(
        builder: (context, s, _) => s.paired ? const Shell() : const PairScreen(),
      ),
    );
  }
}
