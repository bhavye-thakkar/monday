package ai.monday.monday_companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

// A task finished on the PC -> a notification on the phone (2026-12-05, the owner: "when i finish any task then ill get the notification
// in the phone too"). The app's live stream from the PC says so (lib/core/session.dart); Keep holds the app's process while it is out of
// sight, so Android doesn't stop that stream in the pocket. No push service: the PC is the owner's, and nothing goes through Google.

private const val DONE = "tasks"
private const val KEEP = "connection"
private const val KEEP_ID = 1

private fun channels(c: Context): NotificationManager {
    val nm = c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
        nm.createNotificationChannel(NotificationChannel(DONE, "Finished tasks", NotificationManager.IMPORTANCE_HIGH))
        nm.createNotificationChannel(NotificationChannel(KEEP, "Connected to the PC", NotificationManager.IMPORTANCE_MIN))
    }
    return nm
}

@Suppress("DEPRECATION")
private fun builder(c: Context, channel: String) =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) Notification.Builder(c, channel) else Notification.Builder(c)

/** Opens Monday on its Tasks page (MainActivity takes the page as a shortcut's). */
private fun openTasks(c: Context, code: Int): PendingIntent = PendingIntent.getActivity(c, code,
    Intent(c, MainActivity::class.java).putExtra(MainActivity.PAGE, "tasks").addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

/** One notification per task: the same task finishing twice (a replay after a reconnect) replaces its own. */
fun notifyTask(c: Context, id: String, title: String, text: String) {
    val n = builder(c, DONE).setSmallIcon(R.drawable.ic_note).setContentTitle(title).setContentText(text)
        .setStyle(Notification.BigTextStyle().bigText(text)).setAutoCancel(true)
        .setContentIntent(openTasks(c, id.hashCode())).build()
    channels(c).notify(id, 0, n)
}

/** The app's process kept while it is out of sight, with one quiet line in the shade; [text] null stops it. */
fun keep(c: Context, text: String?) {
    val i = Intent(c, Keep::class.java)
    if (text == null) {
        c.stopService(i)
        return
    }
    i.putExtra("text", text)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) c.startForegroundService(i) else c.startService(i)
}

class Keep : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val n = builder(this, KEEP).setSmallIcon(R.drawable.ic_note).setContentTitle("Monday")
            .setContentText(intent?.getStringExtra("text") ?: "Connected").setOngoing(true)
            .setContentIntent(openTasks(this, 0)).build()
        channels(this)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(KEEP_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING)
        } else {
            startForeground(KEEP_ID, n)
        }
        return START_NOT_STICKY // (without the app's screen there is no stream to keep: never restarted alone)
    }

    // Swiped away from Recents: the app's engine is gone with its screen, so nothing is listening any more.
    override fun onTaskRemoved(rootIntent: Intent?) = stopSelf()
}
