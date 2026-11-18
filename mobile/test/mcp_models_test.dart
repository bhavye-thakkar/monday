// The phone's MCP models read what the PC's /remote/mcp really sends: the payloads below were captured on 2026-10-30 from a QA device
// paired with a test Core's HTTPS listener (core/remote.py), trimmed to two servers. States, counts, where each runs, the tools'
// categories in the owner's words; never a command, an address or a secret (the PC doesn't send them).
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/models.dart';

const listJson = r'''
{"summary": {"servers": 5, "enabled": 5, "connected": 3, "attention": [{"id": "e2e_notes_db", "name": "E2E Notes DB", "state": "invalid",
 "error": "Its folder isn't there: C:\\Users\\bhavy\\Monday MCP Servers\\e2e-notes-db"}, {"id": "github_no_token", "name": "GitHub (no token)",
 "state": "auth_required", "error": "The server wants authentication (HTTP 401): add or fix its token."}], "tools": 27},
 "servers": [{"id": "deepwiki", "name": "DeepWiki", "description": null, "transport": "http", "enabled": true, "state": "connected", "error": null,
 "since": 1793359235.8760638, "last_ok": 1793359487.4631453, "counts": {"tools": 3, "usable": 3, "resources": 0, "templates": 0, "prompts": 0},
 "requested": ["read"], "runs_on": "remote (reached by this PC)", "source": "added"},
 {"id": "github_no_token", "name": "GitHub (no token)", "description": null, "transport": "http", "enabled": true, "state": "auth_required",
 "error": "The server wants authentication (HTTP 401): add or fix its token.", "since": 1793359230.2913907, "last_ok": null,
 "counts": {"tools": 0, "usable": 0, "resources": 0, "templates": 0, "prompts": 0}, "requested": [], "runs_on": "remote (reached by this PC)",
 "source": "added"}]}
''';

const oneJson = r'''
{"id": "deepwiki", "name": "DeepWiki", "description": null, "transport": "http", "enabled": true, "state": "connected", "error": null,
 "counts": {"tools": 3, "usable": 3, "resources": 0, "templates": 0, "prompts": 0}, "requested": ["read"], "runs_on": "remote (reached by this PC)",
 "source": "added", "tools": [{"name": "ask_wiki_question", "description": "Ask any question about a GitHub repository's codebase and get an AI-powered answer\ngrounded in its DeepWiki.",
 "category": "Reads only", "usable": true}, {"name": "read_wiki_contents", "description": "View documentation about a GitHub repository.",
 "category": "Reads only", "usable": true}], "resources": 0, "prompts": []}
''';

void main() {
  test('the MCP list as the PC sends it', () {
    final j = jsonDecode(listJson) as Map<String, dynamic>;
    final s = McpSummary.fromJson(Map<String, dynamic>.from(j['summary'] as Map));
    expect([s.servers, s.enabled, s.connected, s.tools, s.attention], [5, 5, 3, 27, 2]);
    final servers = (j['servers'] as List).map((x) => McpServer.fromJson(Map<String, dynamic>.from(x as Map))).toList();
    final dw = servers.first;
    expect([dw.id, dw.name, dw.transport, dw.state], ['deepwiki', 'DeepWiki', 'http', 'connected']);
    expect([dw.tools, dw.usable, dw.enabled], [3, 3, true]);
    expect(dw.description, '', reason: 'a null description is no description, never the word "null"');
    expect(dw.runsOn, 'remote (reached by this PC)');
    expect(dw.error, isNull);
    final gh = servers[1];
    expect(gh.state, 'auth_required');
    expect(gh.error, contains('HTTP 401'));
  });

  test('one server and its tools', () {
    final d = McpServerDetail.fromJson(jsonDecode(oneJson) as Map<String, dynamic>);
    expect(d.server.name, 'DeepWiki');
    expect(d.tools.map((t) => t.name).toList(), ['ask_wiki_question', 'read_wiki_contents']);
    expect(d.tools.every((t) => t.usable && t.category == 'Reads only'), isTrue);
    expect([d.resources, d.prompts.length], [0, 0]);
  });
}
