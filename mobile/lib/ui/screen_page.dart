// The PC's screen on the phone (docs/adr/0031): JPEG frames over the phone's own transport (core/remote.py, GET /remote/screen), as
// a page with Stop Monday (the owner watches what Monday does, from anywhere, and stops it), and as a small window over the pages
// while Monday works: touch and hold to move it, tap to open the page, ✕ to hide it until the next task. Nothing is recorded on
// either side.
import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/mjpeg.dart';
import '../core/session.dart';
import '../theme.dart';
import 'files_page.dart';

/// The live picture: subscribed while shown, opened again after a pause when the stream drops; the last frame stays meanwhile.
class ScreenLive extends StatefulWidget {
  const ScreenLive({super.key, this.width = 960, this.every = 0.7, this.caption = true, this.transform, this.onSize});
  final int width;
  final double every;
  final bool caption;
  final Matrix4? transform; // the picture zoomed and moved (the caption stays put)
  final ValueChanged<Size>? onSize; // each frame's size in pixels, for the screen view's hands
  @override
  State<ScreenLive> createState() => _ScreenLiveState();
}

class _ScreenLiveState extends State<ScreenLive> {
  Uint8List? _frame;
  DateTime? _at;
  String? _error;
  void Function()? _cancel;
  Timer? _again;
  Timer? _tick;
  bool _gone = false;

  @override
  void initState() {
    super.initState();
    _open();
    if (widget.caption) _tick = Timer.periodic(const Duration(seconds: 1), (_) => mounted ? setState(() {}) : null);
  }

  Future<void> _open() async {
    final api = context.read<Session>().api;
    if (api == null || _gone) return;
    try {
      final s = await api.screen(w: widget.width, every: widget.every);
      if (_gone) {
        s.cancel();
        return;
      }
      _cancel = s.cancel;
      s.frames.listen((f) {
        if (!mounted) return;
        final size = widget.onSize == null ? null : jpegSize(f);
        if (size != null) widget.onSize!(Size(size.w.toDouble(), size.h.toDouble()));
        setState(() {
          _frame = f;
          _at = DateTime.now();
          _error = null;
        });
      }, onError: (Object e) => _dropped('$e'), onDone: () => _dropped('The PC closed the picture.'));
    } on ApiException catch (e) {
      _dropped(e.reason, held: e.status == 423); // the owner pressed Stop on the PC: it says until when
    } catch (e) {
      _dropped('$e');
    }
  }

  void _dropped(String why, {bool held = false}) {
    if (!mounted || _gone) return;
    setState(() => _error = why);
    _cancel?.call();
    _cancel = null;
    _again?.cancel();
    _again = Timer(Duration(seconds: held ? 30 : 3), _open);
  }

  @override
  void dispose() {
    _gone = true;
    _cancel?.call();
    _again?.cancel();
    _tick?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final f = _frame;
    final age = _at == null ? null : DateTime.now().difference(_at!).inSeconds;
    final live = _error == null && f != null && (age ?? 99) < 5;
    final words = _error ?? (f == null ? 'Waiting for the first picture…' : live ? 'Live' : 'Live · $age s ago');
    return Stack(fit: StackFit.expand, children: [
      ColoredBox(
        color: Colors.black,
        child: f == null
            ? const Center(child: SizedBox(width: 22, height: 22, child: CircularProgressIndicator(strokeWidth: 2)))
            : Transform(
                transform: widget.transform ?? Matrix4.identity(),
                child: Image.memory(f, gaplessPlayback: true, fit: BoxFit.contain, filterQuality: FilterQuality.medium),
              ),
      ),
      if (widget.caption)
        Positioned(
          left: 8,
          right: 8, // (why there is no picture may take several lines, 2026-12-24)
          bottom: 8,
          child: Align(
            alignment: Alignment.bottomLeft,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
              decoration: BoxDecoration(color: Colors.black54, borderRadius: BorderRadius.circular(Tokens.radiusChip)),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                Container(width: 7, height: 7, decoration: BoxDecoration(color: live ? Tokens.green : Tokens.amber, shape: BoxShape.circle)),
                const SizedBox(width: 6),
                Flexible(child: Text(words, style: Theme.of(context).textTheme.labelSmall?.copyWith(color: Tokens.onBlack))),
              ]),
            ),
          ),
        ),
    ]);
  }
}

