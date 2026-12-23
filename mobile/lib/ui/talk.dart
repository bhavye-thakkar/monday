// Talking to Monday from the phone (2026-12-23, docs/adr/0058, the owner: "talking to it from the phone"): the phone records, the PC's own ear
// reads it into words (core/pocket.py /remote/voice), and Chat sends them like typed ones. Hold the button while speaking, or tap once to start
// and once to stop. The recording is one file in the app's cache, gone once its words came.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/api.dart';
import '../core/device.dart';
import '../theme.dart';

const kTalkSeconds = 60; // a recording's most (the PC's ear reads up to 75 s, Recorder.kt stops at 61)
const _holdAfter = Duration(milliseconds: 400); // let go sooner than this: it was a tap, and it goes on

enum TalkState { idle, starting, recording, reading, failed }

typedef Heard = ({String text, String reader, String? note});

class Talk extends ChangeNotifier with WidgetsBindingObserver {
  Talk({required this.read, required this.onWords}) {
    WidgetsBinding.instance.addObserver(this);
  }

  final Future<Heard> Function(File sound) read;

  /// The words; [byOwner]: the owner ended it, so they may go at once. The minute was up, or the app was put away: they wait in the box.
  final void Function(Heard heard, {required bool byOwner}) onWords;

  TalkState state = TalkState.idle;
  int seconds = 0;
  double level = 0; // the microphone's, 0..1
  String? error;
  File? _file;
  Timer? _tick, _hold;
  bool _held = false, _byOwner = true, _gone = false;
  int _turn = 0; // one up per recording and per cancel: a late answer for another one is dropped

  bool get canRetry => state == TalkState.failed && _file != null;

  void _set(TalkState s, [String? why]) {
    if (_gone) return;
    state = s;
    error = why;
    notifyListeners();
  }

  /// The finger goes down: it starts at once, so the first word isn't lost; pressed again, it stops.
  void press() {
    if (state == TalkState.recording) {
      end();
    } else if (state == TalkState.idle || state == TalkState.failed) {
      _held = false;
      _hold = Timer(_holdAfter, () => _held = true);
      _start();
    }
  }

  /// The finger goes up: after a hold that is the end; after a tap it goes on until the next press.
  void release() {
    _hold?.cancel();
    if (_held && state == TalkState.recording) end();
    _held = false;
  }

  /// TalkBack's double tap has no holding: on, then off.
  void toggle() {
    press();
    release();
  }

  Future<void> _start() async {
    final turn = ++_turn;
    _drop();
    seconds = 0;
    level = 0;
    _set(TalkState.starting);
    final got = await Device.recordStart();
    if (turn != _turn || _gone) return; // (cancelled meanwhile: the phone's side was told, a waiting question included)
    if (got != 'recording') {
      return _set(
          TalkState.failed,
          switch (got) {
            'denied' => "Allow the microphone for Monday in the phone's settings.",
            'none' => "This phone can't record here.",
            _ => got,
          });
    }
    HapticFeedback.selectionClick();
    _set(TalkState.recording);
    _tick = Timer.periodic(const Duration(milliseconds: 100), (t) async {
      if (t.tick >= kTalkSeconds * 10) return unawaited(end(byOwner: false));
      seconds = t.tick ~/ 10;
      final loud = await Device.recordLevel().catchError((_) => 0);
      if (!t.isActive || _gone) return;
      level = (loud / 12000).clamp(0.0, 1.0); // (a voice at arm's length reaches about a third of the 32767)
      notifyListeners();
    });
  }

  Future<void> end({bool byOwner = true}) async {
    if (state != TalkState.recording) return;
    _tick?.cancel();
    _byOwner = byOwner;
    final turn = _turn;
    _set(TalkState.reading);
    String? path;
    try {
      path = await Device.recordStop();
    } catch (_) {}
    if (path != null) _file = File(path);
    if (turn != _turn || _gone) return _drop();
    if (path == null) return _set(TalkState.failed, 'Hold it while you speak, or tap once to start.');
    await retry();
  }

  /// The recording to the PC, first or again.
  Future<void> retry() async {
    final f = _file, turn = _turn;
    if (f == null) return;
    _set(TalkState.reading);
    try {
      final heard = await read(f);
      if (turn != _turn || _gone) return;
      _drop();
      if (heard.text.trim().isEmpty) return _set(TalkState.failed, 'No words heard. Try again, closer to the phone.');
      _set(TalkState.idle);
      onWords(heard, byOwner: _byOwner);
    } catch (e) {
      if (turn == _turn) _set(TalkState.failed, e is ApiException ? e.reason : 'Not read: $e'); // (the recording is kept: Try again)
    }
  }

