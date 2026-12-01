// A task's result is Markdown, drawn as the chat draws it (2026-11-23: the news routine's card showed "**Global and National Headlines**").
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/task_card.dart';

void main() {
  testWidgets('a task card shows its result without the Markdown markers', (tester) async {
    final session = Session();
    addTearDown(session.dispose);
    final task = Task.fromJson({'id': 'T1', 'prompt': 'tell me the news', 'status': 'done', 'agent': 'computer',
                                'result': 'Here are the news:\n\n**Global Headlines**\n- one'});
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: session,
      child: MaterialApp(home: Scaffold(body: TaskCard(task: task))),
    ));
    final shown = tester.widgetList<RichText>(find.byType(RichText)).map((r) => r.text.toPlainText()).join('\n');
    expect(shown, contains('Global Headlines'));
    expect(shown, isNot(contains('**')));
    expect(shown, contains('• one'));
  });
}
