// The shapes the PC's remote API answers with (core/remote.py). Every field is what Core reported; nothing here invents a value:
// a missing progress is null, not 0 %, and a missing state is the empty word.

String _s(Object? v) => v == null ? '' : v.toString();
int? _i(Object? v) =>
    v is int ? v : (v is num ? v.toInt() : int.tryParse(_s(v)));
double? _d(Object? v) => v is num ? v.toDouble() : double.tryParse(_s(v));
bool _b(Object? v) => v == true || v == 1 || v == 'true';
Map<String, dynamic> _m(Object? v) =>
    v is Map ? Map<String, dynamic>.from(v) : <String, dynamic>{};
List<Map<String, dynamic>> _ml(Object? v) =>
    v is List ? v.map(_m).toList() : const [];
List<String> _sl(Object? v) => v is List
    ? v.map(_s).where((x) => x.isNotEmpty).toList()
    : (v is String && v.isNotEmpty ? [v] : const []);

class PcInfo {
  final String id;
  final String name;
  final String version;
  const PcInfo({required this.id, required this.name, required this.version});
  factory PcInfo.fromJson(Map<String, dynamic> j) =>
      PcInfo(id: _s(j['id']), name: _s(j['name']), version: _s(j['version']));
}

/// What `GET /remote/hello` says: reachability, Core's state word, how many tasks run, what this device may do.
class Hello {
  final PcInfo pc;
  final String
      state; // Core's own state word: IDLE, PLANNING, THINKING, EXECUTING, WAITING_FOR_PERMISSION
  final int tasksRunning;
  final bool canApprove;
  final bool canControl;
  final bool? personal; // may see the PC's clipboard and notes; null: a PC that doesn't know the right (2026-12-23, docs/adr/0058)
  final double serverTime;
  final List<String>
      lanUrls; // where the PC answers now, its own addresses (docs/adr/0031); an older PC names none
  final String? publicUrl; // the tunnel's, when one is up
  const Hello({
    required this.pc,
    required this.state,
    required this.tasksRunning,
    required this.canApprove,
    required this.canControl,
    this.personal,
    required this.serverTime,
    this.lanUrls = const [],
    this.publicUrl,
  });
  /// The same PC with what an event changed: its name and addresses stay (until 2026-12-23 every CORE_STATE lost the addresses).
  Hello copyWith({String? state, int? tasksRunning, bool? canApprove, bool? canControl, bool? personal, double? serverTime}) => Hello(
        pc: pc,
        state: state ?? this.state,
        tasksRunning: tasksRunning ?? this.tasksRunning,
        canApprove: canApprove ?? this.canApprove,
        canControl: canControl ?? this.canControl,
        personal: personal ?? this.personal,
        serverTime: serverTime ?? this.serverTime,
        lanUrls: lanUrls,
        publicUrl: publicUrl,
      );
  factory Hello.fromJson(Map<String, dynamic> j) {
    final caps = _m(j['capabilities']);
    final a = _m(j['addresses']);
    return Hello(
      pc: PcInfo.fromJson(_m(j['pc'])),
      state: _s(j['state']),
      tasksRunning: _i(j['tasks_running']) ?? 0,
      canApprove: _b(caps['approve']),
      canControl: _b(caps['control']),
      personal: caps.containsKey('personal') ? _b(caps['personal']) : null,
      serverTime: _d(j['time']) ?? 0,
      lanUrls: _sl(a['lan']),
      publicUrl: a['public'] == null ? null : _s(a['public']),
    );
  }
}

/// A file on the PC that came with an answer.
typedef PcFile = ({String name, String path, int? size, String mime});

