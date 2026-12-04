// The paired app: a status line that always says whether the PC is reachable, the pending approvals above everything, and five
// pages: Home (it opens there), Chat, History (Prompts until 2026-12-02, docs/adr/0023), Tasks, Settings; Agents and Services open from
// Home. The PC's screen (docs/adr/0031): a button beside every page's title, and a small live window over the pages while a task runs
// (✕ hides it until the next task).
import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/device.dart';
import '../core/session.dart';
import '../theme.dart';
import 'approvals.dart';
import 'chat_page.dart';
import 'home_page.dart';
import 'prompts_page.dart';
import 'screen_page.dart';
import 'settings_page.dart';
import 'tasks_page.dart';

class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> {
  String _page = 'Home'; // a tab's name, never its place in the row
  Set<String>? _pipHiddenFor; // the live tasks when ✕ hid the screen window; a task not among them shows it again

  late final _pages = <String, Widget>{
    'Home': HomePage(open: _go),
    'Chat': const ChatPage(),
    'History': const HistoryPage(),
    'Tasks': const TasksPage(),
    'Settings': const SettingsPage(),
  };

  late final AppLifecycleListener _life;

  @override
  void initState() {
    super.initState();
    _life = AppLifecycleListener(onResume: _opened);
    Device.onOpened(_opened);
    _opened();
  }

  @override
  void dispose() {
    _life.dispose();
    Device.onOpened(null);
    super.dispose();
  }

  /// Another app's shared text, or an icon's shortcut (2026-12-02): it only ever puts words in Chat's box or shows a page of a closed list.
  Future<void> _opened() async {
    final got = await Device.takeOpened();
    if (!mounted || (got.text == null && got.page == null)) return;
    Navigator.of(context).popUntil((r) => r.isFirst); // (a task or a sheet over the pages would cover it)
    if (got.text != null) {
      _go('Chat');
      sharedDraft.value = got.text;
    } else if (got.page == 'screen') {
      if (context.read<Session>().online) {
        unawaited(Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const ScreenPage())));
      } else {
        _go('Home'); // (its line says why there is no screen)
      }
    } else {
      _go(const {'chat': 'Chat', 'tasks': 'Tasks'}[got.page] ?? _page);
    }
  }

  void _go(String page) {
    if (!mounted || !_pages.containsKey(page)) return;
    setState(() => _page = page);
    if (page == 'Home') context.read<Session>().refreshHome(older: const Duration(minutes: 2));
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final live = s.liveTasks.map((t) => t.id).toSet();
    final pc = s.creds?.pc.name.isNotEmpty == true ? s.creds!.pc.name : 'Monday';
    final hidden = _pipHiddenFor;
    // TickerMode: false while a page covers the Shell (the screen page, a task): the small window's stream closes there instead of
    // streaming unseen beside the page's own (2026-12-01: two streams on ngrok's metered 1 GB)
    final pip = TickerMode.of(context) && s.online && live.isNotEmpty && !(hidden != null && live.every(hidden.contains));
    final view = MediaQuery.of(context);
    // a small phone typing under big text: the title leaves its room to what waits and to the message box (a lost connection is still said)
    final cramped = view.viewInsets.bottom > 0 && view.size.height - view.viewInsets.bottom - view.padding.top < chatLeast(context) + 260;
    return AnnotatedRegion<SystemUiOverlayStyle>(
      value: Tokens.bars, // (no AppBar says it here any more)
      child: Scaffold(
        extendBody: true, // the lists go on under the floating tabs; each leaves MediaQuery's bottom padding free
        body: SafeArea(
          top: false, // (the line on top goes up under the phone's own bar)
          bottom: false,
          child: Column(
            children: [
              if (cramped) SizedBox(height: view.padding.top) else if (_page == 'Home') _homeLine(context, s, pc, live.length) else _title(context, s, pc),
              Expanded(
                child: LayoutBuilder(
                  builder: (context, box) {
                    final under = MediaQuery.paddingOf(context).bottom; // the tabs, or nothing over the keyboard
                    // what waits for the owner leaves Chat its model pill and one line to write in, over an open keyboard too; a request
                    // always keeps room for its buttons
                    final big = MediaQuery.textScalerOf(context);
                    final most = math.max(box.maxHeight - chatLeast(context), math.min(s.online ? 120 + big.scale(40) : 180 + big.scale(100), math.max(0.0, box.maxHeight - chatLeast(context, bare: true))));
                    return Column(
                      children: [
                        ConstrainedBox(
                          constraints: BoxConstraints(maxHeight: most),
                          child: ColoredBox(
                            color: _page == 'Home' ? Tokens.hero : Tokens.rail, // (on Home inside the panel, between its line and the agent)
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [ConnectionBanner(session: s, brief: s.approvals.isNotEmpty && big.scale(10) > 12), Flexible(child: ApprovalBanner(session: s))],
                            ),
                          ),
                        ),
                        Expanded(
                          child: Stack(
                            children: [
                              IndexedStack(
                                index: _pages.keys.toList().indexOf(_page),
                                // a page out of sight holds its animations still
                                children: [for (final MapEntry(key: name, value: p) in _pages.entries) TickerMode(enabled: name == _page, child: p)],
                              ),
                              // over the pages only: it never covers a request and its buttons, and can't be dragged under the tabs
                              if (pip)
                                Positioned.fill(
                                  bottom: under,
                                  child: ScreenPip(low: _page == 'Home', onHide: () => setState(() => _pipHiddenFor = live)),
                                ),
                            ],
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ),
            ],
          ),
        ),
        bottomNavigationBar: MediaQuery.viewInsetsOf(context).bottom > 0
            ? null // the keyboard covered the tabs before, too
            : _PillBar(
                at: _page,
                running: s.liveTasks.length,
                onSelect: (page) {
                  HapticFeedback.selectionClick();
                  _go(page);
                },
              ),
      ),
    );
  }

  /// A page's title, the connection under it, and the way to the PC's screen.
  Widget _title(BuildContext context, Session s, String pc) => SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 8, 8, 8),
          child: Row(children: [
            const SizedBox(height: 48), // (as high without its buttons)
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Semantics(header: true, child: Text(_page, style: Theme.of(context).textTheme.titleLarge)),
                StatusDot(state: s.state, pc: pc),
              ]),
            ),
            PcButtons(s),
          ]),
        ),
      );

  /// The first line of Home's panel: it stays while the page scrolls.
  Widget _homeLine(BuildContext context, Session s, String pc, int running) => ColoredBox(
        color: Tokens.hero,
        child: SafeArea(
          bottom: false,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
            child: Row(children: [
              Expanded(child: Semantics(header: true, label: 'Home', child: StatusDot(state: s.state, pc: pc))),
              if (running > 0) ...[const SizedBox(width: 12), Text('$running running', style: Theme.of(context).textTheme.labelSmall)],
            ]),
          ),
        ),
      );
}

