@file:Suppress("DEPRECATION")

package ai.monday.monday_companion

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.hardware.Camera
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.view.Gravity
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.TextView
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.GlobalHistogramBinarizer
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import kotlin.math.abs

/** The camera on the PC's pairing picture (2026-12-23, docs/adr/0058). Only a code of Monday's own ends it; no picture is kept or sent.
 *  ponytail: android.hardware.Camera is deprecated but on every phone since Android 6 and a tenth of camera2's code; CameraX if a phone refuses it. */
class ScanActivity : Activity(), SurfaceHolder.Callback {
    private var camera: Camera? = null
    private var reader: HandlerThread? = null
    private lateinit var view: SurfaceView
    private lateinit var words: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dp = resources.displayMetrics.density
        fun at(w: Int, h: Int, gravity: Int, edge: Int = 0) = FrameLayout.LayoutParams(w, h, gravity).apply { setMargins(edge, edge, edge, edge) }
        val wrap = FrameLayout.LayoutParams.WRAP_CONTENT
        val fill = FrameLayout.LayoutParams.MATCH_PARENT
        view = SurfaceView(this).apply { contentDescription = "The camera's picture" }
        words = TextView(this).apply {
            text = "Point at the code in Monday > Settings > Phone"
            setTextColor(Color.WHITE)
            setBackgroundColor(0xCC000000.toInt())
            textSize = 16f
            gravity = Gravity.CENTER
            val p = (16 * dp).toInt()
            setPadding(p, p, p, p)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val cancel = Button(this).apply {
            text = "Cancel"
            minHeight = (48 * dp).toInt()
            setOnClickListener { done("cancelled") }
        }
        setContentView(FrameLayout(this).apply {
            fitsSystemWindows = true
            setBackgroundColor(Color.BLACK)
            addView(view, at(fill, fill, Gravity.CENTER))
            addView(words, at(fill, wrap, Gravity.TOP))
            addView(cancel, at(wrap, wrap, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL, (24 * dp).toInt()))
        })
        view.holder.addCallback(this)
    }

    override fun surfaceCreated(holder: SurfaceHolder) {
        // (ZXing sorts with a call Android has since 7.0)
        if (Build.VERSION.SDK_INT < 24) return done("failed")
        try {
            val c = Camera.open() ?: return done("failed")
            camera = c
            val info = Camera.CameraInfo().also { Camera.getCameraInfo(0, it) }
            val p = c.parameters
            val size = p.supportedPreviewSizes.minByOrNull { abs(it.width - 1280) + abs(it.height - 720) }!!
            p.setPreviewSize(size.width, size.height)
            listOf(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE, Camera.Parameters.FOCUS_MODE_AUTO)
                .firstOrNull { it in p.supportedFocusModes }?.let { p.focusMode = it }
            c.parameters = p
            c.setDisplayOrientation(info.orientation)
            // the picture's own shape inside the screen (it stands upright: its width is the frame's height)
            val room = view.parent as View
            val k = minOf(room.width / size.height.toFloat(), room.height / size.width.toFloat())
            view.layoutParams = FrameLayout.LayoutParams((size.height * k).toInt(), (size.width * k).toInt(), Gravity.CENTER)
            c.setPreviewDisplay(holder)
            c.startPreview()
            val work = HandlerThread("scan").also { it.start() }
            reader = work
            next(c, Handler(work.looper), size.width, size.height)
        } catch (e: Exception) { // (another app has the camera, or the phone has none)
            done("failed")
        }
    }

    /** One frame read off the screen's thread, then the next. */
    private fun next(c: Camera, work: Handler, w: Int, h: Int) {
        if (camera !== c) return
        c.setOneShotPreviewCallback { data, _ ->
            work.post {
                val text = read(data, w, h)
                runOnUiThread {
                    if (camera === c) {
                        if (text != null && text.startsWith("monday://pair?")) {
                            done("found", text)
                        } else {
                            if (text != null) words.text = "That isn't Monday's pairing code."
                            next(c, work, w, h)
                        }
                    }
                }
            }
        }
    }

    /** Two ways to tell black from white, on the same frame: at an angle or in bad light one reads what the other can't. */
    private fun read(data: ByteArray, w: Int, h: Int): String? {
        val seen = PlanarYUVLuminanceSource(data, w, h, 0, 0, w, h, false)
        for (way in listOf(HybridBinarizer(seen), GlobalHistogramBinarizer(seen))) {
            try {
                return QRCodeReader().decode(BinaryBitmap(way), mapOf(DecodeHintType.TRY_HARDER to true)).text
            } catch (_: ReaderException) {
            }
        }
        return null
    }

    private fun done(why: String, text: String? = null) {
        if (isFinishing) return
        setResult(if (text != null) RESULT_OK else RESULT_CANCELED, Intent().putExtra(WHY, why).putExtra(TEXT, text))
        finish()
    }

    private fun close() {
        val c = camera ?: return
        camera = null
        c.setOneShotPreviewCallback(null)
        c.stopPreview()
        c.release()
        reader?.quit()
        reader = null
    }

    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {}

    override fun surfaceDestroyed(holder: SurfaceHolder) = close()

    override fun onPause() { // (put away: the camera is never on out of sight)
        close()
        done("cancelled")
        super.onPause()
    }

    companion object {
        const val WHY = "why"
        const val TEXT = "text"
    }
}