class Message {
  final int id;
  final String role; // user | assistant | system
  String text;
  final double ts;
  final String? taskId;
  final String source; // window, phone:<name>, voice…
  final String? model;
  final String? bot; // which of the owner's bots said it
  final int?
      replyTo; // the prompt this row answers, as the PC linked them (docs/adr/0023)
  bool streaming;
  String? writer; // the AI writing it just now, while it streams: when another takes over, it starts over
  String intent; // a prompt the PC took up: what it read it as (CHAT, RESEARCH, TOOL…); '' until the PC says (PROMPT_ROUTED)
  List<String> reactions; // the owner's reactions on it (2026-12-18)
  final int? editOf; // a new version (an edit, Regenerate) of the owner's message with this id
  final List<int> hides; // what was said after the version it replaced: gone with that one (2026-12-20)
  final List<PcFile> files; // an answer's own files, on the PC (2026-12-24)
  final List<String> options; // the answers to a question of Monday's (2026-12-28)
  Message({
    required this.id,
    required this.role,
    required this.text,
    required this.ts,
    this.taskId,
    this.source = '',
    this.model,
    this.bot,
    this.replyTo,
    this.streaming = false,
    this.intent = '',
    this.reactions = const [],
    this.editOf,
    this.hides = const [],
    this.files = const [],
    this.options = const [],
  });
  factory Message.fromJson(Map<String, dynamic> j) => Message(
        id: _i(j['id']) ?? 0,
        role: _s(j['role']),
        text: _s(j['text']),
        ts: _d(j['ts']) ?? 0,
        taskId: j['task_id'] == null ? null : _s(j['task_id']),
        source: _s(j['source']),
        model: j['model'] == null ? null : _s(j['model']),
        bot: j['bot'] == null ? null : _s(j['bot']),
        replyTo: _i(j['reply_to']),
        intent: j['intent'] == null ? '' : _s(j['intent']),
        reactions: [for (final e in (j['reactions'] as List? ?? const [])) _s(e)],
        editOf: _i(j['edit_of']),
        hides: [for (final e in (j['hides'] as List? ?? const [])) if (_i(e) != null) _i(e)!],
        files: [
          for (final e in (j['files'] as List? ?? const []))
            if (e is Map && e['path'] is String) (name: _s(e['name']), path: e['path'] as String, size: _i(e['size']), mime: _s(e['mime']))
        ],
        options: [for (final e in (j['options'] as List? ?? const [])) if (e is String) e],
      );
}

class Step {
  final int n;
  final String tool;
  final String action;
  final String target;
  final String status; // running | done | failed | pending
  final String? verified; // true | false | unknown | null
  final double? took;
  final String label; // the step in the PC's words; '' from a PC not updated yet
  const Step({
    required this.n,
    required this.tool,
    required this.action,
    required this.target,
    required this.status,
    this.verified,
    this.took,
    this.label = '',
  });

  /// The step as a line says it: "Open Notepad"; a bare tool name ("mcp__computer__launch_app") as words, "Launch app".
  String get words {
    if (label.isEmpty) {
      final inner = [tool, action, target].where((w) => w.isNotEmpty).join(' › ');
      return inner.isEmpty ? 'step $n' : inner;
    }
    final bare = label.split('__').last.replaceAll('_', ' ').trim();
    return label.contains(RegExp(r'\W')) || bare.isEmpty ? label : bare[0].toUpperCase() + bare.substring(1);
  }

  factory Step.fromJson(Map<String, dynamic> j) => Step(
        n: _i(j['n']) ?? 0,
        tool: _s(j['tool']),
        action: _s(j['action']),
        target: _s(j['target']),
        status: _s(j['status']),
        verified: j['verified'] == null ? null : _s(j['verified']),
        took: _d(j['took']),
        label: _s(j['label']),
      );
}

class Task {
  final String id;
  final String prompt;
  String status; // queued | running | waiting | verifying | done | failed | cancelled | interrupted
  final String agent; // the PC's key for it (its colour); `who` is the name shown
  final String who;
  final double? started;
  double? ended;
  String? result;
  String? error;
  List<Step> steps;
  int? progressDone; // only when the PC counted real steps
  int? progressTotal;
  final String source;
  final String
      now; // what Monday is doing right now, as the PC said it ('' when it didn't)
  final List<String> files; // what the task made or changed on the PC: paths only, never contents
  final String? testsLine; // a coding task's tests, in the PC's words; null: no code changed, or a PC that doesn't send it (2026-12-24)
  String? verdict; // the owner's 👍 'good' / 👎 'bad' on it, as the PC keeps it (2026-12-01); null when not rated
  Task({
    required this.id,
    required this.prompt,
    required this.status,
    required this.agent,
    this.who = '',
    this.started,
    this.ended,
    this.result,
    this.error,
    this.steps = const [],
    this.progressDone,
    this.progressTotal,
    this.source = '',
    this.now = '',
    this.files = const [],
    this.testsLine,
    this.verdict,
  });
  factory Task.fromJson(Map<String, dynamic> j) {
    final p = _m(j['progress']);
    return Task(
      id: _s(j['id']),
      prompt: _s(j['prompt']),
      status: _s(j['status']),
      agent: _s(j['agent']),
      who: _s(j['who'] ?? j['agent']),
      started: _d(j['started']),
      ended: _d(j['ended']),
      result: j['result'] == null ? null : _s(j['result']),
      error: j['error'] == null ? null : _s(j['error']),
      steps: _ml(j['steps']).map(Step.fromJson).toList(),
      progressDone: _i(p['done']),
      progressTotal: _i(p['total']),
      source: _s(j['source']),
      now: _s(j['now']),
      files: _sl(j['files']),
      testsLine: j['tests_line'] == null ? null : _s(j['tests_line']),
      verdict: j['verdict'] == null ? null : _s(j['verdict']),
    );
  }
  bool get live =>
      status == 'queued' ||
      status == 'running' ||
      status == 'waiting' ||
      status == 'verifying'; // (the PC checks the screen or the tests before it says done)
}