/// Where a touch at [p] lands on the PC's desktop (2026-11-13): (u, v) as fractions of the picture, which a view of size [view] shows
/// `contain`ed, zoomed by [zoom] and moved by [pan]; null on the black bars around it.
Offset? pictureFraction(Offset p, Size view, Size picture, {double zoom = 1, Offset pan = Offset.zero}) {
  if (picture.isEmpty || view.isEmpty) return null;
  final q = (p - pan) / zoom;
  final s = math.min(view.width / picture.width, view.height / picture.height);
  final w = picture.width * s, h = picture.height * s;
  final u = (q.dx - (view.width - w) / 2) / w, v = (q.dy - (view.height - h) / 2) / h;
  return u < 0 || u > 1 || v < 0 || v > 1 ? null : Offset(u, v);
}

/// The page: the screen large under the owner's finger (a tap clicks on the PC, a drag scrolls it, two fingers zoom), what runs now,
/// and Stop Monday.
class ScreenPage extends StatefulWidget {
  const ScreenPage({super.key});
  @override
  State<ScreenPage> createState() => _ScreenPageState();
}

/// What the last tap on the PC landed on (2026-11-29): where typing writes (true), not (false), or Windows couldn't say (null).
class TapSaid extends ChangeNotifier {
  bool? editable;
  void say(bool? e) {
    editable = e;
    notifyListeners();
  }
}

class _ScreenPageState extends State<ScreenPage> {
  final _tapSaid = TapSaid();

  @override
  void dispose() {
    _tapSaid.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = context.watch<Session>();
    final live = s.liveTasks;
    final pc = s.creds?.pc.name.isNotEmpty == true ? s.creds!.pc.name : 'The PC';
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: Text("$pc's screen"), actions: [
        IconButton(
          tooltip: 'Files on the PC',
          padding: const EdgeInsets.all(4),
          icon: const RoundIcon(Icons.folder_outlined),
          onPressed: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const FilesPage())),
        ),
      ]),
      body: Column(children: [
        Expanded(child: _ScreenHands(said: _tapSaid)),
        Material(
          color: Tokens.rail,
          child: SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(Tokens.gutter, 8, Tokens.gutter, 10),
              child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Tap to click on the PC · drag to scroll · two fingers to zoom',
                    style: t.bodySmall?.copyWith(color: Tokens.textMuted)),
                const SizedBox(height: 6),
                _Keyboard(said: _tapSaid),
                const SizedBox(height: 8),
                Row(children: [
                Expanded(
                  child: Text(
                    live.isEmpty
                        ? 'Monday is not running a task.'
                        : live.length == 1
                            ? 'Running: ${live.first.prompt}'
                            : '${live.length} tasks are running.',
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: t.bodyMedium?.copyWith(color: Tokens.textNav),
                  ),
                ),
                const SizedBox(width: 10),
                FilledButton.icon(
                  onPressed: live.isEmpty ? null : () => _stopAll(context, s),
                  style: FilledButton.styleFrom(backgroundColor: Tokens.red, foregroundColor: Colors.white, iconColor: Colors.white),
                  icon: const Icon(Icons.stop_circle_outlined),
                  label: const Text('Stop Monday'),
                ),
              ]),
              ]),
            ),
          ),
        ),
      ]),
    );
  }

  Future<void> _stopAll(BuildContext context, Session s) async {
    HapticFeedback.mediumImpact();
    final errors = <String>[];
    for (final t in s.liveTasks) {
      final e = await s.stop(t.id);
      if (e != null) errors.add(e);
    }
    if (!context.mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(errors.isEmpty ? 'Stopped.' : errors.join(' '))));
  }
}

/// Writing to the PC from the phone (2026-11-29). The owner: "right now I can see it and scroll it, but I also want to write to it from
/// there"; then "when I click on something … from which we can write … I'll have the physical keyboard in the phone … and it will be written
/// in the laptop too". A tap that lands where typing writes on the PC (the PC says so: computer.focus_editable) opens this with the phone's
/// own keyboard up; "Type on the PC" opens it too. What is typed here is written there as it is typed: the letters added since the last send,
/// the ones taken back as Backspaces (autocorrect's replacement is a few Backspaces and the new letters); Enter is Enter there. The keys below
/// press one key or shortcut on the PC; after one, this box starts again from where the PC's cursor is. Nothing is kept.
class _Keyboard extends StatefulWidget {
  const _Keyboard({this.said});
  final TapSaid? said;
  @override
  State<_Keyboard> createState() => _KeyboardState();
}

