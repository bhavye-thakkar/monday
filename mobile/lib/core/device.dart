// The phone's own side of downloads (2026-11-30, the owner: "if we want we can download it too from our phone"): a file from the PC kept
// in Downloads/Monday, opened in the app that reads it, and the phone app's new version handed to Android's installer (the owner confirms
// it there). android/app/src/main/kotlin/.../MainActivity.kt answers these on the channel 'monday/files'.
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Words another app shared to Monday, on their way to Chat's box (2026-12-02): only ever typed text there, never sent by itself.
final sharedDraft = ValueNotifier<String?>(null);

const kShareMost = 100000; // characters handed to Android's share sheet (its message has a limit)

class Device {
  static const _ch = MethodChannel('monday/files');
  static bool get android => defaultTargetPlatform == TargetPlatform.android;

  /// What another app or an icon's shortcut opened Monday with, once: shared text, or one of the pages 'chat', 'screen', 'tasks'.
  static Future<({String? text, String? page})> takeOpened() async {
    try {
      final m = await _ch.invokeMapMethod<String, dynamic>('takeOpened');
      return (text: m?['text'] as String?, page: m?['page'] as String?);
    } catch (_) {
      return (text: null, page: null); // (no Android under it)
    }
  }

  /// [ask] runs when Monday, already open, is opened that way again.
  static void onOpened(VoidCallback? ask) => _ch.setMethodCallHandler(ask == null
      ? null
      : (call) async {
          if (call.method == 'opened') ask();
        });

  /// A reply's text to another app, through Android's own sheet -> what to say, if anything.
  /// Read aloud on this phone, in Android's own voice (2026-12-18): null when it spoke, else why not. Asked again for what it is reading, it stops.
  static String? _reading;
  static Future<String?> speak(String text) async {
    try {
      if (_reading == text && await _ch.invokeMethod('speaking') == true) {
        await _ch.invokeMethod('hush');
        return null;
      }
      _reading = text;
      await _ch.invokeMethod('speak', {'text': text.length > 3900 ? text.substring(0, 3900) : text});
      return null;
    } on PlatformException catch (e) {
      return e.message ?? 'This phone has no voice to read it.';
    } on MissingPluginException {
      return 'This phone has no voice to read it.';
    }
  }

  /// A web page in the phone's own browser. (Every phone has one; without it a tap does nothing.)
  static Future<void> openLink(String url) async {
    try {
      await _ch.invokeMethod('openLink', {'url': url});
    } catch (_) {}
  }

  static Future<String?> share(String text) async {
    final cut = text.length > kShareMost;
    try {
      await _ch.invokeMethod('share', {'text': cut ? '${text.substring(0, kShareMost)}…' : text});
      return cut ? 'Only the first $kShareMost characters are shared.' : null;
    } catch (e) {
      return e is PlatformException && e.message != null ? e.message : 'This phone could not share it.';
    }
  }

  /// One of Monday's notices (the PC's core/notices.py) as a notification; tapped, it opens `page`. Never fails the caller.
  static Future<void> notice(String key, String title, String text, {String page = 'chat'}) async {
    try {
      await _ch.invokeMethod('notice', {'key': key, 'title': title, 'text': text, 'page': page});
    } catch (_) {}
  }

  /// Android's own check for notices while the app is closed (Notes.kt Check), on for a paired phone. Nothing stays in the shade for it.
  static Future<void> checks(bool on) async {
    try {
      await _ch.invokeMethod('checks', {'on': on});
    } catch (_) {}
  }

  /// This check is over: Android may stop the app again.
  static Future<void> checked() => _ch.invokeMethod('checked');

  /// The phone's own screen lock, asked for now -> yes | no | none (it has no lock) | busy. Whatever goes wrong is a no.
  static Future<String> confirmOwner(String title, String detail) async {
    try {
      return await _ch.invokeMethod<String>('confirmOwner', {'title': title, 'detail': detail}) ?? 'no';
    } catch (_) {
      return 'no';
    }
  }

  // The camera for the PC's pairing picture and the microphone for talking (2026-12-23, docs/adr/0058; ScanActivity.kt, Recorder.kt)
  /// A QR code's text, or why there is none: cancelled | denied | failed | none (this phone can't).
  static Future<({String? text, String why})> scan() async {
    try {
      final m = await _ch.invokeMapMethod<String, dynamic>('scan');
      return (text: m?['text'] as String?, why: m?['why'] as String? ?? 'failed');
    } on MissingPluginException {
      return (text: null, why: 'none');
    } catch (_) {
      return (text: null, why: 'failed');
    }
  }

  /// The microphone on, into the app's own cache file -> recording | denied | none, or Android's words for why not.
  static Future<String> recordStart() async {
    try {
      return await _ch.invokeMethod<String>('recordStart') ?? 'none';
    } on MissingPluginException {
      return 'none';
    } on PlatformException catch (e) {
      return e.message ?? 'The microphone didn\'t start.';
    }
  }

  /// How loud it is now, 0..32767.
  static Future<int> recordLevel() async => await _ch.invokeMethod<int>('recordLevel') ?? 0;

  /// The recording's file, or null: nothing was recorded.
  static Future<String?> recordStop() => _ch.invokeMethod<String>('recordStop');
  static Future<void> recordCancel() async {
    try {
      await _ch.invokeMethod('recordCancel');
    } catch (_) {}
  }

  /// The app's own cache folder: where a download lands before it is kept.
  static Future<String> cacheDir() async => (await _ch.invokeMethod<String>('cacheDir'))!;

  /// The file at `path` kept in the phone's Downloads/Monday as `name` (the temporary copy removed) -> where it is now (a content URI).
  static Future<String> save(String path, String name, String mime) async =>
      (await _ch.invokeMethod<String>('save', {'path': path, 'name': name, 'mime': mime}))!;

  /// A kept file opened in the app the phone reads it with.
  static Future<void> open(String uri, String mime) => _ch.invokeMethod('open', {'uri': uri, 'mime': mime});

  /// May this app hand Android's installer a new version? false: Android's page for that leave is open now (the owner allows it there,
  /// then taps Update again). Asked before the 17 MB download, not after it (the emulator run, 2026-11-30, downloaded it twice).
  static Future<bool> mayInstall() async => (await _ch.invokeMethod<bool>('mayInstall')) ?? false;

  /// The downloaded APK to Android's installer -> "installing" (Android asks the owner there), or "asked" (Android first wants the owner's
  /// leave for Monday to install apps: its settings page is open; Update again after).
  static Future<String> install(String path) async => (await _ch.invokeMethod<String>('install', {'path': path}))!;
}

/// What kind of file a name is, for Android to choose the app that opens it.
String mimeOf(String name) {
  final ext = name.contains('.') ? name.split('.').last.toLowerCase() : '';
  return const {
        'pdf': 'application/pdf', 'txt': 'text/plain', 'md': 'text/markdown', 'csv': 'text/csv', 'json': 'application/json',
        'html': 'text/html', 'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp',
        'mp4': 'video/mp4', 'mkv': 'video/x-matroska', 'mov': 'video/quicktime', 'mp3': 'audio/mpeg', 'wav': 'audio/wav',
        'm4a': 'audio/mp4', 'zip': 'application/zip', 'apk': 'application/vnd.android.package-archive',
        'doc': 'application/msword', 'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'xls': 'application/vnd.ms-excel', 'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'ppt': 'application/vnd.ms-powerpoint', 'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
      }[ext] ??
      'application/octet-stream';
}