/// One question an agent asks before it goes on (Claude Code's AskUserQuestion): the options are its own words.
class AskQuestion {
  final String question;
  final bool multi;
  final List<(String, String)> options; // (label, description)
  const AskQuestion(this.question, this.multi, this.options);
  factory AskQuestion.fromJson(Map<String, dynamic> j) => AskQuestion(_s(j['question']), j['multiSelect'] == true, [
        for (final o in (j['options'] as List? ?? const []).whereType<Map>())
          if (_s(o['label']).isNotEmpty) (_s(o['label']), _s(o['description'])),
      ]);
}

/// A permission request waiting for the owner (router.permit asked): one decision, allow or deny, nothing in between.
class Approval {
  final String id;
  final String? taskId;
  final String what;
  final String risk;
  final double askedAt;
  final String? agent;
  // one of the owner's own agents asks (docs/adr/0055), not Monday: another route answers it, and it may carry questions, a plan or flags
  final bool ask, plan, canNote;
  final String place;
  final List<String> flags;
  final List<AskQuestion> questions;
  const Approval(
      {required this.id,
      this.taskId,
      required this.what,
      required this.risk,
      required this.askedAt,
      this.agent,
      this.ask = false,
      this.plan = false,
      this.canNote = false,
      this.place = '',
      this.flags = const [],
      this.questions = const []});
  factory Approval.fromAsk(Map<String, dynamic> j) => Approval(
        id: _s(j['id']),
        taskId: j['task_id'] == null ? null : _s(j['task_id']),
        what: _s(j['what']),
        risk: _s(j['risk']),
        askedAt: _d(j['asked_at']) ?? 0,
        agent: j['agent'] == null ? null : _s(j['agent']),
        ask: true,
        plan: j['plan'] == true,
        canNote: j['can_note'] == true,
        place: [_s(j['place']), _s(j['project'])].where((x) => x.isNotEmpty).join(' · '),
        flags: [for (final f in j['flags'] as List? ?? const []) _s(f)],
        questions: [
          for (final q in (j['questions'] as List? ?? const []).whereType<Map>()) AskQuestion.fromJson(Map<String, dynamic>.from(q)),
        ],
      );
  factory Approval.fromJson(Map<String, dynamic> j) => Approval(
        id: _s(j['id']),
        taskId: j['task_id'] == null ? null : _s(j['task_id']),
        what: _s(j['what']),
        risk: _s(j['risk']),
        askedAt: _d(j['asked_at']) ?? 0,
        agent: j['agent'] == null ? null : _s(j['agent']),
      );
}

/// One row of the island's agent list: who is working on what, as Core reports it (never a made-up percentage).
class AgentRow {
  final String id;
  final String name;
  final String kind; // bot | coder | computer | research | watched
  final String? taskId;
  final String state; // idle | working | waiting | done | failed
  final String step;
  final String tool;
  final bool waitingForApproval;
  final int? progressDone;
  final int? progressTotal;
  final String? result;
  final String? error;
  const AgentRow({
    required this.id,
    required this.name,
    required this.kind,
    this.taskId,
    required this.state,
    required this.step,
    required this.tool,
    required this.waitingForApproval,
    this.progressDone,
    this.progressTotal,
    this.result,
    this.error,
  });
  factory AgentRow.fromJson(Map<String, dynamic> j) {
    final p = _m(j['progress']);
    return AgentRow(
      id: _s(j['id']),
      name: _s(j['name']),
      kind: _s(j['kind']),
      taskId: j['task_id'] == null ? null : _s(j['task_id']),
      state: _s(j['state']),
      step: _s(j['step']),
      tool: _s(j['tool']),
      waitingForApproval: _b(j['waiting']),
      progressDone: _i(p['done']),
      progressTotal: _i(p['total']),
      result: j['result'] == null ? null : _s(j['result']),
      error: j['error'] == null ? null : _s(j['error']),
    );
  }
}

