// The phone's live view over one PC: the pairing, the connection state machine, the messages, tasks, approvals and agents as the
// PC reports them, and the event stream that keeps them current. One object, one source of truth for every screen.
//
// Connection words (what the owner sees): unpaired · connecting · connected · reconnecting · disconnected · authentication required.
// A send that finds the PC unreachable stays pending with its client id and is retried on reconnect; the PC treats a repeated
// client id as the same message, so nothing runs twice.
import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter/foundation.dart';

import 'package:flutter/widgets.dart';

import 'api.dart';
import 'credentials.dart';
import 'device.dart';
import 'models.dart';
import 'notices.dart';

enum Connection {
  unpaired,
  connecting,
  connected,
  reconnecting,
  disconnected,
  authRequired
}

extension ConnectionWords on Connection {
  String get word => switch (this) {
        Connection.unpaired => 'Not paired',
        Connection.connecting => 'Connecting',
        Connection.connected => 'Connected',
        Connection.reconnecting => 'Reconnecting',
        Connection.disconnected => 'Disconnected',
        Connection.authRequired => 'Authentication required',
      };
  String get key => switch (this) {
        Connection.connected => 'connected',
        Connection.connecting => 'connecting',
        Connection.reconnecting => 'reconnecting',
        Connection.disconnected => 'disconnected',
        Connection.authRequired => 'authentication required',
        Connection.unpaired => '',
      };
}

const _backoff = [1, 2, 4, 8, 15];
const _streamSilence = Duration(
    seconds:
        45); // the PC pings every 15 s; three missed pings is a dead stream

class Session extends ChangeNotifier {
  Session({CredentialStore? store}) : _store = store ?? CredentialStore();

  final CredentialStore _store;
  Credentials? creds;
  RemoteApi? _api;

  Connection state = Connection.unpaired;
  String? lastError; // the last connection or PC error, in words
  Hello? hello;
  ModelRegistry? modelRegistry;
  bool modelsLoading = false;
  bool _modelsRefreshAgain = false;
  bool modelSelectionBusy = false;
  String? modelsError;
  final List<Message> messages = [];
  final Map<String, Task> tasks = {};
  final List<Approval> approvals = [];
  List<AgentRow> agents = [];
  HomeInfo? home; // null: not asked yet, or a PC not updated yet (its parts of Home aren't shown)
  DateTime? _homeAt;
  Timer? _homeSoon;
  final List<PendingSend> pending = [];
  int? lastEventId;
  int mcpVersion =
      0; // one up per MCP_CHANGED: the MCP page reloads on it (docs/adr/0023)
  DateTime? _swept;
  int _tempId = -1;
  int _tries = 0;
  bool _closing = false;
  void Function()? _cancelStream;
  Timer? _retry;
  Timer? _again; // a message the PC was too busy for goes again
  Timer? _silence;
  DateTime _lastLine = DateTime.now(); // the stream's last line (a ping counts): the PC pings every 15 s
  final _rng = Random.secure();

  RemoteApi? get api => _api;
  @visibleForTesting
  set api(RemoteApi? a) => _api = a; // a stand-in PC for widget tests
  bool get paired => creds != null;
  bool get online => state == Connection.connected;
  List<Task> get liveTasks => tasks.values.where((t) => t.live).toList()
    ..sort((a, b) => (b.started ?? 0).compareTo(a.started ?? 0));
  List<Task> get recentTasks => tasks.values.toList()
    ..sort((a, b) => (b.started ?? 0).compareTo(a.started ?? 0));

  // -- lifecycle ------------------------------------------------------------------------------------------------------
  Future<void> start() async {
    creds = await _store.load();
    if (creds == null) {
      _set(Connection.unpaired);
      return;
    }
    _api = RemoteApi(creds!);
    for (final w in await _store.waiting()) { // (written while the PC was away, the app closed since)
      _show(PendingSend(w.clientId, w.text, _tempId--, editOf: w.editOf, at: w.at));
    }
    await connect();
  }

