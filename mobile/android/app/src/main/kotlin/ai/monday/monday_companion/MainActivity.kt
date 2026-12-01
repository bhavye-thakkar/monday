package ai.monday.monday_companion

import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File

// Downloads from the PC (2026-11-30, the owner: "if we want we can download it too from our phone"): a file kept in Downloads/Monday,
// opened in the app that reads it, and the phone app's new version handed to Android's installer (lib/core/device.dart asks these).
class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        dropUpdateCopy()
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "monday/files").setMethodCallHandler { call, result ->
            try {
                when (call.method) {
                    "cacheDir" -> result.success(cacheDir.absolutePath)
                    "save" -> result.success(save(call.argument<String>("path")!!, call.argument<String>("name")!!,
                        call.argument<String>("mime") ?: "application/octet-stream"))
                    "open" -> {
                        open(Uri.parse(call.argument<String>("uri")!!), call.argument<String>("mime") ?: "*/*")
                        result.success(null)
                    }
                    "mayInstall" -> result.success(mayInstall())
                    "install" -> result.success(install(call.argument<String>("path")!!))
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
    }
}