class _KeyboardState extends State<_Keyboard> {
  static const _keys = <(String, List<String>)>[
    ('Enter', ['enter']), ('⌫', ['backspace']), ('Tab', ['tab']), ('Esc', ['esc']),
    ('←', ['left']), ('→', ['right']), ('↑', ['up']), ('↓', ['down']),
    ('Select all', ['ctrl', 'a']), ('Copy', ['ctrl', 'c']), ('Paste', ['ctrl', 'v']), ('Undo', ['ctrl', 'z']),
  ];
  static const _quiet = Duration(milliseconds: 90); // letters typed this close together go in one input
  final _text = TextEditingController();
  final _focus = FocusNode();
  bool _open = false;
  int _gen = 0; // bumped by every new start (Close, a key, a tap): a send under way stops changing what it thinks the PC has
  String _sent = ''; // what the PC has from this box since it last started again
  Timer? _soon;
  Future<void>? _inflight; // the send under way: a key chip waits for it, a second send never runs beside it

  @override
  void initState() {
    super.initState();
    widget.said?.addListener(_tapped);
  }

  @override
  void dispose() {
    widget.said?.removeListener(_tapped);
    _soon?.cancel();
    _text.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _again() {
    _gen++;
    _text.clear(); // (a programmatic change: nothing is sent)
    _sent = '';
  }

  void _show() {
    setState(() => _open = true);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _focus.requestFocus(); // the phone's own keyboard comes up
    });
  }

  void _tapped() {
    final e = widget.said?.editable;
    _again(); // a tap moved the PC's cursor, whatever Windows said of it (review 2026-11-30: a null kept the old text, then Backspaces)
    if (e == true) _show();
    if (e == false) _focus.unfocus();
  }

  void _changed(String _) {
    _soon?.cancel();
    _soon = Timer(_quiet, _flush);
  }

  /// What the box holds that the PC doesn't have yet, sent; the send under way when there is one (a key chip awaits it).
  Future<void> _flush() => _inflight ??= _send().whenComplete(() => _inflight = null);

  Future<void> _send() async {
    final api = context.read<Session>().api;
    if (api == null) return;
    final gen = _gen;
    var failed = false;
    try {
      for (var round = 0; round < 50 && gen == _gen && _text.text != _sent; round++) {
        final now = _text.text.runes.toList(), was = _sent.runes.toList();
        var same = 0;
        while (same < now.length && same < was.length && now[same] == was[same]) {
          same++;
        }
        for (var back = was.length - same; back > 0; back -= 200) {
          await api.screenKey(const ['backspace'], times: math.min(back, 200));
          if (gen != _gen) return; // (a new start meanwhile: the box was emptied on purpose)
        }
        _sent = String.fromCharCodes(was.sublist(0, same)); // (the Backspaces landed: text failing after them never repeats them)
        if (same < now.length) {
          final add = String.fromCharCodes(now.sublist(same));
          await api.screenText(add, live: true);
          if (gen != _gen) return;
          _sent = String.fromCharCodes(now);
          if (add.contains('\n')) {
            _again(); // Enter went with it: what is above it on the PC is sent or done; an edit there must never re-send it
            return;
          }
        }
      }
    } on ApiException catch (e) {
      failed = true;
      _say(e.reason);
    } catch (e) {
      failed = true;
      _say('$e');
    } finally {
      if (mounted && !failed && gen == _gen && _text.text != _sent) {
        _soon?.cancel(); // (typed during the last round, or past the cap: sent too)
        _soon = Timer(_quiet, _flush);
      }
    }
  }

  Future<void> _press(List<String> keys) async {
    final api = context.read<Session>().api;
    if (api == null) return;
    HapticFeedback.selectionClick();
    _soon?.cancel();
    await _flush(); // (the letters typed before the key land before it)
    try {
      await api.screenKey(keys);
      _again(); // (an arrow or a shortcut moved the PC's cursor: this box starts from there)
    } on ApiException catch (e) {
      _say(e.reason);
    } catch (e) {
      _say('$e');
    }
  }

  void _say(String words) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(words), duration: const Duration(seconds: 2)));
  }

  @override
  Widget build(BuildContext context) {
    if (!_open) {
      return TextButton.icon(
        onPressed: _show,
        icon: const Icon(Icons.keyboard_outlined),
        label: const Text('Type on the PC'),
      );
    }
    return Column(mainAxisSize: MainAxisSize.min, children: [
      Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
        Expanded(
          child: TextField(
            controller: _text,
            focusNode: _focus,
            onChanged: _changed,
            minLines: 1,
            maxLines: 4,
            maxLength: 4000,
            keyboardType: TextInputType.multiline,
            autocorrect: false,
            enableSuggestions: false,
            decoration: const InputDecoration(hintText: 'Type here: it is written on the PC as you type', counterText: ''),
          ),
        ),
        IconButton(
          tooltip: 'Close the keyboard',
          onPressed: () {
            _focus.unfocus();
            _again();
            setState(() => _open = false);
          },
          icon: const Icon(Icons.keyboard_hide_outlined),
        ),
      ]),
      SizedBox(
        height: 48, // (a finger high; the chips look as they did: the room over them is part of it)
        child: ListView.separated(
          scrollDirection: Axis.horizontal,
          itemCount: _keys.length,
          separatorBuilder: (_, __) => const SizedBox(width: 6),
          itemBuilder: (_, i) => ActionChip(
            label: Text(_keys[i].$1),
            tooltip: 'Press ${_keys[i].$2.join('+')} on the PC',
            onPressed: () => _press(_keys[i].$2),
          ),
        ),
      ),
    ]);
  }
}