  @override
  void dispose() {
    _closing = true;
    _homeSoon?.cancel();
    _retry?.cancel();
    _again?.cancel();
    _silence?.cancel();
    _cancelStream?.call();
    _api?.close();
    super.dispose();
  }

  void _set(Connection s, [String? error]) {
    state = s;
    if (error != null) lastError = error;
    notifyListeners();
  }

  Future<void>? _connecting; // the connecting under way, and to which PC (or address of it)
  RemoteApi? _connectingTo;

  /// One at a time, whoever asks: the app coming back, the retry's clock, a tap (2026-12-23: each opened a stream of its own).
  Future<void> connect({bool quiet = false}) {
    final api = _api;
    if (api == null) return Future.value();
    if (_connecting != null && identical(api, _connectingTo)) return _connecting!;
    _connectingTo = api;
    return _connecting = _connect(api, quiet).whenComplete(() => _connected(api));
  }

  void _connected(RemoteApi to) {
    if (identical(to, _connectingTo)) _connecting = null;
  }

  Future<void> _connect(RemoteApi api, bool quiet) async {
    _retry?.cancel();
    if (!quiet) {
      _set(_tries == 0 ? Connection.connecting : Connection.reconnecting);
    }
    try {
      if (!await api.pick()) {
        final c = creds!;
        throw ApiException(
            0,
            unreachableWords(c.pc.name.isNotEmpty ? c.pc.name : 'The PC',
                hasPublic: c.publicUrl?.isNotEmpty == true));
      }
      final said = await api.hello();
      if (!identical(api, _api)) return; // (another address, another PC or none by now)
      hello = said;
      // the PC is idle, so nobody writes these any more: it restarted under them, or their end was missed (2026-12-24: "Answering" for good)
      final cut = said.state == 'IDLE' ? messages.where((m) => m.streaming).toList() : const <Message>[];
      await _learnAddresses(hello!);
      final loaded = await Future.wait([
        api.messages(limit: 50),
        api.tasks(),
        api.approvals(),
        api.agents(),
        api.asks(),
      ]);
      if (!identical(api, _api)) return;
      messages.removeWhere(cut.contains);
      _mergeMessages(loaded[0] as List<Message>);
      for (final t in loaded[1] as List<Task>) {
        tasks[t.id] = t;
      }
      approvals
        ..clear()
        ..addAll(loaded[2] as List<Approval>)
        ..addAll(loaded[4] as List<Approval>);
      agents = loaded[3] as List<AgentRow>;
      _tries = 0;
      lastError = null;
      _set(Connection.connected);
      unawaited(Device.checks(true));
      unawaited(refreshModels());
      unawaited(refreshHome());
      await _openStream();
      _connected(api); // (from here on a stream that breaks connects again, also while the waiting messages go)
      await _flushPending();
    } on ApiException catch (e) {
      if (!identical(api, _api)) return;
      if (e.unauthorized) {
        _set(Connection.authRequired, e.reason);
        return; // no retry: the credential is revoked or unknown; the owner pairs again
      }
      _scheduleRetry(e.reason);
    } catch (e) {
      if (identical(api, _api)) _scheduleRetry('$e');
    }
  }

  void _scheduleRetry(String why) {
    if (_closing) return;
    final wait = _backoff[min(_tries, _backoff.length - 1)];
    _tries += 1;
    _set(_tries >= 3 ? Connection.disconnected : Connection.reconnecting, why);
    _retry?.cancel();
    _retry = Timer(Duration(seconds: wait), connect);
    if (_tries >= 1) {
      unawaited(
          _rediscover()); // (2026-11-04: at the first failure, not the third: the PC changed address three times in a day)
    }
  }

  /// Where the PC answers now, as hello names it (docs/adr/0031): kept beside the address typed at pairing, so the phone follows the
  /// PC to a new router address, a VPN address or a tunnel's new name without a sweep. The typed address stays first; a tunnel the
  /// PC doesn't name now keeps its last name (it may come back).
  Future<void> _learnAddresses(Hello h) async {
    final c = creds;
    if (c == null) return;
    final lans = h.lanUrls.where((a) => a != c.lanUrl).toList();
    final public = h.publicUrl ?? c.publicUrl;
    if (listEquals(lans, c.lanUrls) && public == c.publicUrl) return;
    creds = c.withAddresses(lans: lans, public: public);
    _api?.creds = creds!;
    await _store.save(creds!);
  }

