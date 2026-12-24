package ai.monday.monday_companion

import android.Manifest
import android.app.KeyguardManager
import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.provider.Settings
import android.speech.tts.TextToSpeech
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

// Downloads from the PC (2026-11-30, the owner: "if we want we can download it too from our phone"): a file kept in Downloads/Monday,
// opened in the app that reads it, and the phone app's new version handed to Android's installer (lib/core/device.dart asks these). Since
// 2026-12-02 also: what OpenActivity brought, a reply's text to Android's share sheet, and the phone's screen lock before an Allow.
class MainActivity : FlutterActivity() {
    private var channel: MethodChannel? = null
    private var opened: Map<String, String?>? = null // what came with the intent, until the app asks for it, 2 minutes at most
    private var openedAt = 0L
    private var owner: MethodChannel.Result? = null // the app waits for the screen lock

    override fun onCreate(savedInstanceState: Bundle?) {
        if (savedInstanceState == null) note(intent)
        super.onCreate(savedInstanceState)
        // Android 13+ asks before an app may notify (Notes.kt); 12 and older allow it
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf("android.permission.POST_NOTIFICATIONS"), NOTIFY)
        }
    }

    override fun onDestroy() {
        tts?.shutdown()
        recorder.cancel()
        super.onDestroy()
    }

    // The PC's pairing picture and talking (2026-12-23, docs/adr/0058): each asks for its permission at the first press, and answers once
    private val recorder by lazy { Recorder(this) }
    private var scan: MethodChannel.Result? = null
    private var asked: Pair<String, (Boolean) -> Unit>? = null // the permission Android asks for now, and what waits for it
    private fun allowed(permission: String, then: (Boolean) -> Unit) {
        if (checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED) return then(true)
        if (asked != null) return then(false)
        asked = permission to then
        requestPermissions(arrayOf(permission), ASKED)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != ASKED) return
        val (permission, then) = asked ?: return
        asked = null
        then(checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED)
    }

    private fun scan(result: MethodChannel.Result) {
        if (scan != null) return result.success(mapOf("why" to "cancelled"))
        scan = result
        allowed(Manifest.permission.CAMERA) { yes ->
            if (yes) startActivityForResult(Intent(this, ScanActivity::class.java), SCAN) else scanned(mapOf("why" to "denied"))
        }
    }

    private fun scanned(got: Map<String, String?>) {
        scan?.success(got)
        scan = null
    }

    private fun recordStart(result: MethodChannel.Result) = allowed(Manifest.permission.RECORD_AUDIO) { yes ->
        try {
            if (yes) recorder.start()
            result.success(if (yes) "recording" else "denied")
        } catch (e: Exception) {
            result.error("record", e.message, null)
        }
    }

    // Read aloud (2026-12-18): Android's own voice, made on the first use and kept while the app is open
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private fun speak(text: String) {
        val t = tts
        if (t != null && ttsReady) {
            t.speak(text, TextToSpeech.QUEUE_FLUSH, null, "monday-read")
            return
        }
        tts = TextToSpeech(this) { status ->
            ttsReady = status == TextToSpeech.SUCCESS
            if (ttsReady) tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "monday-read")
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        note(intent)
        channel?.invokeMethod("opened", null)
    }

    /** Shared text or a shortcut's page, kept once and taken off the intent; opened again from Recents is no new share. Any app may start
     *  this activity: the text is cleaned here, and a page is one of three. */
    private fun note(intent: Intent) {
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        try {
            val text = intent.getStringExtra(TEXT)?.let(::clean)?.ifEmpty { null }
            val page = intent.getStringExtra(PAGE)?.takeIf { it in PAGES }
            intent.removeExtra(TEXT)
            intent.removeExtra(PAGE)
            if (text == null && page == null) return
            opened = mapOf("text" to text, "page" to page)
            openedAt = SystemClock.elapsedRealtime()
        } catch (e: Exception) {
            // (extras that can't be read: nothing came)
        }
    }

    private fun takeOpened(): Map<String, String?>? {
        val got = opened.takeIf { SystemClock.elapsedRealtime() - openedAt < 120_000 }
        opened = null
        return got
    }

    private fun share(text: String) {
        try {
            startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), null))
        } catch (e: ActivityNotFoundException) {
            throw IllegalStateException("No app on this phone takes text.")
        }
    }

    /** The phone's own lock screen: "yes" (opened), "no", "none" (no lock set) or "busy" (already asking). No permission and no package:
     *  the older of Android's two ways, which still works and offers the fingerprint where one is set. */
    private fun confirmOwner(title: String?, detail: String?, result: MethodChannel.Result) {
        if (owner != null) return result.success("busy")
        val guard = getSystemService(KEYGUARD_SERVICE) as KeyguardManager
        @Suppress("DEPRECATION")
        val ask = if (guard.isDeviceSecure) guard.createConfirmDeviceCredentialIntent(title, detail) else null
        if (ask == null) return result.success("none")
        startActivityForResult(ask, OWNER)
        owner = result
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == SCAN) return scanned(mapOf("text" to data?.getStringExtra(ScanActivity.TEXT), "why" to (data?.getStringExtra(ScanActivity.WHY) ?: "cancelled")))
        if (requestCode != OWNER) return
        owner?.success(if (resultCode == RESULT_OK) "yes" else "no")
        owner = null
    }

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        dropUpdateCopy()
        val ch = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "monday/files")
        channel = ch
        ch.setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "cacheDir" -> result.success(cacheDir.absolutePath)
                    "save" -> result.success(save(call.argument<String>("path")!!, call.argument<String>("name")!!,
                        call.argument<String>("mime") ?: "application/octet-stream"))
                    "open" -> {
                        open(Uri.parse(call.argument<String>("uri")!!), call.argument<String>("mime") ?: "*/*")
                        result.success(null)
                    }
                    "openLink" -> {
                        openLink(Uri.parse(call.argument<String>("url")!!))
                        result.success(null)
                    }
                    "mayInstall" -> result.success(mayInstall())
                    "install" -> result.success(install(call.argument<String>("path")!!))
                    "takeOpened" -> result.success(takeOpened())
                    "share" -> {
                        share(call.argument<String>("text")!!)
                        result.success(null)
                    }
                    "speak" -> {
                        speak(call.argument<String>("text")!!)
                        result.success(null)
                    }
                    "speaking" -> result.success(tts?.isSpeaking == true)
                    "hush" -> {
                        tts?.stop()
                        result.success(null)
                    }
                    "notice" -> {
                        notice(this, call.argument<String>("key")!!, call.argument<String>("title")!!, call.argument<String>("text") ?: "",
                            call.argument<String>("page") ?: "chat")
                        result.success(null)
                    }
                    "checks" -> {
                        checks(this, call.argument<Boolean>("on") == true)
                        result.success(null)
                    }
                    "confirmOwner" -> confirmOwner(call.argument<String>("title"), call.argument<String>("detail"), result)
                    "scan" -> scan(result)
                    "recordStart" -> recordStart(result)
                    "recordLevel" -> result.success(recorder.level())
                    "recordStop" -> result.success(recorder.stop())
                    "recordCancel" -> {
                        recorder.cancel()
                        result.success(null)
                    }
                    else -> result.notImplemented()
                }
            } catch (e: Exception) {
                result.error("files", e.message ?: e.toString(), null)
            }
        }
    }

    /** The file at `path` into Downloads/Monday (MediaStore on Android 10+, this app's own Downloads before), the temporary copy gone. */
    private fun save(path: String, name: String, mime: String): String {
        val src = File(path)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, name)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Monday")
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IllegalStateException("Android made no place for it in Downloads")
            (contentResolver.openOutputStream(uri) ?: throw IllegalStateException("Android didn't open Downloads for writing")).use { out ->
                src.inputStream().use { it.copyTo(out) }
            }
            values.clear()
            values.put(MediaStore.Downloads.IS_PENDING, 0)
            contentResolver.update(uri, values, null, null)
            src.delete()
            return uri.toString()
        }
        val dir = File(getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "Monday").apply { mkdirs() }
        val dst = File(dir, name)
        src.copyTo(dst, overwrite = true)
        src.delete()
        return Uri.fromFile(dst).toString()
    }

    private fun open(uri: Uri, mime: String) {
        startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** A web page only: an address in a reply never starts another app's screen (intent:, file:, tel:). */
    private fun openLink(uri: Uri) {
        require(uri.scheme == "https" || uri.scheme == "http") { "Only web pages open" }
        startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** May this app hand Android's installer a new version? When not yet, Android's page for that leave opens (the owner allows it there)
     *  and the answer is false: asked BEFORE the download, which otherwise came twice (the emulator run, 2026-11-30: 2 x 17 MB). */
    private fun mayInstall(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) throw IllegalStateException("Updating from the PC needs Android 10 or newer")
        if (packageManager.canRequestPackageInstalls()) return true
        startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName"))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return false
    }

    /** The new app from the PC to Android's installer, which asks the owner; "asked" when Android first wants their leave to install. The
     *  installer reads it from Downloads/Monday, so that copy is noted and removed when the app next starts (dropUpdateCopy). */
    private fun install(path: String): String {
        if (!mayInstall()) return "asked"
        val uri = save(path, File(path).name, "application/vnd.android.package-archive")
        getSharedPreferences(FILES_PREFS, MODE_PRIVATE).edit().putString(UPDATE_COPY, uri).apply()
        open(Uri.parse(uri), "application/vnd.android.package-archive")
        return "installing"
    }

    /** The last update's 17 MB APK in Downloads/Monday, gone once the app starts again: installed or given up by then (Android's installer
     *  copies it before it asks). Only the copy an update made, never a file the owner downloaded (the emulator run, 2026-11-30). */
    private fun dropUpdateCopy() {
        val prefs = getSharedPreferences(FILES_PREFS, MODE_PRIVATE)
        val uri = prefs.getString(UPDATE_COPY, null) ?: return
        try {
            contentResolver.delete(Uri.parse(uri), null, null)
        } catch (e: Exception) {
            // (already gone, or moved by the owner: nothing to remove)
        }
        prefs.edit().remove(UPDATE_COPY).apply()
    }

    companion object {
        private const val FILES_PREFS = "monday_files"
        private const val UPDATE_COPY = "update_apk"
        private const val OWNER = 7013
        private const val NOTIFY = 7014
        private const val ASKED = 7015
        private const val SCAN = 7016
        private val PAGES = setOf("chat", "screen", "tasks")
        const val TEXT = "monday.text"
        const val PAGE = "monday.page"
    }
}
