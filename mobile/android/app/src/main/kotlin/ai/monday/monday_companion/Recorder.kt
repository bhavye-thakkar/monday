package ai.monday.monday_companion

import android.content.Context
import android.media.MediaRecorder
import android.os.Build
import java.io.File

/** One sentence for Monday (2026-12-23, docs/adr/0058): AAC, one channel, 16 kHz, about 240 KB a minute, into the app's own cache. It runs
 *  only while the owner talks: no service, nothing out of sight (talk.dart ends it when the app is put away). */
class Recorder(private val context: Context) {
    private val file = File(context.cacheDir, "talk.m4a")
    private var rec: MediaRecorder? = null

    fun start() {
        cancel()
        @Suppress("DEPRECATION")
        val r = if (Build.VERSION.SDK_INT >= 31) MediaRecorder(context) else MediaRecorder()
        try {
            r.setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
            r.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            r.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            r.setAudioChannels(1)
            r.setAudioSamplingRate(16_000)
            r.setAudioEncodingBitRate(32_000)
            r.setMaxDuration(61_000) // (a backstop: talk.dart ends it at 60 s)
            r.setOutputFile(file.path)
            r.prepare()
            r.start()
        } catch (e: Exception) {
            r.release()
            throw IllegalStateException("The microphone didn't start: another app may be using it.")
        }
        rec = r
    }

    /** The loudest since the last look, 0..32767. */
    fun level(): Int = try {
        rec?.maxAmplitude ?: 0
    } catch (e: RuntimeException) {
        0
    }

    /** The recording's file, or null when nothing was recorded (stopped at once: Android says so by throwing). */
    fun stop(): String? {
        val r = rec ?: return null
        rec = null
        return try {
            r.stop()
            file.path
        } catch (e: RuntimeException) {
            file.delete()
            null
        } finally {
            r.release()
        }
    }

    fun cancel() {
        if (stop() != null) file.delete()
    }
}
