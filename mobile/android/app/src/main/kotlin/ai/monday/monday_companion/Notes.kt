package ai.monday.monday_companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import io.flutter.FlutterInjector
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.embedding.engine.dart.DartExecutor
import io.flutter.plugin.common.MethodChannel

// Monday's notices on the phone (2026-12-05 a finished task's; since 2026-12-22 every one the PC tells: core/notices.py). Until 12-22 a service
// held the app open for them, and Android shows a permanent notification for such a service; the owner: "it has a permanent notification which i
// dont want". Now they come over the app's live stream while Android lets the app run, and else when Check looks, about every 15 minutes.

private const val NOTES = "tasks" // (the channel's id since 12-05: the owner's own choices for it stay)
private const val OLD_KEEP = "connection"
private const val CHECK_ID = 1

private fun channels(c: Context): NotificationManager {
    val nm = c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
        nm.createNotificationChannel(NotificationChannel(NOTES, "Monday", NotificationManager.IMPORTANCE_HIGH))
        nm.deleteNotificationChannel(OLD_KEEP)
    }
    return nm
}

@Suppress("DEPRECATION")
private fun builder(c: Context) = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(c, NOTES) else Notification.Builder(c)

/** One notification per key: told again (the stream and a check both saw it) it replaces its own, without a second ring. */
fun notice(c: Context, key: String, title: String, text: String, page: String) {
    val open = PendingIntent.getActivity(c, key.hashCode(),
        Intent(c, MainActivity::class.java).putExtra(MainActivity.PAGE, page).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    channels(c).notify(key, 0, builder(c).setSmallIcon(R.drawable.ic_note).setContentTitle(title).setContentText(text)
        .setStyle(Notification.BigTextStyle().bigText(text)).setAutoCancel(true).setOnlyAlertOnce(true).setContentIntent(open).build())
}

/** Check on (this phone is paired) or off. Android keeps it through a restart of the phone; a force-stop ends it until Monday is opened. */
fun checks(c: Context, on: Boolean) {
    channels(c)
    val js = c.getSystemService(Context.JOB_SCHEDULER_SERVICE) as JobScheduler
    if (!on) return js.cancel(CHECK_ID)
    if (js.allPendingJobs.any { it.id == CHECK_ID }) return // (scheduled again, its 15 minutes would start over at every opening)
    js.schedule(JobInfo.Builder(CHECK_ID, ComponentName(c, Check::class.java)).setPeriodic(15 * 60_000L)
        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true).build())
}

/** Android's scheduler wakes the app, without its screen, for a few seconds: lib/core/notices.dart asks the PC what's new and sends the prompts
 *  that waited for it. ponytail: 15 minutes is Android's shortest, and a phone asleep on a table waits longer; at once needs a push service. */
class Check : JobService() {
    private var engine: FlutterEngine? = null

    override fun onStartJob(job: JobParameters): Boolean {
        val loader = FlutterInjector.instance().flutterLoader()
        loader.startInitialization(applicationContext)
        loader.ensureInitializationComplete(applicationContext, null)
        val e = FlutterEngine(applicationContext)
        engine = e
        MethodChannel(e.dartExecutor.binaryMessenger, "monday/files").setMethodCallHandler { call, result ->
            when (call.method) {
                "notice" -> {
                    notice(this, call.argument<String>("key")!!, call.argument<String>("title")!!, call.argument<String>("text") ?: "",
                        call.argument<String>("page") ?: "chat")
                    result.success(null)
                }
                "checked" -> {
                    result.success(null)
                    Handler(Looper.getMainLooper()).post { // (not inside its own call)
                        end()
                        jobFinished(job, false)
                    }
                }
                else -> result.notImplemented()
            }
        }
        e.dartExecutor.executeDartEntrypoint(DartExecutor.DartEntrypoint(loader.findAppBundlePath(), "noticesMain"))
        return true
    }

    override fun onStopJob(job: JobParameters): Boolean {
        end()
        return false // (the next period looks again)
    }

    private fun end() {
        engine?.destroy()
        engine = null
    }
}
