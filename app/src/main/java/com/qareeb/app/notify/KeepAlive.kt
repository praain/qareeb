package com.qareeb.app.notify

import android.app.Notification
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import androidx.core.content.ContextCompat
import com.qareeb.app.R

/**
 * Keeps the app's link to the paired device alive while the app is in the background.
 *
 * Android stops a backgrounded app after a while: the process is killed, the open connection goes
 * with it, and a message or a call arrives to nothing. A foreground service is the only honest way
 * to stay alive here, and the price of it is the quiet notification Android requires. So the
 * notification exists, it says what it is for, and it is as quiet as the system allows: minimum
 * importance, no sound, no vibration, no badge, no timestamp.
 *
 * Nothing here holds a wake lock or wakes the phone: the connection is a plain socket that the
 * system delivers to, so the battery cost is the socket, not a timer.
 */
class KeepAlive : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        Notifications.ensureChannels(this)
        startForeground(ID, Notifications.background(this))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    companion object {
        private const val ID = 7

        /** Starts the service, or does nothing if it is already running. */
        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(
                    context,
                    Intent(context, KeepAlive::class.java)
                )
            } catch (e: Exception) {
                // A phone that refuses the service still works while the app is open.
            }
        }

        fun stop(context: Context) {
            try {
                context.stopService(Intent(context, KeepAlive::class.java))
            } catch (e: Exception) {
                // Already gone.
            }
        }
    }
}