/// The PC under the owner's finger (2026-11-13): a tap clicks there on the PC (a second tap close by, soon after, lands on the same point:
/// a double-click), one finger dragged scrolls what is under it (the content follows the finger), two fingers zoom and move the picture
/// here. Each touch is one POST /remote/screen/input; a drag's travel goes out every 80 ms, one request at a time.
class _ScreenHands extends StatefulWidget {
  const _ScreenHands({this.said});
  final TapSaid? said; // told what each tap landed on: the keyboard comes up on a text box
  @override
  State<_ScreenHands> createState() => _ScreenHandsState();
}

class _ScreenHandsState extends State<_ScreenHands> {
  static const _maxZoom = 4.0, _every = Duration(milliseconds: 80), _again = Duration(milliseconds: 450);
  Size _picture = Size.zero; // the PC's picture in pixels, from the last frame
  double _zoom = 1, _z0 = 1;
  Offset _pan = Offset.zero;
  int _fingers = 0;
  bool _pinched = false; // two fingers this touch: no click, no scroll, until a new touch begins
  Offset? _scrollAt; // where the drag began on the PC, as fractions
  double _dy = 0; // the drag's travel not sent yet, in picture heights
  bool _sending = false;
  Timer? _flush;
  ({Offset p, Offset uv, DateTime at})? _lastTap;
  DateTime? _saidAt;

  @override
  void dispose() {
    _flush?.cancel();
    super.dispose();
  }

  Offset? _fraction(Offset p, Size view) => pictureFraction(p, view, _picture, zoom: _zoom, pan: _pan);

  void _tap(Offset p, Size view) {
    var uv = _fraction(p, view);
    if (uv == null || _pinched) return;
    final now = DateTime.now(), last = _lastTap;
    if (last != null && now.difference(last.at) < _again && (p - last.p).distance < 24) uv = last.uv; // a double-click's second click
    _lastTap = (p: p, uv: uv, at: now);
    HapticFeedback.selectionClick();
    _input('tap', uv).then((e) {
      if (mounted) widget.said?.say(e);
    });
  }

  void _start(ScaleStartDetails d, Size view) {
    _z0 = _zoom;
    _scrollAt = _fraction(d.localFocalPoint, view);
  }

  void _update(ScaleUpdateDetails d, Size view) {
    if (d.pointerCount > 1 || _pinched) {
      final z = (_z0 * d.scale).clamp(1.0, _maxZoom);
      final under = (d.localFocalPoint - d.focalPointDelta - _pan) / _zoom; // the picture's point the fingers were on...
      final pan = d.localFocalPoint - under * z; // ...stays under them
      setState(() {
        _zoom = z;
        _pan = Offset(pan.dx.clamp(view.width * (1 - z), 0.0), pan.dy.clamp(view.height * (1 - z), 0.0));
      });
      return;
    }
    if (_scrollAt == null || _picture.isEmpty) return;
    final shown = _picture.height * math.min(view.width / _picture.width, view.height / _picture.height) * _zoom;
    _dy += d.focalPointDelta.dy / shown;
    _flush ??= Timer(_every, _scroll);
  }

  Future<void> _scroll() async {
    _flush?.cancel();
    _flush = null;
    final at = _scrollAt;
    if (at == null || _sending || _dy == 0) return;
    final dy = _dy;
    _dy = 0;
    _sending = true;
    await _input('scroll', at, dy: dy);
    _sending = false;
    if (_dy != 0 && mounted) _flush ??= Timer(_every, _scroll); // what the finger did meanwhile
  }

  Future<bool?> _input(String kind, Offset uv, {double dy = 0}) async {
    final api = context.read<Session>().api;
    if (api == null) return null;
    try {
      return await api.screenInput(kind, uv.dx, uv.dy, dy: dy); // (a tap: whether it landed where typing writes)
    } on ApiException catch (e) {
      _say(e.reason);
    } catch (e) {
      _say('$e');
    }
    return null;
  }

