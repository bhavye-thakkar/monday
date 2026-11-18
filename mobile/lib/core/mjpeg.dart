// The PC's screen as the phone receives it (core/remote.py, GET /remote/screen; docs/adr/0031): multipart/x-mixed-replace parts, each
// "--frame\r\n<headers>\r\n\r\n<JPEG bytes>\r\n" with Content-Length among the headers. One JPEG per frame comes out, read by its
// length, never by searching the picture's bytes. No package: the format is Monday's own listener's.
import 'dart:async';
import 'dart:typed_data';

/// The stream's bytes, in whatever chunks they arrive, to one Uint8List per frame.
StreamTransformer<List<int>, Uint8List> mjpegFrames() => StreamTransformer.fromBind((bytes) {
      final p = MjpegParser();
      return bytes.expand(p.feed);
    });

/// A JPEG's size in pixels from its frame header (SOF0..SOF3), without decoding the picture: (w, h), or null when it isn't a JPEG.
/// The screen view maps a tap on the phone to a point of the PC's desktop with it (2026-11-13).
({int w, int h})? jpegSize(Uint8List b) {
  if (b.length < 4 || b[0] != 0xFF || b[1] != 0xD8) return null;
  var i = 2;
  while (i + 9 < b.length) {
    if (b[i] != 0xFF) return null;
    final marker = b[i + 1];
    if (marker == 0xFF) {
      i += 1; // a fill byte
      continue;
    }
    if (marker == 0x01 || (marker >= 0xD0 && marker <= 0xD7)) {
      i += 2; // markers without a length
      continue;
    }
    if (marker >= 0xC0 && marker <= 0xC3) {
      return (w: (b[i + 7] << 8) | b[i + 8], h: (b[i + 5] << 8) | b[i + 6]);
    }
    i += 2 + ((b[i + 2] << 8) | b[i + 3]);
  }
  return null;
}

class MjpegParser {
  final _buf = <int>[];
  static final _length = RegExp(r'content-length:\s*(\d+)', caseSensitive: false);

  /// Feeds a chunk; returns the frames it completed (none, one or several).
  List<Uint8List> feed(List<int> chunk) {
    _buf.addAll(chunk);
    final out = <Uint8List>[];
    while (true) {
      final end = _headerEnd();
      if (end < 0) break;
      final head = String.fromCharCodes(_buf.sublist(0, end));
      final start = end + 4;
      final m = _length.firstMatch(head);
      if (m == null) {
        _buf.removeRange(0, start); // a part without a length (never Monday's): its head dropped, the stream goes on
        continue;
      }
      final n = int.parse(m[1]!);
      if (_buf.length < start + n) break;
      out.add(Uint8List.fromList(_buf.sublist(start, start + n)));
      _buf.removeRange(0, start + n);
    }
    return out;
  }

  int _headerEnd() {
    for (var i = 0; i + 3 < _buf.length; i++) {
      if (_buf[i] == 13 && _buf[i + 1] == 10 && _buf[i + 2] == 13 && _buf[i + 3] == 10) return i;
    }
    return -1;
  }
}
