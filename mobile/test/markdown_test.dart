// The PC's replies are Markdown; the phone shows them as its window does, never with the markers (2026-10-31: raw "**" on the phone).
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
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

  // 2026-12-23: the owner's 11:00 news on the phone, every headline followed by its whole address
  test('a link is its words: in a list, a heading, bold, with brackets, or still being written', () {
    const url = 'https://news.google.com/rss/articles/CBMi_a-b?oc=5';
    expect(plainWords('- [Theft bid in Gondal]($url)\n- [[Video] Surat (2026)](https://a.in/b_(c)_d) today'), '• Theft bid in Gondal\n• [Video] Surat (2026) today');
    expect(plainWords('### [One]($url)\n**[Two]($url) and more** _see [Three](https://a.in)_'), 'One\nTwo and more see Three');
    expect(plainWords('Read [the page](https://news.goo'), 'Read the page');
    expect(plainWords('a[0](x) and [ ] and [mail](mailto:a@b.c)'), 'a[0](x) and [ ] and [mail](mailto:a@b.c)', reason: 'only web pages');
  });

  // 2026-12-23: Read aloud went on to the sources' titles and "(I searched the web and read 2 pages; …)"
  test('read aloud: the answer, never its sources, their numbers or the marks', () {
    expect(spokenWords('Gold is **up** [1]. It rose [2, 3] today.\n\n**Sources**\n[1] [Gold today](https://a.in/x)\n\n_(I searched the web.)_'),
        'Gold is up. It rose today.');
    expect(spokenWords('Cold tonight.\n\nSources:\n[1] [IMD](https://imd.in)'), 'Cold tonight.');
    expect(spokenWords('Sources: two studies say so.'), 'Sources: two studies say so.');
  });

  testWidgets('a tap on a link opens its page, in a list and in bold, selectable or not', (tester) async {
    final opened = <Object?>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('monday/files'), (c) async {
      opened.add((c.method, (c.arguments as Map)['url']));
      return null;
    });
    await tester.pumpWidget(const MaterialApp(
        home: Scaffold(body: SelectionArea(child: MarkdownBody('- [Theft bid](https://a.in/1_x)\n\n**[Second](https://a.in/2)**'
            '\n\nIt is at https://a.in/3_(y)?b=1. Not all of it: https://a.in/four…')))));
    await tester.tapOnText(find.textRange.ofSubstring('Theft bid'));
    await tester.tapOnText(find.textRange.ofSubstring('Second'));
    await tester.tapOnText(find.textRange.ofSubstring('a.in/3_(y)'));  // (2026-12-25: an address as it stands, without the sentence's full stop)
    await tester.tapOnText(find.textRange.ofSubstring('a.in/four'));  // (one cut short is no link: nothing opens)
    await tester.pumpAndSettle();
    expect(opened, [('openLink', 'https://a.in/1_x'), ('openLink', 'https://a.in/2'), ('openLink', 'https://a.in/3_(y)?b=1')]);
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
  testWidgets('a table is a table: its bars and dashes gone, a short row filled up, the words around it kept, wider than the phone or not', (tester) async {
    tester.view
      ..devicePixelRatio = 1
      ..physicalSize = const Size(320, 640);
    addTearDown(tester.view.reset);
    await tester.pumpWidget(const MaterialApp(home: Scaffold(body: MarkdownBody('Two ways:\n\n| Way | **Read** | a \\| b |\n|:--|---|:-:|\n| No index, so every row is looked at one by one | slow |\n| Index | `fast` | yes |\n\nThat is all.'))));
    expect(tester.takeException(), isNull);
    final table = tester.widget<Table>(find.byType(Table));
    expect(table.children.map((r) => r.children.length), [3, 3, 3]);
    final words = [for (final t in tester.widgetList<Text>(find.byType(Text))) t.textSpan?.toPlainText() ?? t.data];
    expect(words, containsAll(['Two ways:', 'Way', 'Read', 'a | b', 'slow', 'fast', 'That is all.']));
    expect(words.where((w) => w!.contains('---') || w.startsWith('|')), isEmpty);
    await tester.pumpWidget(const MaterialApp(home: MarkdownBody('either a | b\nor c | d')));
    expect(find.byType(Table), findsNothing, reason: 'bars alone are words');
  });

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
