# Monday companion

The phone app of Monday (`E:\monday\app`, docs/adr/0009, 0023, 0031): a client of the PC's own Core, never an assistant of its own.
It pairs once with a code shown in Monday's window (Settings → Phone), keeps a revocable device credential in the phone's secure
storage, and shows the PC's conversation, prompts, tasks, agents, approvals and MCP servers as the PC reports them. Since 2026-11-04 it
shows the PC's screen live (the bar's screen button; a small window over the pages while a task runs: touch and hold to move it, tap to
open the page, Stop Monday from the picture) and follows the PC to a new address without a sweep. Across networks it goes through the
PC's ngrok address (typed once in Settings → Across networks, or heard from the PC on its Wi-Fi), with less of the screen to save data.

- `lib/core/`: `credentials.dart` (what the phone keeps), `api.dart` (the pinned-HTTPS client of `core/remote.py`), `session.dart`
  (the connection state machine, the event stream), `models.dart`, `mjpeg.dart` (the screen's frames).
- `lib/ui/`: `pair_screen.dart`, `shell.dart`, `chat_page.dart`, `prompts_page.dart`, `tasks_page.dart`, `agents_page.dart`,
  `approvals.dart`, `mcp_page.dart`, `settings_page.dart`, `screen_page.dart`, `task_card.dart`; `lib/theme.dart` (the window's tokens).
- `test/`: `flutter test` (connection words, Markdown, the live session, MCP shapes, the screen's frames, the addresses' order).

Build (this PC: `E:\flutter`; Gradle needs IPv4 and its home on E:):

    set JAVA_TOOL_OPTIONS=-Djava.net.preferIPv4Stack=true
    set GRADLE_USER_HOME=E:\gradle-home
    E:\flutter\bin\flutter build apk --release --split-per-abi --target-platform android-arm64 --build-name=0.2.1 --build-number=2003

The APK lands in `build/app/outputs/flutter-apk/app-arm64-v8a-release.apk`; `adb install -r` puts it on a phone attached with adb.
