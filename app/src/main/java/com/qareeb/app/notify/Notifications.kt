package com.qareeb.app.notify

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ContentResolver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.net.Uri
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.qareeb.app.MainActivity
import com.qareeb.app.R

/** Message and call notifications. */
object Notifications {
    // Versioned, because a channel's sound is fixed when it is created: an install that already
    // has the old channel would keep the phone's default tone for ever otherwise.
    private const val CHANNEL_MESSAGES = "qareeb_messages_v2"
    private const val CHANNEL_CALLS = "qareeb_calls_v2"
    private const val CHANNEL_BACKGROUND = "qareeb_background_v1"

    fun ensureChannels(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        val messages = NotificationChannel(
            CHANNEL_MESSAGES,
            context.getString(R.string.channel_messages),
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = context.getString(R.string.channel_messages_desc)
            // The app's own tone, not whatever the phone happens to use for everything else.
            setSound(
                soundUri(context, R.raw.qareeb_message),
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_NOTIFICATION_COMMUNICATION_INSTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
            )
            enableVibration(true)
        }
        val calls = NotificationChannel(
            CHANNEL_CALLS,
            context.getString(R.string.channel_calls),
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = context.getString(R.string.channel_calls_desc)
            // Silent on purpose: the ring is played by Ringer, which loops the app's own tone for
            // as long as the call is waiting. A channel sound plays once and then stops.
            setSound(null, null)
            enableVibration(false)
            setShowBadge(false)
        }
        // The one Android requires for a foreground service: as quiet as the system allows.
        val background = NotificationChannel(
            CHANNEL_BACKGROUND,
            context.getString(R.string.channel_background),
            NotificationManager.IMPORTANCE_MIN
        ).apply {
            description = context.getString(R.string.channel_background_desc)
            setSound(null, null)
            enableVibration(false)
            setShowBadge(false)
        }
        manager.createNotificationChannels(listOf(messages, calls, background))
    }

    /** A file inside the app, as something the notification system can play. */
    private fun soundUri(context: Context, resId: Int): Uri = Uri.Builder()
        .scheme(ContentResolver.SCHEME_ANDROID_RESOURCE)
        .authority(context.packageName)
        .appendPath(resId.toString())
        .build()

    fun message(
        context: Context,
        peerId: String,
        name: String,
        text: String,
        enabled: Boolean = true,
        sound: Boolean = true,
        vibrate: Boolean = true
    ) {
        if (!enabled) return
        val builder = NotificationCompat.Builder(context, CHANNEL_MESSAGES)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(name)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .setContentIntent(openApp(context, peerId.hashCode()))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
        if (!sound) builder.setSilent(true)
        if (!vibrate) builder.setVibrate(longArrayOf(0L))
        post(context, peerId.hashCode(), builder.build())
    }

    fun incomingCall(
        context: Context,
        peerId: String,
        name: String,
        enabled: Boolean = true,
        sound: Boolean = true,
        vibrate: Boolean = true,
        video: Boolean = false
    ) {
        if (!enabled) return
        val builder = NotificationCompat.Builder(context, CHANNEL_CALLS)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(
                context.getString(
                    if (video) R.string.call_video_incoming_title else R.string.call_incoming_title
                )
            )
            .setContentText(name)
            .setAutoCancel(true)
            .setOngoing(true)
            .setContentIntent(openApp(context, peerId.hashCode() + 1))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
        if (!sound) builder.setSilent(true)
        if (!vibrate) builder.setVibrate(longArrayOf(0L))
        post(context, peerId.hashCode() + 1, builder.build())
    }

    /** The quiet line that keeps the app alive in the background. */
    fun background(context: Context): Notification =
        NotificationCompat.Builder(context, CHANNEL_BACKGROUND)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.background_title))
            .setContentText(context.getString(R.string.background_text))
            .setOngoing(true)
            .setShowWhen(false)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setContentIntent(openApp(context, 99))
            .build()

    /** The call that rang for thirty seconds and was never answered. */
    fun missedCall(context: Context, peerId: String, name: String) {
        val builder = NotificationCompat.Builder(context, CHANNEL_CALLS)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.call_missed))
            .setContentText(name)
            .setAutoCancel(true)
            .setContentIntent(openApp(context, peerId.hashCode() + 2))
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
        post(context, peerId.hashCode() + 2, builder.build())
    }

    fun cancel(context: Context, id: Int) {
        try {
            NotificationManagerCompat.from(context).cancel(id)
        } catch (e: Exception) {
            // Nothing to cancel.
        }
    }

    private fun post(context: Context, id: Int, notification: Notification) {
        val manager = NotificationManagerCompat.from(context)
        if (!manager.areNotificationsEnabled()) return
        try {
            manager.notify(id, notification)
        } catch (e: SecurityException) {
            // The user has not granted the notification permission.
        }
    }

    private fun openApp(context: Context, requestCode: Int): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        return PendingIntent.getActivity(
            context,
            requestCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }
}