  /// The PC no longer answers where it was: look for it on this Wi-Fi by its pinned certificate, at most once a minute, and move to
  /// where it is now (a new address from the router). docs/adr/0023
  Future<void> _rediscover() async {
    final c = creds;
    if (c == null ||
        c.fingerprint.isEmpty ||
        (_swept != null &&
            DateTime.now().difference(_swept!) < const Duration(minutes: 1))) {
      return;
    }
    _swept = DateTime.now();
    final port = Uri.tryParse(c.lanUrl ?? '')?.port ?? 8790;
    final found = (await findPcs(fingerprint: c.fingerprint, port: port))
        .where((a) => a != c.lanUrl)
        .toList();
    if (found.isEmpty || _closing || !identical(creds, c)) return;
    creds = c.withAddresses(lan: found.first);
    await _store.save(creds!);
    _api?.close();
    _api = RemoteApi(creds!);
    await retryNow();
  }

  /// Called by the UI when the app comes back to the foreground or the owner taps Retry. Connected already, it reloads quietly: the
  /// "Connecting" banner no longer flashes on every return to the app or pull to refresh (2026-10-31); a failure still says so.
  Future<void> retryNow() async {
    _tries = 0;
    await connect(quiet: state == Connection.connected);
  }

  /// The PC's address across networks, typed here (docs/adr/0031): a phone away from the PC can't hear it from hello. Empty clears it.
  /// -> null, or why not.
  Future<String?> setPublicAddress(String text) async {
    final c = creds;
    if (c == null || _api == null) return 'Not paired.';
    final a = text.trim().isEmpty ? '' : cleanAddress(text);
    if (a == null) {
      return 'That isn\'t an address: it looks like https://your-name.ngrok-free.dev.';
    }
    creds = c.withAddresses(public: a);
    _api!.creds = creds!;
    await _store.save(creds!);
    await retryNow();
    return state == Connection.connected ? null : lastError;
  }

  // -- the event stream -----------------------------------------------------------------------------------------------
  Future<void> _openStream() async {
    _cancelStream?.call();
    final s = await _api!.events(lastEventId: lastEventId);
    _cancelStream = s.cancel;
    _armSilence();
    String? type;
    int? id;
    final data = StringBuffer();
    _lastLine = DateTime.now();
    s.lines.listen((line) {
      _lastLine = DateTime.now();
      _armSilence();
      if (line.isEmpty) {
        if (data.isNotEmpty) _onEvent(type, id, data.toString());
        type = null;
        id = null;
        data.clear();
        return;
      }
      if (line.startsWith(':')) return; // a ping
      final colon = line.indexOf(':');
      final field = colon < 0 ? line : line.substring(0, colon);
      var value = colon < 0 ? '' : line.substring(colon + 1);
      if (value.startsWith(' ')) value = value.substring(1);
      switch (field) {
        case 'event':
          type = value;
        case 'id':
          id = int.tryParse(value);
        case 'data':
          if (data.isNotEmpty) data.write('\n');
          data.write(value);
      }
    },
        onError: (Object e) => _streamDropped('$e'),
        onDone: () => _streamDropped('The PC closed the stream.'));
  }

  void _armSilence() {
    _silence?.cancel();
    _silence = Timer(
        _streamSilence,
        () => _streamDropped(
            'No sign of the PC for ${_streamSilence.inSeconds} s.'));
  }

  void _streamDropped(String why) {
    if (_closing) return;
    _silence?.cancel();
    _cancelStream?.call();
    _cancelStream = null;
    if (state == Connection.connected) _scheduleRetry(why);
  }

  /// Rung once, out of sight only: the 15-minute check may have rung it while the stream was away, and the stream brings what was missed again.
  Future<void> _notice(int? id, Map<String, dynamic> n) async {
    if (id != null) {
      if (id <= (await _store.seen() ?? 0)) return;
      await _store.setSeen(id);
    }
    if (WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) await ring(n);
  }

