package ai.monday.monday_companion

import android.app.Activity
import android.content.Intent
import android.os.Bundle

// Where another app's shared text and the icon's shortcuts come in (2026-12-02; Coucou 0.9.1, MIT: ShareActivity.kt). It shows nothing: it
// brings Monday's one window to the front with what came and is gone. MainActivity can't take them itself: in the sharing app's task (or
// cleared by the launcher) it would be a second Flutter engine with a second live connection. Nothing here answers, starts or sends.
class OpenActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        try {
            val open = packageManager.getLaunchIntentForPackage(packageName)!!.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            // (its length only, for the message's limit; MainActivity cleans it, whoever sent it)
            if (intent.action == Intent.ACTION_SEND) open.putExtra(MainActivity.TEXT, intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.take(LOOKED_AT)?.toString())
            else open.putExtra(MainActivity.PAGE, intent.getStringExtra("page"))
            startActivity(open)
        } catch (e: Exception) {
            // (extras that can't be read: any app may start this one)
        }
        finish()
    }
}

const val LOOKED_AT = 100_000
private const val KEPT = 20_000
// what shows nothing but a model reads (tag characters), or turns the line (overrides and marks); the two joiners belong to Indian scripts and emoji
private val UNSEEN = Regex("(?![\\u200C\\u200D])\\p{Cf}")

/** Shared text as typed text: line breaks one way, no control, direction-override or invisible characters, at most 20,000 characters. */
fun clean(raw: String): String = raw.take(LOOKED_AT).replace("\r\n", "\n").replace('\r', '\n').replace(UNSEEN, "")
    .filterNot { it.isISOControl() && it != '\n' && it != '\t' }
    .trim().take(KEPT)
