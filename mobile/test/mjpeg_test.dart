// The PC's screen on the phone (docs/adr/0031): the stream read frame by frame (the parts come in chunks that split headers and
// pictures anywhere), and where a touch on the picture lands on the PC (2026-11-13).
import 'dart:convert';
import 'dart:typed_data';
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/mjpeg.dart';
import 'package:monday_companion/ui/screen_page.dart';

List<int> part(List<int> jpeg, {int n = 1}) =>
    [...ascii.encode('--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpeg.length}\r\nX-Frame: $n\r\n\r\n'), ...jpeg, 13, 10];

void main() {
  final a = [0xFF, 0xD8, 1, 2, 3, 13, 10, 13, 10, 7, 0xFF, 0xD9]; // a picture whose bytes hold a blank line: never read as a header
  final b = List<int>.generate(300, (i) => i % 251);

  test('two frames, however the chunks fall', () {
    final bytes = [...part(a), ...part(b, n: 2)];
    for (final cut in [1, 7, 40, 100, bytes.length - 3, bytes.length]) {
      final p = MjpegParser();
      final got = <Uint8List>[];
      for (var i = 0; i < bytes.length; i += cut) {
        got.addAll(p.feed(bytes.sublist(i, (i + cut).clamp(0, bytes.length))));
      }
      expect(got.length, 2, reason: 'chunks of $cut');
      expect(got[0], a);
      expect(got[1], b);
    }
  });

  test('a part without a length is dropped and the stream goes on', () {
    final p = MjpegParser();
    final got = p.feed([...ascii.encode('--frame\r\nContent-Type: text/plain\r\n\r\n'), ...part(a)]);
    expect(got.length, 1);
    expect(got[0], a);
  });

  test('the transformer gives one frame per part over a stream', () async {
    final frames = await Stream<List<int>>.fromIterable([part(a).sublist(0, 20), part(a).sublist(20), part(b)]).transform(mjpegFrames()).toList();
    expect(frames.map((f) => f.length), [a.length, b.length]);
  });

  test("a JPEG's size from its frame header, past the segments before it", () {
    List<int> seg(int marker, List<int> body) => [0xFF, marker, (body.length + 2) >> 8, (body.length + 2) & 0xFF, ...body];
    final head = [
      0xFF, 0xD8, //
      ...seg(0xE0, [...ascii.encode('JFIF'), 0, 1, 1, 0, 0, 1, 0, 1, 0, 0]), // APP0
      ...seg(0xDB, List.filled(65, 1)), ...seg(0xDB, List.filled(65, 2)), // two quantisation tables, as PIL writes them
      0xFF, // a fill byte before a marker
      ...seg(0xC0, [8, 0x01, 0xB4, 0x07, 0x80, 3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1]), // SOF0: 436 high, 1920 wide
      0xFF, 0xD9,
    ];
    expect(jpegSize(Uint8List.fromList(head)), (w: 1920, h: 436));
    expect(jpegSize(Uint8List.fromList(a)), isNull, reason: 'no frame header');
    expect(jpegSize(Uint8List.fromList(b)), isNull, reason: 'not a JPEG');
  });

  test('a touch lands on the PC through the black bars, the zoom and the move', () {
    const view = Size(400, 700), pc = Size(1920, 1080); // the 16:9 picture is 400 x 225, from y = 237.5
    Matcher at(double u, double v) => isA<Offset>().having((o) => o.dx, 'u', closeTo(u, 1e-9)).having((o) => o.dy, 'v', closeTo(v, 1e-9));
    expect(pictureFraction(const Offset(200, 350), view, pc), at(0.5, 0.5));
    expect(pictureFraction(const Offset(0, 237.5), view, pc), at(0, 0));
    expect(pictureFraction(const Offset(400, 462.5), view, pc), at(1, 1));
    expect(pictureFraction(const Offset(200, 100), view, pc), isNull, reason: 'the black bar above');
    expect(pictureFraction(const Offset(200, 600), view, pc), isNull, reason: 'the black bar below');
    expect(pictureFraction(const Offset(200, 350), view, Size.zero), isNull, reason: 'no picture yet');
    // zoomed 2x about the view's centre: the view's centre is still the picture's centre, and its left edge a quarter in
    const pan = Offset(-200, -350);
    expect(pictureFraction(const Offset(200, 350), view, pc, zoom: 2, pan: pan), at(0.5, 0.5));
    expect(pictureFraction(const Offset(0, 350), view, pc, zoom: 2, pan: pan), at(0.25, 0.5));
  });
}