  void _onEvent(String? type, int? id, String raw) {
    Map<String, dynamic> j;
    try {
      final d = jsonDecode(raw);
      j = d is Map ? Map<String, dynamic>.from(d) : {'data': d};
    } catch (_) {
      return;
    }
    if (id != null) lastEventId = id;
    final ev = RemoteEvent.fromJson(
        {...j, if (type != null && j['type'] == null) 'type': type});
    apply(ev);
  }

  /// One event of the PC's bus, relayed: every change comes from here or from a reload, never from a guess.
  void apply(RemoteEvent ev) {
    final d = ev.data;
    switch (ev.type) {
      case 'MESSAGE_CREATED':
        final m = Message.fromJson(d);
        final replaces = (d['replaces'] as num?)
            ?.toInt(); // the streamed placeholder this stored reply stands for
        if (replaces != null) messages.removeWhere((x) => x.id == replaces);
        _upsertMessage(m);
        _settlePending(d['client_id'] as String?, m.id);
      case 'MESSAGE_UPDATED': // its reactions changed (2026-12-18)
        final id = (d['id'] as num?)?.toInt();
        for (final m in messages) {
          if (m.id == id) m.reactions = Message.fromJson(d).reactions;
        }
      case 'MESSAGE_DELTA':
        final mid = (d['message_id'] as num?)?.toInt();
        final text = d['text'] as String?;
        final delta = d['delta'] as String?;
        if (mid == null) return;
        var m = messages
            .cast<Message?>()
            .firstWhere((x) => x!.id == mid, orElse: () => null);
        if (m == null) {
          m = Message(
              id: mid,
              role: 'assistant',
              text: '',
              ts: ev.ts,
              taskId: ev.taskId,
              streaming: true,
              replyTo: (d['reply_to'] as num?)?.toInt());
          _upsertMessage(m);
        }
        if (m.writer != d['model']) {
          m.writer = d['model'] as String?;
          m.text = ''; // (the first one failed half-way: its words went with it, as in the PC's window)
        }
        if (text != null) {
          m.text = text;
        } else if (delta != null) {
          m.text += delta;
        }
        m.streaming = d['done'] != true;
      case 'PROMPT_ROUTED': // the PC took the prompt up: from now on its state is the PC's word (WORKING), not a timer here
        final pid = (d['message_id'] as num?)?.toInt();
        for (final p in messages) {
          if (p.id == pid) p.intent = (d['intent'] ?? '').toString();
        }
      case 'TASK_CREATED':
      case 'TASK_STARTED':
      case 'TASK_PROGRESS':
      case 'TASK_STEP':
      case 'TASK_COMPLETED':
      case 'TASK_FAILED':
      case 'TASK_CANCELLED':
      case 'TASK_INTERRUPTED':
      case 'TASK_WAITING':
        if (d['id'] != null) tasks[d['id'].toString()] = Task.fromJson(d);
        if (ev.type == 'TASK_COMPLETED' || ev.type == 'TASK_FAILED') _homeChanged();
      case 'PERMISSION_REQUIRED':
        final a = Approval.fromJson(d);
        approvals.removeWhere((x) => x.id == a.id);
        approvals.add(a);
      case 'PERMISSION_GRANTED':
      case 'PERMISSION_DENIED':
      case 'PERMISSION_EXPIRED':
        approvals.removeWhere((x) => x.id == d['id']?.toString());
        _homeChanged();
      case 'ASK': // one of the owner's own agents (docs/adr/0055)
        final a = Approval.fromAsk(d);
        approvals.removeWhere((x) => x.id == a.id);
        approvals.add(a);
      case 'ASK_DONE':
        approvals.removeWhere((x) => x.id == d['id']?.toString());
      case 'AGENTS':
        agents = ((d['agents'] as List?) ?? const [])
            .map((a) => AgentRow.fromJson(Map<String, dynamic>.from(a)))
            .toList();
      case 'NOTICE': // what the PC tells the owner (core/notices.py): a notification out of sight; in sight the page says it, and it counts as seen
        unawaited(_notice(ev.id, d));
        return;
      case 'CORE_STATE':
        if (hello != null && d['state'] != null) {
          hello = hello!.copyWith(
              state: d['state'].toString(),
              tasksRunning: (d['tasks_running'] as num?)?.toInt(),
              serverTime: ev.ts);
        }
      case 'MCP_CHANGED':
        mcpVersion++;
      case 'MODEL_CHANGED':
        final id = d['chat_model']?.toString();
        if (id != null && modelRegistry != null) {
          modelRegistry = modelRegistry!.withSelection(id);
        }
        unawaited(refreshModels());
      case 'CAPABILITIES': // this phone's permissions, changed on the PC: live, not at the next pairing
        final caps =
            Map<String, dynamic>.from(d['capabilities'] as Map? ?? const {});
        if (hello != null) {
          hello = hello!.copyWith(
              canApprove: caps['approve'] == true,
              canControl: caps['control'] == true,
              personal: caps['personal'] as bool?,
              serverTime: ev.ts);
        }
      case 'DEVICE_REVOKED':
        _cancelStream?.call();
        _set(Connection.authRequired, 'This phone was revoked on the PC.');
        unawaited(Device.checks(false));
        return;
      default:
        return; // an event the phone does not show
    }
    notifyListeners();
  }

