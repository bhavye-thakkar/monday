// The PC's replies are Markdown; the phone shows them as its window does, never with the markers (2026-10-31: raw "**" on the phone).
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/chat_page.dart';

void main() {
  test('bold, code, fences, headings and bullets: the words kept, the markers gone', () {
    final s = markdownSpan('Enable **“Install unknown apps”** then run `adb install`.\n### Steps\n- one\n* two\n```dart\nx = 1;\n```', null);
    expect(s.toPlainText(), 'Enable “Install unknown apps” then run adb install.\nSteps\n• one\n• two\nx = 1;');
    final bold = s.children!.whereType<TextSpan>().firstWhere((c) => c.text == '“Install unknown apps”');
    expect(bold.style?.fontWeight, FontWeight.w700);
  });

  test('_words_ lean, a name_with_lines stays', () {
    final s = markdownSpan('_(I read 1 page)_ in my_file_name.py', null);
    expect(s.toPlainText(), '(I read 1 page) in my_file_name.py');
    expect((s.children!.first as TextSpan).style?.fontStyle, FontStyle.italic);
  });

  test('plain words stay as they are', () {
    expect(markdownSpan('2 * 3 = 6, nothing *odd* here', null).toPlainText(), '2 * 3 = 6, nothing *odd* here');
  });

  testWidgets('fenced code stands in a block of its own, a fence still being written too; no words are lost', (tester) async {
    await tester.pumpWidget(const MaterialApp(home: MarkdownBody('**Run** this:\n```bash\nls -la\n```\nthen:\n```\npwd')));
    expect(find.text('Run this:', findRichText: true), findsOneWidget);
    expect(find.text('then:', findRichText: true), findsOneWidget);
    for (final code in ['ls -la', 'pwd']) {
      expect(tester.widget<Text>(find.text(code)).style, Tokens.mono);
    }
    expect(find.text('\n'), findsNWidgets(3), reason: 'a line break between the blocks: what is copied across them stays apart');
  });

  // what shows of a reply that grows: all of it when it first shows and when it is done, never a letter ahead while it runs
  testWidgets('a reply being written runs on to its end', (tester) async {
    Widget at(String text, bool going) => MaterialApp(home: Writing(text, going: going));
    await tester.pumpWidget(at('Hello', true));
    expect(find.text('Hello', findRichText: true), findsOneWidget);
    await tester.pumpWidget(at('Hello there, नमस्ते', true));
    await tester.pump(const Duration(milliseconds: 40));
    await tester.pump(const Duration(milliseconds: 40));
    expect(find.text('Hello there, नमस्ते', findRichText: true), findsNothing);
    await tester.pumpAndSettle();
    expect(find.text('Hello there, नमस्ते', findRichText: true), findsOneWidget);
    await tester.pumpWidget(at('Hello there, नमस्ते. Done.', false));
    expect(find.text('Hello there, नमस्ते. Done.', findRichText: true), findsOneWidget);
  });
}
