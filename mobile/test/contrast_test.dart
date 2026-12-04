// Both looks can be read (2026-12-02): every colour that is words, on the three grounds words stand on, WCAG's 4.5 (the dark look's quietest
// grey is as it was: 3). Choosing the look redraws what is open and keeps what is written.
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:monday_companion/core/api.dart';
import 'package:monday_companion/core/credentials.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/prefs.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/main.dart';
import 'package:monday_companion/theme.dart';
import 'package:monday_companion/ui/chat_page.dart';
import 'package:provider/provider.dart';

double _ratio(Color a, Color b) {
  final l = [a.computeLuminance(), b.computeLuminance()]..sort();
  return (l[1] + 0.05) / (l[0] + 0.05);
}

void main() {
  tearDown(() => Tokens.light = false);

  for (final light in [false, true]) {
    test('words can be read in the ${light ? 'light' : 'dark'} look', () {
      Tokens.light = light;
      final words = {
        'text': Tokens.text, 'textNav': Tokens.textNav, 'textMuted': Tokens.textMuted, 'textOff': Tokens.textOff, 'icon': Tokens.icon,
        'orange': Tokens.orange, 'greenText': Tokens.greenText, 'redText': Tokens.redText, 'amber': Tokens.amber, 'blue': Tokens.blue,
      };
      for (final MapEntry(key: name, value: c) in words.entries) {
        for (final ground in [Tokens.rail, Tokens.card, Tokens.chip]) {
          expect(_ratio(c, ground), greaterThanOrEqualTo(name == 'textOff' && !light ? 3.0 : 4.5), reason: '$name on $ground');
        }
      }
      for (final (name, c, ground) in [
        ('the main pill', Tokens.onPrimary, Tokens.primary),
        ('another pill', Tokens.text, Tokens.button),
        ('a warning', Tokens.redText, Tokens.redBg),
        ('the count on Tasks', Tokens.onPrimary, Tokens.blue),
      ]) {
        expect(_ratio(c, ground), greaterThanOrEqualTo(4.5), reason: name);
      }
      expect([for (final w in ['working', 'done', 'waiting', 'failed', 'idle']) tintOf(w)],
          [Tokens.tintRunning, Tokens.tintDone, Tokens.tintAsk, Tokens.tintFailed, null]);
    });
  }

  testWidgets('the look changes in place', (tester) async {
    FlutterSecureStorage.setMockInitialValues({});
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    addTearDown(tester.platformDispatcher.clearAllTestValues);
    addTearDown(() => prefs.setLook('dark'));
    const creds = Credentials(deviceId: '1', secret: 's', pc: PcInfo(id: 'pc', name: 'Test PC', version: 't'), fingerprint: '');
    final s = Session()
      ..api = RemoteApi(creds)
      ..creds = creds
      ..state = Connection.reconnecting;
    addTearDown(s.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(value: s, child: const CompanionApp()));
    await tester.tap(find.text('Chat'));
    await tester.pump(const Duration(milliseconds: 400));
    final box = find.descendant(of: find.byType(ChatPage), matching: find.byType(TextField));
    await tester.enterText(box, 'half a thought');
    Color page() => Theme.of(tester.element(box)).scaffoldBackgroundColor;
    Color? ground() => tester.widget<TextField>(box).decoration!.fillColor;
    expect((page(), ground()), (const Color(0xFF000000), const Color(0xFF141518)));
    await prefs.setLook('phone');
    await tester.pump();
    expect(page(), const Color(0xFF000000), reason: 'the phone is dark now');
    tester.platformDispatcher.platformBrightnessTestValue = Brightness.light;
    await tester.pump();
    expect((page(), ground()), (const Color(0xFFF4F5F7), const Color(0xFFFFFFFF)));
    expect(find.text('half a thought'), findsOneWidget, reason: 'nothing written is lost');
    await prefs.setLook('dark');
    await tester.pump();
    expect((page(), ground()), (const Color(0xFF000000), const Color(0xFF141518)));
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 1));
  });
}