  /// The thread's order: the PC's own rows by their number; after them what has none yet (a reply being written, words not sent: negative
  /// ids), as it came (2026-12-24: by id alone they stood before the oldest row, at the very top of the chat).
  static int _order(Message a, Message b) {
    if (a.id > 0 != b.id > 0) return a.id > 0 ? -1 : 1;
    if (a.id > 0) return a.id.compareTo(b.id);
    final at = a.ts.compareTo(b.ts);
    return at != 0 ? at : b.id.compareTo(a.id);
  }

  void _upsertMessage(Message m) {
    final i = messages.indexWhere((x) => x.id == m.id);
    if (i >= 0) {
      messages[i] = m;
    } else {
      messages.add(m);
      messages.sort(_order);
    }
  }

  void _mergeMessages(List<Message> loaded) {
    for (final m in loaded) {
      final i = messages.indexWhere((x) => x.id == m.id);
      if (i >= 0) {
        if (!messages[i].streaming) messages[i] = m;
      } else {
        messages.add(m);
      }
    }
    messages.sort(_order);
  }

  /// Older history, on demand (the thread never caps itself; it loads back in pages) -> whether there may be more: true too when the PC didn't
  /// answer just now, so that it is asked again (2026-12-23: "loading" stayed for good).
  Future<bool> loadOlder() async {
    if (_api == null) return false;
    final oldest = messages
        .where((m) => m.id > 0)
        .map((m) => m.id)
        .fold<int?>(null, (a, b) => a == null ? b : min(a, b));
    if (oldest == null) return false;
    final List<Message> older;
    try {
      older = await _api!.messages(before: oldest, limit: 50);
    } on ApiException {
      return true;
    }
    if (older.isEmpty) return false;
    _mergeMessages(older);
    notifyListeners();
    return true;
  }

  // -- sending --------------------------------------------------------------------------------------------------------
  String _clientId() => List.generate(
      16, (_) => _rng.nextInt(256).toRadixString(16).padLeft(2, '0')).join();

  Future<void> send(String text, {int? editOf}) async {
    final t = text.trim();
    if (t.isEmpty || _api == null) return;
    final p = PendingSend(_clientId(), t, _tempId--, editOf: editOf);
    _show(p);
    unawaited(_store.setWaiting(_waiting)); // (Android may end the app at any moment; a slow keystore never holds the prompt)
    await _deliver(p);
  }

  void _show(PendingSend p) {
    pending.add(p);
    messages.add(Message(id: p.tempId, role: 'user', text: p.text, ts: p.at, source: 'phone'));
    notifyListeners();
  }

  List<PendingSend> get _waiting => pending.where((p) => !p.refused).toList();

