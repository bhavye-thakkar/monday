// The PC's replies are Markdown; the phone shows them as its window does, never with the markers (2026-10-31: raw "**" on the phone).
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/ui/chat_page.dart';

void main() {
  test('bold, code, fences, headings and bullets: the words kept, the markers gone', () {
    final s = markdownSpan('Enable **“Install unknown apps”** then run `adb install`.\n### Steps\n- one\n* two\n```dart\nx = 1;\n```', null);
    expect(s.toPlainText(), 'Enable “Install unknown apps” then run adb install.\nSteps\n• one\n• two\nx = 1;');
    final bold = s.children!.whereType<TextSpan>().firstWhere((c) => c.text == '“Install unknown apps”');
    expect(bold.style?.fontWeight, FontWeight.w700);
  });

  test('plain words stay as they are', () {
    expect(markdownSpan('2 * 3 = 6, nothing *odd* here', null).toPlainText(), '2 * 3 = 6, nothing *odd* here');
  });
}
