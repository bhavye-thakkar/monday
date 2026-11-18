// The owner's MCP servers as the PC reports them (core/remote.py /remote/mcp, docs/adr/0016): each one's state, what it offers and where
// it runs (always the PC: the phone starts nothing). Switching one on or off needs this phone's control (Settings → Phone on the PC).
// No command, address, header or secret ever reaches the phone; MCP calls appear as task steps, and their approvals in Approvals.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../core/session.dart';
import '../theme.dart';

class McpPage extends StatefulWidget {
  const McpPage({super.key});

  @override
  State<McpPage> createState() => _McpPageState();
}

class _McpPageState extends State<McpPage> {
  List<McpServer>? servers;
  McpSummary? summary;
  String? error;
  int _seen = 0; // the session's mcpVersion this list was read at: a newer one (MCP_CHANGED) reads it again, live (docs/adr/0023)

  @override
  void initState() {
    super.initState();
    _seen = context.read<Session>().mcpVersion;
    _load();
  }

  Future<void> _load() async {
    final api = context.read<Session>().api;
    if (api == null) return setState(() => error = 'Not paired.');
    try {
      final got = await api.mcp();
      if (mounted) {
        setState(() {
          summary = got.summary;
          servers = got.servers;
          error = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => error = e.reason);
    }
  }

  Future<void> _switch(McpServer m, bool on) async {
    final api = context.read<Session>().api;
    if (api == null) return;
    try {
      await api.setMcpEnabled(m.id, on);
      await _load();
    } on ApiException catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Not switched: ${e.reason}')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final s = context.watch<Session>();
    final canControl = s.hello?.canControl ?? false;
    if (s.mcpVersion != _seen) {
      _seen = s.mcpVersion;
      WidgetsBinding.instance.addPostFrameCallback((_) => mounted ? _load() : null);
    }
    final list = servers;
    return Scaffold(
      appBar: AppBar(title: const Text('MCP servers')),
      body: RefreshIndicator(
        color: Tokens.orange,
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.fromLTRB(Tokens.gutter, 12, Tokens.gutter, 24),
          children: [
            if (summary != null)
              Text('${summary!.connected} connected of ${summary!.enabled} switched on · ${summary!.tools} tools usable'
                  '${summary!.attention > 0 ? ' · ${summary!.attention} need you on the PC' : ''}', style: t.bodySmall),
            if (error != null) Padding(padding: const EdgeInsets.only(top: 12), child: Text(error!, style: const TextStyle(color: Tokens.redText))),
            if (list == null && error == null) const Padding(padding: EdgeInsets.only(top: 40), child: Center(child: CircularProgressIndicator())),
            if (list != null && list.isEmpty) Padding(padding: const EdgeInsets.only(top: 40), child: Text('No MCP servers on the PC yet.', style: t.titleMedium)),
            for (final m in list ?? const <McpServer>[])
              Padding(
                padding: const EdgeInsets.only(top: 10),
                child: Card(
                  child: ListTile(
                    title: Text(m.name.isEmpty ? m.id : m.name),
                    subtitle: Text('${_word(m.state)} · ${m.transport} · runs on ${m.runsOn}\n${m.tools} tools, ${m.usable} usable'
                        '${m.error != null && m.error!.isNotEmpty && m.state != 'connected' ? '\n${m.error}' : ''}'),
                    isThreeLine: true,
                    leading: Icon(Icons.circle, size: 12, color: stateColor(m.state == 'auth_required' || m.state == 'invalid' ? 'failed' : m.state)),
                    trailing: Switch(value: m.enabled, onChanged: canControl ? (on) => _switch(m, on) : null),
                    onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => _McpServerPage(m.id, m.name))),
                  ),
                ),
              ),
            const SizedBox(height: 12),
            Text(canControl ? 'Servers are added, given access and removed on the PC: Settings → MCP servers.'
                : 'This phone may only look: switching needs its control, set on the PC in Settings → Phone.', style: t.bodySmall),
          ],
        ),
      ),
    );
  }
}

String _word(String s) => switch (s) {
      'connected' => 'Connected',
      'connecting' => 'Connecting…',
      'disabled' => 'Off',
      'disconnected' => 'Disconnected',
      'auth_required' => 'Authentication required',
      'invalid' => 'Configuration invalid',
      'error' => 'Error',
      _ => s.isEmpty ? 'N/A' : s,
    };

class _McpServerPage extends StatefulWidget {
  const _McpServerPage(this.id, this.name);
  final String id;
  final String name;

  @override
  State<_McpServerPage> createState() => _McpServerPageState();
}

class _McpServerPageState extends State<_McpServerPage> {
  McpServerDetail? d;
  String? error;

  @override
  void initState() {
    super.initState();
    () async {
      try {
        final got = await context.read<Session>().api!.mcpServer(widget.id);
        if (mounted) setState(() => d = got);
      } on ApiException catch (e) {
        if (mounted) setState(() => error = e.reason);
      }
    }();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final x = d;
    return Scaffold(
      appBar: AppBar(title: Text(widget.name)),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(Tokens.gutter, 12, Tokens.gutter, 24),
        children: [
          if (error != null) Text(error!, style: const TextStyle(color: Tokens.redText)),
          if (x == null && error == null) const Center(child: CircularProgressIndicator()),
          if (x != null) ...[
            Text('${_word(x.server.state)} · ${x.server.transport} · runs on ${x.server.runsOn}', style: t.bodySmall),
            if (x.server.description.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: Text(x.server.description)),
            const SizedBox(height: 14),
            Text('TOOLS', style: t.labelSmall),
            for (final tool in x.tools)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: Icon(Icons.circle, size: 10, color: tool.usable ? Tokens.greenText : Tokens.textOff),
                title: Text(tool.name),
                subtitle: Text('${tool.category}${tool.description.isNotEmpty ? ' · ${tool.description}' : ''}', maxLines: 3, overflow: TextOverflow.ellipsis),
              ),
            if (x.tools.isEmpty) Text('None listed (it isn\'t connected, or it has none).', style: t.bodySmall),
            const SizedBox(height: 10),
            Text('${x.resources} resources · ${x.prompts.length} prompts${x.prompts.isEmpty ? '' : ': ${x.prompts.join(', ')}'}', style: t.bodySmall),
          ],
        ],
      ),
    );
  }
}