  Future<void> _deliver(PendingSend p) async {
    if (p.stale) {
      p.error = kStaleWords;
      p.refused = true;
      unawaited(_store.setWaiting(_waiting));
      return notifyListeners();
    }
    try {
      final r = await _api!.command(p.text, p.clientId, editOf: p.editOf);
      _settlePending(p.clientId, r.messageId);
      // The PC just answered, so it is reachable: a stream in backoff, or silent past a ping, would leave this prompt's task and its
      // Allow / Deny unseen for up to 45 s (11-30 "Hybernate the pc": 26 s, then sent again). Reopen it now; quiet when connected.
      if (state != Connection.connected || DateTime.now().difference(_lastLine) > const Duration(seconds: 17)) {
        unawaited(retryNow());
      }
    } on ApiException catch (e) {
      p.error = e.unreachable
          ? 'Not sent: the PC is unreachable. It will be sent when the PC is back.'
          : e.waits
              ? 'Not sent yet: the PC is busy (${e.reason}). It goes again in a moment.'
              : 'The PC refused it: ${e.reason}';
      p.refused = !e.waits; // a refusal is final; the owner can send again
      if (e.waits && !e.unreachable) {
        _again?.cancel();
        _again = Timer(const Duration(seconds: 20), _flushPending);
      }
      unawaited(_store.setWaiting(_waiting));
      notifyListeners();
      if (e.unauthorized) _set(Connection.authRequired, e.reason);
    }
  }

  void _settlePending(String? clientId, int messageId) {
    if (clientId == null) return;
    final i = pending.indexWhere((p) => p.clientId == clientId);
    if (i < 0) return;
    final p = pending.removeAt(i);
    unawaited(_store.setWaiting(_waiting));
    final mi = messages.indexWhere((m) => m.id == p.tempId);
    if (mi >= 0) {
      final old = messages[mi];
      if (messageId > 0 && messages.any((m) => m.id == messageId)) {
        messages
            .removeAt(mi); // the PC's own copy already arrived over the stream
      } else {
        messages[mi] = Message(
            id: messageId > 0 ? messageId : old.id,
            role: 'user',
            text: old.text,
            ts: old.ts,
            source: 'phone');
        messages.sort(_order);
      }
    }
    notifyListeners();
  }

  Future<void> _flushPending() async {
    for (final p in pending.where((p) => !p.refused).toList()) {
      await _deliver(p);
    }
  }

  String? pendingError(int messageId) => pending
      .cast<PendingSend?>()
      .firstWhere((p) => p!.tempId == messageId, orElse: () => null)
      ?.error;

  // -- prompts (docs/adr/0023): the owner's own rows of the thread and what answers them, linked by reply_to --------------------------
  /// The owner's prompts in the loaded thread, newest first (one still being sent included).
  List<Message> get prompts => messages.where((m) => m.role == 'user').toList()
    ..sort((a, b) => b.ts.compareTo(a.ts));

  /// The task a prompt started: its own task id, or a row answering it that names one.
  Task? taskFor(Message p) {
    final id = p.taskId ??
        messages
            .cast<Message?>()
            .firstWhere((m) => m!.replyTo == p.id && m.taskId != null,
                orElse: () => null)
            ?.taskId;
    return id == null ? null : tasks[id];
  }

  /// What Monday answered it, as it arrives (a reply still streaming included).
  List<Message> answersFor(Message p) => messages
      .where((m) => m.replyTo == p.id && m.role != 'user' && m.taskId == null)
      .toList();

  // -- actions on the PC ----------------------------------------------------------------------------------------------
  Future<String?> stop(String taskId) => _guard(() => _api!.stop(taskId));

  /// 👍 / 👎 on a finished task; the card lights the thumb once the PC kept it.
  Future<String?> rate(Task t, bool good, {String note = ''}) async {
    final err = await _guard(() => _api!.verdict(t.id, good, note: note));
    if (err == null) {
      t.verdict = good ? 'good' : 'bad';
      notifyListeners();
    }
    return err;
  }

  Future<String?> stopPrompt(int messageId) => _guard(() => _api!.stopPrompt(messageId));

