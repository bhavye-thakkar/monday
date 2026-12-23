# Monday companion

The phone app of Monday (`E:\monday\app`, docs/adr/0009, 0023, 0031): a client of the PC's own Core, never an assistant of its own.
It pairs once with a code shown in Monday's window (Settings → Phone), keeps a revocable device credential in the phone's secure
storage, and shows the PC's conversation, prompts, tasks, agents, approvals and MCP servers as the PC reports them. Since 2026-12-02 its
tabs are Home (it opens there), Chat, History (Prompts before), Tasks and Settings; Agents and Services open from Home; text shared from
another app lands in Chat's box and is never sent by itself (docs/adr/0023, its last section). Since 2026-11-04 it
shows the PC's screen live (the bar's screen button; a small window over the pages while a task runs: touch and hold to move it, tap to
open the page, Stop Monday from the picture) and follows the PC to a new address without a sweep. Across networks it goes through the
PC's ngrok address (typed once in Settings → Across networks, or heard from the PC on its Wi-Fi), with less of the screen to save data.
Since 2026-11-30 (docs/adr/0048) it downloads the PC's files, read only (`files_page.dart`, kept in Downloads/Monday), and updates itself
from the PC (Settings → Files and updates: the newest APK in `E:\monday\releases\phone`, Android's installer asking the owner).

- `lib/core/`: `credentials.dart` (what the phone keeps), `api.dart` (the pinned-HTTPS client of `core/remote.py`), `session.dart`
  (the connection state machine, the event stream), `models.dart`, `mjpeg.dart` (the screen's frames), `device.dart` (what Android does for
  it: MainActivity.kt and OpenActivity.kt), `prefs.dart` (the owner's choices on this phone, kept when the PC is forgotten).
- `lib/ui/`: `pair_screen.dart`, `shell.dart`, `home_page.dart`, `new_task_sheet.dart`, `decisions_page.dart`, `chat_page.dart`,
  `quick_replies.dart`, `prompts_page.dart` (History), `search.dart`, `tasks_page.dart`, `agents_page.dart`, `approvals.dart`,
  `mcp_page.dart` (MCP servers and Services), `settings_page.dart`, `screen_page.dart`, `task_card.dart`, `pet.dart` (Monday's pal);
  `lib/theme.dart` (the tokens, dark and light).
- `test/`: `flutter test` with the files' names; the `live_*` ones need a test Core. `contrast_test.dart` reads every colour in both looks,
  `look_test.dart` a small phone with big text.
- `tool/scroll_specks.py`: grey/dead pixels while scrolling, on the phone attached with adb (lossless screenshots during a slow drag,
  each checked against the frames beside it); `--self-test` checks the checker.
- What the PC tells (`core/notices.py`: tasks, approvals, answers, fixes, the laptop online…) notifies the phone, only while Monday is out of sight: over the live
  stream while Android lets the app run, else by Android's own check about every 15 minutes (`Notes.kt` `Check`, `lib/core/notices.dart`). No permanent notification.
- Since 2026-12-23 (docs/adr/0058): the pairing code is scanned from the PC's Settings → Phone (`ScanActivity.kt`, ZXing); talking to Monday (`talk.dart`, `Recorder.kt`:
  the PC's own ear reads it); the PC's clipboard and notes (`clips_page.dart`, `notes_page.dart`), each only with the right the owner gives this phone on the PC; and
  answers for the owner's own agents (`ask_parts.dart`).
- A prompt written while the PC is away is kept on the phone and sent when it is back (up to 12 hours).

Build (this PC: `E:\flutter`; Gradle needs IPv4 and its home on E:):

    set JAVA_TOOL_OPTIONS=-Djava.net.preferIPv4Stack=true
    set GRADLE_USER_HOME=E:\gradle-home
    E:\flutter\bin\flutter build apk --release --split-per-abi --target-platform android-arm64

`flutter analyze` and Gradle's lint come first, every build. A new version is two lines, `version:` in `pubspec.yaml` and
`kAppVersion` / `kAppBuild` in `lib/core/api.dart` (what the app compares with the PC's channel); `test/version_test.dart` fails when they differ. Release builds are signed with `E:\monday\keys\phone-release.jks` (`android/app/build.gradle` reads
`phone-release.properties` beside it; never print or copy either, never make another key: Android installs an update only from the same
one); without that file, the debug key. The APK lands in `build/app/outputs/flutter-apk/app-arm64-v8a-release.apk`; `adb install -r` puts
it on a phone attached with adb. Publishing to the owner's phone is copying it into `E:\monday\releases\phone` as
`monday-companion-<version>+<build>.apk`: their word first.