  void cancel() {
    _turn++;
    _tick?.cancel();
    if (state == TalkState.recording || state == TalkState.starting) unawaited(Device.recordCancel());
    _drop();
    _set(TalkState.idle);
  }

  void _drop() {
    final f = _file;
    _file = null;
    try {
      f?.deleteSync();
    } catch (_) {}
  }

  /// Put away while it records: it stops there and is read. Nothing listens out of sight.
  @override
  void didChangeAppLifecycleState(AppLifecycleState now) {
    if (now != AppLifecycleState.paused) return;
    state == TalkState.starting ? cancel() : end(byOwner: false);
  }

  @override
  void dispose() {
    cancel();
    _gone = true;
    _hold?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }
}

/// The round button in the arrow's place while the box is empty. [whyNot]: it is off, and a tap says why.
class TalkButton extends StatelessWidget {
  const TalkButton(this.talk, {super.key, this.whyNot});
  final Talk talk;
  final String? whyNot;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: talk,
        builder: (context, _) {
          final on = talk.state == TalkState.recording, busy = talk.state == TalkState.reading || talk.state == TalkState.starting;
          final why = whyNot;
          void press() => why == null ? talk.press() : ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(why)));
          final face = AnimatedOpacity(
            duration: const Duration(milliseconds: 120),
            opacity: why != null || talk.state == TalkState.reading ? 0.4 : 1,
            child: Container(
              width: 56,
              height: 56,
              decoration: BoxDecoration(shape: BoxShape.circle, color: on ? Tokens.red : Tokens.primary),
              child: Icon(on ? Icons.stop_rounded : Icons.mic_none_rounded, size: 24, color: on ? Colors.white : Tokens.onPrimary),
            ),
          );
          return Semantics(
            button: true,
            enabled: why == null && !busy,
            label: on ? 'Stop and send' : 'Talk to Monday',
            hint: why,
            onTap: why == null ? talk.toggle : press,
            child: ExcludeSemantics(
              // (a Listener, not a button: it needs the moment the finger goes down and the moment it leaves)
              child: Listener(
                behavior: HitTestBehavior.opaque,
                onPointerDown: (_) => press(),
                onPointerUp: (_) => talk.release(),
                onPointerCancel: (_) => talk.release(),
                child: face,
              ),
            ),
          );
        },
      );
}

/// Over the message box while it isn't idle: what goes on, how loud it hears, the way out of it.
class TalkStrip extends StatelessWidget {
  const TalkStrip(this.talk, {super.key, this.lines = 2});
  final Talk talk;
  final int lines; // of an error

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: talk,
        builder: (context, _) {
          final t = Theme.of(context).textTheme, s = talk.state;
          final failed = s == TalkState.failed;
          final words = switch (s) {
            TalkState.starting => 'Starting the microphone…',
            TalkState.recording => 'Listening',
            TalkState.reading => 'Your PC is reading it…',
            _ => talk.error ?? '',
          };
          return Container(
            constraints: const BoxConstraints(minHeight: 56),
            padding: const EdgeInsets.only(left: 18, right: 4),
            decoration: BoxDecoration(color: Tokens.card, borderRadius: BorderRadius.circular(26), border: Border.all(color: failed ? Tokens.redText : Tokens.edge)),
            child: Row(children: [
              Expanded(
                child: Semantics(
                  liveRegion: true,
                  label: words, // (the seconds aren't read out each second)
                  excludeSemantics: true,
                  child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(s == TalkState.recording ? '$words · ${_clock(talk.seconds)} / ${_clock(kTalkSeconds)}' : words,
                        maxLines: failed ? lines : 1,
                        overflow: TextOverflow.ellipsis,
                        style: t.bodySmall?.copyWith(color: failed ? Tokens.redText : Tokens.text, fontFeatures: const [FontFeature.tabularFigures()])),
                    if (s == TalkState.recording) ...[
                      const SizedBox(height: 6),
                      LinearProgressIndicator(value: talk.level, borderRadius: BorderRadius.circular(4), color: Tokens.red), // (the real level, at once)
                    ],
                  ]),
                ),
              ),
              if (talk.canRetry) IconButton(tooltip: 'Try again', onPressed: talk.retry, icon: const Icon(Icons.refresh_rounded)),
              IconButton(tooltip: failed ? 'Close' : 'Cancel', onPressed: talk.cancel, icon: const Icon(Icons.close_rounded)),
            ]),
          );
        },
      );
}

String _clock(int s) => '${s ~/ 60}:${(s % 60).toString().padLeft(2, '0')}';
