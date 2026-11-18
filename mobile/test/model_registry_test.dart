import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:monday_companion/core/models.dart';
import 'package:monday_companion/core/session.dart';
import 'package:monday_companion/ui/chat_page.dart';

Map<String, dynamic> _registry() => {
      'selected': 'anthropic/claude-test',
      'previous': 'auto',
      'effective': 'qwen3:4b',
      'effective_id': 'qwen3:4b',
      'internet': 'offline',
      'models': [
        {
          'id': 'anthropic/claude-test',
          'provider': 'anthropic',
          'provider_label': 'Anthropic',
          'name': 'Claude Test',
          'where': 'cloud',
          'available': false,
          'detail': 'offline now',
          'selected': true,
        },
        {
          'id': 'qwen3:4b',
          'provider': 'ollama',
          'provider_label': 'Ollama',
          'name': 'qwen3:4b',
          'where': 'local',
          'available': true,
          'for_chat': true,
          'detail': 'runs on this PC',
          'selected': false,
        },
      ],
    };

void main() {
  test(
      'Core registry distinguishes the selected cloud model from its live offline fallback',
      () {
    final registry = ModelRegistry.fromJson(_registry());
    expect(registry.selected, 'anthropic/claude-test');
    expect(registry.internet, 'offline');
    expect(registry.effectiveId, 'qwen3:4b');
    expect(registry.models.first.available, isFalse);
    expect(registry.models.last.available, isTrue);
  });

  test(
      'a live model-change event updates the selected option without losing the effective fallback',
      () {
    final session = Session()
      ..modelRegistry = ModelRegistry.fromJson(_registry());
    session.apply(const RemoteEvent(
      type: 'MODEL_CHANGED',
      ts: 1,
      data: {'chat_model': 'qwen3:4b'},
    ));
    expect(session.modelRegistry!.selected, 'qwen3:4b');
    expect(session.modelRegistry!.effectiveId, 'qwen3:4b');
    expect(
        session.modelRegistry!.models
            .where((model) => model.selected)
            .map((model) => model.id),
        ['qwen3:4b']);
  });

  testWidgets(
      'chat shows Core\'s offline fallback and opens its dynamic model list',
      (tester) async {
    final session = Session()
      ..state = Connection.connected
      ..hello = Hello.fromJson({
        'pc': {'name': 'Monday PC'},
        'capabilities': {'control': true}
      })
      ..modelRegistry = ModelRegistry.fromJson(_registry());
    addTearDown(session.dispose);
    await tester.pumpWidget(ChangeNotifierProvider.value(
      value: session,
      child: const MaterialApp(home: Scaffold(body: ChatPage())),
    ));
    expect(find.text('Using qwen3:4b as fallback · offline'), findsOneWidget);
    await tester.tap(find.byTooltip('Choose chat model'));
    await tester.pumpAndSettle();
    expect(find.text('Chat model'), findsOneWidget);
    expect(find.text('Claude Test'), findsWidgets);
    expect(find.text('qwen3:4b'), findsWidgets);
    expect(find.textContaining('Offline · 2 options from Monday Core'),
        findsOneWidget);
  });
}
