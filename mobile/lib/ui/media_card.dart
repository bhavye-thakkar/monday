// The PC's sound on Home (2026-12-23, docs/adr/0058): what plays there and the keys for it and for the volume, as Windows says it now: asked when
// Home opens, when it is pulled down and after each press, never in between. A PC that doesn't know the question, or a phone without control: no card.
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../core/api.dart';
import '../core/session.dart';

class MediaCard extends StatefulWidget {
  const MediaCard({super.key});
  @override
  State<MediaCard> createState() => MediaCardState();
}

class MediaCardState extends State<MediaCard> {
  Map<String, dynamic>? _now;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load([String? op]) async {
    final api = context.read<Session>().api;
    if (api == null || _busy && op != null) return;
    if (op != null) setState(() => _busy = true);
    String? say;
    try {
      final got = await api.media(op);
      if (op != null && (got['ok'] != true || got['verified'] == false)) say = '${got['text'] ?? ''}';
      if (mounted) setState(() => _now = got);
    } on ApiException catch (e) {
      if (op != null) say = e.reason; // (only a press is answered: the card just isn't there on a PC without this)
    } finally {
      if (mounted) {
        if (op != null) setState(() => _busy = false);
        if (say?.isNotEmpty ?? false) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(say!)));
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final now = _now;
    if (now == null) return const SizedBox.shrink();
    final t = Theme.of(context).textTheme;
    final m = now['media'] as Map?, volume = (now['volume'] as num?)?.toInt(), muted = now['muted'] == true, playing = m?['status'] == 'playing';
    String word(String k) => '${m?[k] ?? ''}'.trim();
    final title = m == null ? 'Nothing is playing' : (word('title').isEmpty ? word('name') : word('title'));
    final line = [if (m != null && word('title').isNotEmpty) ...[word('artist'), word('name')], if (volume != null) muted ? 'Muted' : 'Volume $volume %']
        .where((w) => w.isNotEmpty)
        .join(' · ');
    Widget key(String op, String tip, IconData icon) => IconButton(tooltip: tip, onPressed: _busy ? null : () => load(op), icon: Icon(icon));
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 8, 4),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('Sound on the PC', style: t.labelSmall),
            const SizedBox(height: 4),
            Text(title, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.labelLarge),
            if (line.isNotEmpty) Text(line, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.bodySmall),
            Wrap(children: [
              if (m != null) ...[
                key('previous', 'Previous track', Icons.skip_previous_rounded),
                key(playing ? 'pause' : 'play', playing ? 'Pause' : 'Play', playing ? Icons.pause_rounded : Icons.play_arrow_rounded),
                key('next', 'Next track', Icons.skip_next_rounded),
              ],
              key('down', 'Quieter', Icons.volume_down_rounded),
              key('up', 'Louder', Icons.volume_up_rounded),
              key(muted ? 'unmute' : 'mute', muted ? 'Unmute' : 'Mute', muted ? Icons.volume_off_rounded : Icons.volume_mute_rounded),
            ]),
          ]),
        ),
      ),
    );
  }
}