/// One event of Core's bus as the remote stream relays it (`GET /remote/events`).
/// A prompt written here and not taken by the PC yet: sent when the PC is back, kept on the phone meanwhile.
class PendingSend {
  final String clientId; // the PC answers the same prompt once, however often it is sent
  final String text;
  final int tempId;
  final int? editOf; // a new version of the owner's last message (2026-12-18)
  final double at;
  String? error;
  bool refused = false; // the PC said no: shown with its error, never sent again by itself
  PendingSend(this.clientId, this.text, this.tempId, {this.editOf, double? at}) : at = at ?? DateTime.now().millisecondsSinceEpoch / 1000;

  /// Too old to be done unasked: "shut it down", written last night, must not meet the PC this evening.
  bool get stale => DateTime.now().millisecondsSinceEpoch / 1000 - at > 12 * 3600;

  Map<String, dynamic> toJson() => {'id': clientId, 'text': text, 'at': at, if (editOf != null) 'edit_of': editOf};
  factory PendingSend.fromJson(Map<String, dynamic> j) => PendingSend(_s(j['id']), _s(j['text']), 0, editOf: _i(j['edit_of']), at: _d(j['at']));
}

const kStaleWords = 'Not sent: the PC was away for more than 12 hours. Send it again if you still want it.';

class RemoteEvent {
  final int? id;
  final String type;
  final double ts;
  final String? taskId;
  final Map<String, dynamic> data;
  const RemoteEvent(
      {this.id,
      required this.type,
      required this.ts,
      this.taskId,
      required this.data});
  factory RemoteEvent.fromJson(Map<String, dynamic> j) => RemoteEvent(
        id: _i(j['id']),
        type: _s(j['type']),
        ts: _d(j['ts']) ?? 0,
        taskId: j['task_id'] == null ? null : _s(j['task_id']),
        data: _m(j['data']),
      );
}

/// A chat model reported by Monday Core's live registry (`GET /remote/models`).
class ChatModel {
  final String id;
  final String provider;
  final String providerLabel;
  final String name;
  final String where;
  final bool available;
  final bool? vision;
  final bool? tools;
  final bool? thinking;
  final bool forChat;
  final String detail;
  final bool selected;
  const ChatModel({
    required this.id,
    required this.provider,
    required this.providerLabel,
    required this.name,
    required this.where,
    required this.available,
    required this.forChat,
    required this.detail,
    required this.selected,
    this.vision,
    this.tools,
    this.thinking,
  });
  factory ChatModel.fromJson(Map<String, dynamic> j) => ChatModel(
        id: _s(j['id']),
        provider: _s(j['provider']),
        providerLabel: _s(j['provider_label']),
        name: _s(j['name']),
        where: _s(j['where']),
        available: _b(j['available']),
        vision: j['vision'] == null ? null : _b(j['vision']),
        tools: j['tools'] == null ? null : _b(j['tools']),
        thinking: j['thinking'] == null ? null : _b(j['thinking']),
        forChat: j['for_chat'] == null || _b(j['for_chat']),
        detail: _s(j['detail']),
        selected: _b(j['selected']),
      );
}

/// The selected preference and what Core will actually try first, including local offline fallback.
class ModelRegistry {
  final String selected;
  final String? previous;
  final String? effective;
  final String? effectiveId;
  final String internet;
  final List<ChatModel> models;
  const ModelRegistry(
      {required this.selected,
      this.previous,
      this.effective,
      this.effectiveId,
      required this.internet,
      required this.models});
  factory ModelRegistry.fromJson(Map<String, dynamic> j) => ModelRegistry(
        selected: _s(j['selected']),
        previous: j['previous'] == null ? null : _s(j['previous']),
        effective: j['effective'] == null ? null : _s(j['effective']),
        effectiveId: j['effective_id'] == null ? null : _s(j['effective_id']),
        internet: _s(j['internet']),
        models: _ml(j['models']).map(ChatModel.fromJson).toList(),
      );
  ModelRegistry withSelection(String id) => ModelRegistry(
        selected: id,
        previous: selected,
        effective: effective,
        effectiveId: effectiveId,
        internet: internet,
        models: models
            .map((m) => ChatModel(
                  id: m.id,
                  provider: m.provider,
                  providerLabel: m.providerLabel,
                  name: m.name,
                  where: m.where,
                  available: m.available,
                  vision: m.vision,
                  tools: m.tools,
                  thinking: m.thinking,
                  forChat: m.forChat,
                  detail: m.detail,
                  selected: m.id == id,
                ))
            .toList(),
      );
}