  void _say(String why) {
    final now = DateTime.now();
    if (!mounted || (_saidAt != null && now.difference(_saidAt!) < const Duration(seconds: 3))) return;
    _saidAt = now;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(why)));
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final view = box.biggest;
        return Listener(
          onPointerDown: (_) {
            if (_fingers == 0) _pinched = false; // a new touch
            if (++_fingers > 1) _pinched = true;
          },
          onPointerUp: (_) => _fingers = math.max(0, _fingers - 1),
          onPointerCancel: (_) => _fingers = math.max(0, _fingers - 1),
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            dragStartBehavior: DragStartBehavior.down, // a pinch measured from the touch: the picture stays under the fingers
            onTapUp: (d) => _tap(d.localPosition, view),
            onScaleStart: (d) => _start(d, view),
            onScaleUpdate: (d) => _update(d, view),
            onScaleEnd: (_) => _scroll(),
            child: ClipRect(
              child: ScreenLive(
                width: 1080,
                every: 0.5,
                transform: Matrix4.identity()
                  ..translate(_pan.dx, _pan.dy)
                  ..scale(_zoom, _zoom),
                onSize: (s) => _picture = s,
              ),
            ),
          ),
        );
      });
}

/// The small window over the pages: top right at first; touch and hold, then drag, to move it; a tap opens the page; ✕ hides it.
class ScreenPip extends StatefulWidget {
  const ScreenPip({super.key, required this.onHide, this.low = false});
  final bool low; // on Home it begins over the tabs: at the top it would cover who is at work
  final VoidCallback onHide;
  @override
  State<ScreenPip> createState() => _ScreenPipState();
}

class _ScreenPipState extends State<ScreenPip> {
  static const _w = 168.0, _h = 94.5;
  Offset? _pos; // the top-left corner once moved; top right until then
  Offset? _from; // where it was when the hold began
  bool _dragging = false;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, box) {
      final pos = _pos ?? Offset(box.maxWidth - _w - 10, widget.low ? math.max(10, box.maxHeight - _h - 10) : 10);
      Offset clamp(Offset o) => Offset(o.dx.clamp(0.0, (box.maxWidth - _w).clamp(0.0, double.infinity)),
          o.dy.clamp(0.0, (box.maxHeight - _h).clamp(0.0, double.infinity)));
      return Stack(children: [
        Positioned(
          left: pos.dx,
          top: pos.dy,
          child: Semantics(
            container: true,
            button: true,
            label: "The PC's screen",
            child: GestureDetector(
              onTap: () => Navigator.of(context).push(MaterialPageRoute<void>(builder: (_) => const ScreenPage())),
              onLongPressStart: (_) {
                HapticFeedback.selectionClick();
                setState(() {
                  _dragging = true;
                  _from = pos;
                });
              },
              onLongPressMoveUpdate: (d) => setState(() => _pos = clamp(_from! + d.offsetFromOrigin)),
              onLongPressEnd: (_) => setState(() => _dragging = false),
              child: AnimatedScale(
                scale: _dragging ? 1.06 : 1,
                duration: const Duration(milliseconds: 120),
                child: Container(
                  width: _w,
                  height: _h,
                  decoration: BoxDecoration(
                    color: Colors.black,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: _dragging ? Tokens.orange : Tokens.edge, width: 1.5),
                    boxShadow: const [BoxShadow(color: Colors.black54, blurRadius: 14, offset: Offset(0, 6))],
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: Stack(children: [
                    const ScreenLive(width: 336, every: 1.0, caption: false),
                    Positioned(
                      right: 0,
                      top: 0,
                      child: Semantics(
                        button: true,
                        label: 'Hide the screen window',
                        child: GestureDetector(
                          behavior: HitTestBehavior.opaque,
                          onTap: widget.onHide,
                          // 26 to see, 48 to touch: a near miss opened the page (2026-12-24)
                          child: SizedBox.square(
                            dimension: 48,
                            child: Align(
                              alignment: Alignment.topRight,
                              child: Container(
                                width: 26,
                                height: 26,
                                alignment: Alignment.center,
                                decoration: const BoxDecoration(color: Colors.black45, borderRadius: BorderRadius.only(bottomLeft: Radius.circular(8))),
                                child: const Icon(Icons.close, size: 14, color: Tokens.onBlack),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ]),
                ),
              ),
            ),
          ),
        ),
      ]);
    });
  }
}