  /// A reaction on a message, on or off again (2026-12-18): shown as the PC kept it.
  Future<String?> react(int messageId, String emoji) => _guard(() async {
        final got = await _api!.react(messageId, emoji);
        for (final m in messages) {
          if (m.id == messageId) m.reactions = got;
        }
        notifyListeners();
      });

  /// The thread as shown (2026-12-18): of a message the owner edited or asked again only its newest version, and only Monday's replies
  /// to that one (the PC keeps every version; its chat model reads the newest).
  List<Message> get shown {
    final newest = <int, int>{};
    for (final m in messages) {
      if (m.role == 'user' && m.editOf != null && (newest[m.editOf!] ?? -1) < m.id) newest[m.editOf!] = m.id;
    }
    if (newest.isEmpty) return messages;
    final hidden = <int>{for (final m in messages) ...m.hides};
    for (final m in messages) {
      if (m.role != 'user') continue;
      final root = m.editOf ?? (newest.containsKey(m.id) ? m.id : null);
      if (root != null && newest[root] != m.id) hidden.add(m.id);
    }
    return [for (final m in messages) if (!hidden.contains(m.id) && !hidden.contains(m.replyTo)) m];
  }

  /// The owner's newest message as shown: the one Edit and Regenerate make a new version of.
  int? get lastOwnId {
    for (final m in shown.reversed) {
      if (m.role == 'user' && m.id > 0) return m.id;
    }
    return null;
  }

  /// A fresh start, as the window's New chat: the line comes over the stream, nothing is cleared here.
  Future<String?> newChat() => _guard(() async {
        try {
          await _api!.newChat();
        } on ApiException catch (e) {
          throw e.status == 404 ? const ApiException(404, 'The PC needs an update for this.') : e;
        }
      });

  String? noteWhy; // the answer was taken but its note wasn't: why, in the PC's words

  Future<String?> decide(Approval a, bool allow, {Map<String, String>? answers, String note = ''}) async {
    noteWhy = null;
    final err = await _guard(() async {
      if (!a.ask) return _api!.decide(a.id, allow);
      noteWhy = await _api!.answerAsk(a.id, allow, answers: answers, note: note);
    });
    if (err == null) approvals.removeWhere((x) => x.id == a.id);
    notifyListeners();
    return err;
  }

  Future<void> refreshAgents() async {
    if (_api == null) return;
    try {
      agents = await _api!.agents();
      notifyListeners();
    } on ApiException {
      // the stream will say; the last list stays
    }
  }

  /// Home's numbers, as the PC holds them; [older]: only when the last ones are older than that. A failure says nothing about the
  /// connection: the last numbers stay, with their time.
  Future<void> refreshHome({Duration? older}) async {
    final api = _api, at = _homeAt;
    if (api == null || (older != null && at != null && DateTime.now().difference(at) < older)) return;
    final mine = _homeAt = DateTime.now();
    try {
      final got = await api.home();
      if (!identical(api, _api) || !identical(mine, _homeAt)) return; // (another PC, or none, by now; or asked again since: the newer answer counts)
      home = got;
      notifyListeners();
    } catch (_) {
      // (404: a PC not updated yet; unreachable: the stream says so)
    }
  }

  /// A task or a question ended: the numbers again, at most every 10 s.
  void _homeChanged() {
    if (_api == null || home == null) return;
    final wait = const Duration(seconds: 10) - DateTime.now().difference(_homeAt ?? DateTime(2000));
    _homeSoon ??= Timer(wait.isNegative ? Duration.zero : wait, () {
      _homeSoon = null;
      unawaited(refreshHome());
    });
  }

  /// Refreshes the registry from the paired PC. It is safe to call on reconnect or when the model menu opens; no model is hardcoded here.
  Future<void> refreshModels() async {
    if (_api == null || state != Connection.connected) return;
    if (modelsLoading) {
      _modelsRefreshAgain = true;
      return;
    }
    modelsLoading = true;
    notifyListeners();
    try {
      modelRegistry = await _api!.models();
      modelsError = null;
    } on ApiException catch (e) {
      modelsError = e.reason;
      if (e.unauthorized) {
        _set(Connection.authRequired, e.reason);
      }
    } catch (e) {
      modelsError = '$e';
    } finally {
      modelsLoading = false;
      notifyListeners();
      if (_modelsRefreshAgain) {
        _modelsRefreshAgain = false;
        unawaited(refreshModels());
      }
    }
  }