/// What pairing gives the phone, once (`POST /remote/pair`). The secret is written to secure storage and never shown again.
class Pairing {
  final String deviceId;
  final String secret;
  final PcInfo pc;
  final String fingerprint; // SHA-256 of the PC's self-signed certificate, hex
  final String? lanUrl;
  final List<String> lanUrls; // every LAN address the PC has (docs/adr/0031)
  final String? publicUrl;
  const Pairing({
    required this.deviceId,
    required this.secret,
    required this.pc,
    required this.fingerprint,
    this.lanUrl,
    this.lanUrls = const [],
    this.publicUrl,
  });
  factory Pairing.fromJson(Map<String, dynamic> j) {
    final a = _m(j['addresses']);
    return Pairing(
      deviceId: _s(j['device_id']),
      secret: _s(j['secret']),
      pc: PcInfo.fromJson(_m(j['pc'])),
      fingerprint: _s(j['fingerprint']).toLowerCase().replaceAll(':', ''),
      lanUrl: a['lan'] == null ? null : _s(a['lan']),
      lanUrls: _sl(a['lans']),
      publicUrl: a['public'] == null ? null : _s(a['public']),
    );
  }

  /// The same pairing with the certificate the phone checked against the code (docs/adr/0033) as the one it pins.
  Pairing pinned(String fp) => Pairing(
      deviceId: deviceId, secret: secret, pc: pc, fingerprint: fp, lanUrl: lanUrl, lanUrls: lanUrls, publicUrl: publicUrl);
}

/// The PC's MCP servers (`GET /remote/mcp`, docs/adr/0016): counts as the PC's hub reported them.
class McpSummary {
  final int servers;
  final int enabled;
  final int connected;
  final int tools;
  final int attention;
  const McpSummary(
      {required this.servers,
      required this.enabled,
      required this.connected,
      required this.tools,
      required this.attention});
  factory McpSummary.fromJson(Map<String, dynamic> j) => McpSummary(
        servers: _i(j['servers']) ?? 0,
        enabled: _i(j['enabled']) ?? 0,
        connected: _i(j['connected']) ?? 0,
        tools: _i(j['tools']) ?? 0,
        attention:
            (j['attention'] is List) ? (j['attention'] as List).length : 0,
      );
}

/// One server: its state, what it offers, where it runs. Never its command, address, headers or secrets (the PC doesn't send them).
class McpServer {
  final String id;
  final String name;
  final String description;
  final String transport;
  final bool enabled;
  final String
      state; // connected | connecting | disabled | disconnected | auth_required | invalid | error
  final String? error;
  final String runsOn;
  final int tools;
  final int usable;
  const McpServer({
    required this.id,
    required this.name,
    required this.description,
    required this.transport,
    required this.enabled,
    required this.state,
    this.error,
    required this.runsOn,
    required this.tools,
    required this.usable,
  });
  factory McpServer.fromJson(Map<String, dynamic> j) {
    final c = _m(j['counts']);
    return McpServer(
      id: _s(j['id']),
      name: _s(j['name']),
      description: _s(j['description']),
      transport: _s(j['transport']),
      enabled: _b(j['enabled']),
      state: _s(j['state']),
      error: j['error'] == null ? null : _s(j['error']),
      runsOn: _s(j['runs_on']).isEmpty ? 'the PC' : _s(j['runs_on']),
      tools: _i(c['tools']) ?? 0,
      usable: _i(c['usable']) ?? 0,
    );
  }
}

class McpTool {
  final String name;
  final String description;
  final String category; // in the owner's words: "Reads only", "Changes data"…
  final bool usable;
  const McpTool(
      {required this.name,
      required this.description,
      required this.category,
      required this.usable});
  factory McpTool.fromJson(Map<String, dynamic> j) => McpTool(
      name: _s(j['name']),
      description: _s(j['description']),
      category: _s(j['category']),
      usable: _b(j['usable']));
}