/// The five tabs as one floating pill, each label always shown; the open one's lighter ground slides to it (Coucou 0.9.1, MIT: BottomBar.kt;
/// its sheet's spring).
class _PillBar extends StatelessWidget {
  const _PillBar({required this.at, required this.running, required this.onSelect});
  final String at;
  final int running; // tasks running now, counted on Tasks
  final ValueChanged<String> onSelect;

  static const tabs = [
    (Icons.home_outlined, 'Home'),
    (Icons.chat_bubble_outline_rounded, 'Chat'),
    (Icons.history_rounded, 'History'), // (docs/adr/0023)
    (Icons.task_alt_rounded, 'Tasks'),
    (Icons.tune_rounded, 'Settings'),
  ];

  @override
  Widget build(BuildContext context) {
    final side = MediaQuery.sizeOf(context).width < 360 ? 12.0 : 20.0; // (Coucou's 24 holds three tabs)
    return Stack(children: [
      Positioned.fill(
        child: IgnorePointer(
          // what scrolls under the pill fades into the page's black; a touch beside the pill still reaches the list
          child: DecoratedBox(
            decoration: BoxDecoration(
              gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, stops: [0, 0.7], colors: [Tokens.railGone, Tokens.rail]),
            ),
          ),
        ),
      ),
      SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.fromLTRB(side, 8, side, 16),
          child: Material(
            color: Tokens.card,
            shape: StadiumBorder(side: BorderSide(color: Tokens.edge)),
            child: Padding(
              padding: const EdgeInsets.all(6),
              child: Stack(children: [
                Positioned.fill(
                  child: AnimatedAlign(
                    alignment: Alignment(-1 + 2 * tabs.indexWhere((t) => t.$2 == at) / (tabs.length - 1), 0),
                    duration: MediaQuery.disableAnimationsOf(context) ? Duration.zero : const Duration(milliseconds: 500),
                    curve: const SpringCurve(400, 0.72, 0.5),
                    child: FractionallySizedBox(
                      widthFactor: 1 / tabs.length,
                      heightFactor: 1,
                      child: DecoratedBox(decoration: ShapeDecoration(color: Tokens.chip, shape: const StadiumBorder())),
                    ),
                  ),
                ),
                Row(children: [for (final (icon, name) in tabs) Expanded(child: _tab(context, icon, name))]),
              ]),
            ),
          ),
        ),
      ),
    ]);
  }

  Widget _tab(BuildContext context, IconData sign, String name) {
    final on = name == at;
    final c = on ? Tokens.text : Tokens.textMuted;
    final icon = Icon(sign, size: 22, color: c);
    return Semantics(
      selected: on,
      button: true,
      child: Pressable(
        child: Material(
          color: Colors.transparent,
          shape: const StadiumBorder(),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: () => onSelect(name),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 7),
              // (a fifth of the phone holds no more: bigger, the five words came out in five sizes and the count was cut)
              child: MediaQuery.withClampedTextScaling(
                maxScaleFactor: 1.3,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    if (name == 'Tasks')
                      Badge.count(count: running, isLabelVisible: running > 0, backgroundColor: Tokens.blue, textColor: Tokens.onPrimary, child: icon)
                    else
                      icon,
                    FittedBox(fit: BoxFit.scaleDown, child: Text(name, style: Theme.of(context).textTheme.labelSmall?.copyWith(color: c))),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The dot and word of the connection, and the PC's name: the dot green connected, amber connecting or reconnecting, red disconnected or
/// revoked; the words stay calm.
class StatusDot extends StatelessWidget {
  const StatusDot({super.key, required this.state, required this.pc});
  final Connection state;
  final String pc;
  @override
  Widget build(BuildContext context) {
    final c = stateColor(state.key);
    return Semantics(
      label: 'PC ${state.word}',
      child: Row(
        children: [
          Dot(c),
          const SizedBox(width: 8),
          Flexible(child: Text('${state.word} · $pc', maxLines: 1, overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.labelSmall)),
        ],
      ),
    );
  }
}

/// Shown only when the PC is not simply connected: what is wrong, in the PC's or our own words, and what the owner can do.
class ConnectionBanner extends StatelessWidget {
  const ConnectionBanner({super.key, required this.session, this.brief = false});
  final Session session;
  final bool brief; // big text with a request under it: one line, so the request keeps its buttons
  @override
  Widget build(BuildContext context) {
    final s = session;
    if (s.state == Connection.connected) return const SizedBox.shrink();
    final auth = s.state == Connection.authRequired;
    final why = s.lastError ?? '';
    final (line, more) = switch (s.state) {
      Connection.connecting => ('Reaching ${s.creds?.pc.name ?? 'the PC'}…', ''),
      Connection.reconnecting => ('Reconnecting', why),
      Connection.disconnected => ('The PC is unavailable', why),
      // (the PC's reason is one word, "revoked", or a sentence)
      Connection.authRequired => (
          'This phone is no longer authorized',
          'The credential was refused${why.isEmpty ? '' : ': ${why.replaceFirst(RegExp(r'\.$'), '')}'}. Pair again from the PC.'
        ),
      _ => ('', ''),
    };
    final t = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(Tokens.gutter, 0, Tokens.gutter, 12),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 7),
                child: Dot(auth ? Tokens.redText : stateColor(s.state.key)),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(line, style: t.bodyMedium, maxLines: brief ? 1 : null, overflow: brief ? TextOverflow.ellipsis : null),
                    if (more.isNotEmpty && !brief) Text(more, style: t.bodySmall),
                    if (auth) ...[
                      const SizedBox(height: 12),
                      FilledButton(onPressed: () => _forget(context), child: const Text('Pair again')),
                    ],
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _forget(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Forget this PC?'),
        content: const Text('The credential on this phone is deleted. You pair again with a new code from the PC.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Forget')),
        ],
      ),
    );
    if (yes == true && context.mounted) await context.read<Session>().forget();
  }
}