  /// A phone model change uses the same Core preference as the PC's notch and composer.
  Future<String?> selectModel(String id) async {
    if (_api == null || state != Connection.connected) {
      return 'The PC is not connected.';
    }
    if (hello?.canControl != true) {
      return 'This phone may not change the chat model.';
    }
    if (modelSelectionBusy) return null;
    modelSelectionBusy = true;
    notifyListeners();
    try {
      final message = await _api!.selectModel(id);
      if (modelRegistry != null) {
        modelRegistry = modelRegistry!.withSelection(id);
      }
      await refreshModels();
      return message;
    } on ApiException catch (e) {
      if (e.unauthorized) {
        _set(Connection.authRequired, e.reason);
      }
      return e.reason;
    } catch (e) {
      return '$e';
    } finally {
      modelSelectionBusy = false;
      notifyListeners();
    }
  }

  Future<Task?> loadTask(String id) async {
    if (_api == null) return null;
    try {
      final t = await _api!.task(id);
      tasks[t.id] = t;
      notifyListeners();
      return t;
    } on ApiException {
      return tasks[id];
    }
  }

  Future<String?> rotate() async {
    if (_api == null || creds == null) return 'Not paired.';
    try {
      final s = await _api!.rotate();
      creds = creds!.withSecret(s);
      await _store.save(creds!);
      _api!.creds = creds!;
      notifyListeners();
      return null;
    } on ApiException catch (e) {
      return e.reason;
    }
  }

  Future<String?> _guard(Future<void> Function() f) async {
    if (_api == null) return 'Not paired.';
    try {
      await f();
      return null;
    } on ApiException catch (e) {
      if (e.unauthorized) _set(Connection.authRequired, e.reason);
      return e.reason;
    }
  }

  // -- pairing --------------------------------------------------------------------------------------------------------
  Future<String?> pair(
      {required String address,
      required String code,
      required String deviceName,
      String? half}) async {
    try {
      final p = await PairingClient.pair(
          address: address, code: code, deviceName: deviceName, half: half);
      // The address the owner typed is the one that demonstrably reached the PC (on an emulator it is the host's loopback alias,
      // which the PC cannot know), so it stays the LAN address; the PC's public address (ngrok) is the fallback.
      creds = Credentials.fromPairing(p).withAddresses(lan: address.trim());
      await _store.save(creds!);
      _api?.close();
      _api = RemoteApi(creds!);
      _tries = 0;
      await connect();
      return null;
    } on ApiException catch (e) {
      return e.reason;
    } catch (e) {
      // anything else is said too, never left as a pairing that spins forever
      return 'Not paired: $e';
    }
  }

  /// The scanned code: the first of its addresses that answers with the certificate it names, then the pairing as typed (docs/adr/0058).
  Future<String?> pairFromLink(PairLink link, String deviceName) async {
    final address = await PairingClient.nearest(link);
    return address == null
        ? 'This phone can\'t reach the PC. Put both on the same Wi-Fi, then scan again.'
        : pair(address: address, code: link.code, deviceName: deviceName, half: link.half);
  }

  /// Forget this PC: tell it (so the credential dies there too), then clear the secure storage either way.
  Future<void> forget() async {
    try {
      await _api?.forget();
    } catch (_) {}
    _cancelStream?.call();
    _retry?.cancel();
    _silence?.cancel();
    _api?.close();
    _api = null;
    creds = null;
    hello = null;
    messages.clear();
    tasks.clear();
    approvals.clear();
    agents = [];
    home = null;
    _homeAt = null;
    _homeSoon?.cancel();
    _homeSoon = null;
    pending.clear();
    lastEventId = null;
    unawaited(Device.checks(false));
    await _store.clear();
    _set(Connection.unpaired);
  }
}