class McpServerDetail {
  final McpServer server;
  final List<McpTool> tools;
  final int resources;
  final List<String> prompts;
  const McpServerDetail(
      {required this.server,
      required this.tools,
      required this.resources,
      required this.prompts});
  factory McpServerDetail.fromJson(Map<String, dynamic> j) => McpServerDetail(
        server: McpServer.fromJson(j),
        tools: _ml(j['tools']).map(McpTool.fromJson).toList(),
        resources: _i(j['resources']) ?? 0,
        prompts: (j['prompts'] is List)
            ? (j['prompts'] as List).map(_s).toList()
            : const [],
      );
}

/// One limit of an AI tool's plan, as the tool itself left it on the PC; [used] null when it gave no % (no bar is drawn then).
class PlanWindow {
  final String name;
  final int? used;
  final String value; // "93% used", in the PC's words
  final String heat; // ok | high | full | ''
  final String resets;
  const PlanWindow({required this.name, this.used, required this.value, required this.heat, required this.resets});
  factory PlanWindow.fromJson(Map<String, dynamic> j) =>
      PlanWindow(name: _s(j['name']), used: _i(j['used']), value: _s(j['value']), heat: _s(j['heat']), resets: _s(j['resets']));
}

class PlanCard {
  final String name;
  final String plan;
  final String status;
  final String words; // the status in the PC's words: "Up to date", "Last known", "Limit reached"…
  final String note;
  final String age; // how old the reading is
  final List<PlanWindow> windows;
  const PlanCard(
      {required this.name, required this.plan, required this.status, required this.words, required this.note, required this.age, required this.windows});
  factory PlanCard.fromJson(Map<String, dynamic> j) => PlanCard(
        name: _s(j['name']),
        plan: _s(j['plan']),
        status: _s(j['status']),
        words: _s(j['words']),
        note: _s(j['note']),
        age: _s(j['age']),
        windows: _ml(j['windows']).map(PlanWindow.fromJson).toList(),
      );
}

/// A past answer to a permission request (`GET /remote/decisions`): the words that were asked, how it ended, when and by whom.
class Decision {
  final Approval ask;
  final String status; // GRANTED | DENIED | EXPIRED (nobody answered in time)
  final double at;
  final String by;
  const Decision({required this.ask, required this.status, required this.at, required this.by});
  factory Decision.fromJson(Map<String, dynamic> j) =>
      Decision(ask: Approval.fromJson(j), status: _s(j['status']), at: _d(j['decided_at']) ?? _d(j['asked_at']) ?? 0, by: _s(j['by']));
  String get word => switch (status) { 'GRANTED' => 'Allowed', 'DENIED' => 'Denied', _ => 'Expired' };
  String get byWords => by.startsWith('phone:')
      ? 'on ${by.substring(6)}'
      : switch (by) { 'desktop' || 'window' || 'notch' => 'on the PC', 'voice' => 'by voice', 'timeout' => 'no answer in time', 'task-ended' => 'its task ended', _ => by };
}

/// What Core already holds, for Home (`GET /remote/home`, 2026-12-02). A part the PC didn't give is null: it is not shown, never a 0.
class HomeInfo {
  final double at; // when the PC counted it
  final List<PlanCard> usage;
  final Map<String, dynamic>? week, today;
  final List<Decision>? decisions;
  final List<({String name, String status})>? tools; // the AI tools installed on the PC, as Core last saw them
  final double? toolsAt;
  final bool canUnlock; // the PC is locked now and Monday may open it (docs/adr/0072)
  const HomeInfo({required this.at, this.usage = const [], this.week, this.today, this.decisions, this.tools, this.toolsAt, this.canUnlock = false});
  factory HomeInfo.fromJson(Map<String, dynamic> j) => HomeInfo(
        at: _d(j['at']) ?? 0,
        usage: _ml(j['usage']).map(PlanCard.fromJson).toList(),
        week: j['week'] == null ? null : _m(j['week']),
        today: j['today'] == null ? null : _m(j['today']),
        decisions: j['decisions'] == null ? null : _ml(j['decisions']).map(Decision.fromJson).toList(),
        tools: j['tools'] == null ? null : _ml(j['tools']).map((t) => (name: _s(t['name']), status: _s(t['status']))).toList(),
        toolsAt: _d(j['tools_at']),
        canUnlock: _b(j['can_unlock']),
      );
}

/// One file a task changed (`GET /remote/tasks/{id}/changes`): its name, and its lines against the last commit when git could say.
class ChangedFile {
  final String name;
  final int? added, removed;
  const ChangedFile({required this.name, this.added, this.removed});
  factory ChangedFile.fromJson(Map<String, dynamic> j) => ChangedFile(name: _s(j['name']), added: _i(j['added']), removed: _i(j['removed']));
}
