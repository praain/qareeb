package com.qareeb.app.notify

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.util.Log
import com.qareeb.app.R
import com.qareeb.app.data.Ringtone

/**
 * The ring that plays while a call is coming in.
 *
 * A notification sound plays once, which is not a ring. This loops the app's own tone for as long
 * as the call is waiting, and stops the moment it is answered, declined or given up on. The tone is
 * a file inside the app, not the phone's default ringtone, so the call sounds the same everywhere
 * and is recognisable across a room.
 */
object Ringer {

    private const val TAG = "Ringer"
    private var player: MediaPlayer? = null
    private var vibrator: Vibrator? = null

    /** Which file a choice plays. */
    private fun soundOf(ringtone: Ringtone): Int = when (ringtone) {
        Ringtone.One -> R.raw.qareeb_ring_v5
        Ringtone.Two -> R.raw.qareeb_ring_v6
        Ringtone.Three -> R.raw.qareeb_ring_v7
    }

    /** Plays one tone once, for the settings preview. Nothing loops and nothing vibrates. */
    fun preview(context: Context, ringtone: Ringtone) {
        stop()
        try {
            player = MediaPlayer.create(context, soundOf(ringtone))?.apply {
                isLooping = false
                setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build()
                )
                setOnCompletionListener { stop() }
                start()
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not preview the ring", e)
        }
    }

    fun start(context: Context, ringtone: Ringtone = Ringtone.Three) {
        stop()
        try {
            player = MediaPlayer.create(context, soundOf(ringtone))?.apply {
                isLooping = true
                setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build()
                )
                start()
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not start the ring", e)
            player = null
        }
        try {
            val motor = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val manager = context.getSystemService(VibratorManager::class.java)
                manager?.defaultVibrator
            } else {
                @Suppress("DEPRECATION")
                context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
            }
            vibrator = motor
            // Ring, pause, ring: the same shape as the tone.
            val pattern = longArrayOf(0, 500, 400, 500, 1400)
            if (motor != null && motor.hasVibrator()) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    motor.vibrate(VibrationEffect.createWaveform(pattern, 0))
                } else {
                    @Suppress("DEPRECATION")
                    motor.vibrate(pattern, 0)
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not start the ring vibration", e)
        }
    }

    fun stop() {
        try {
            player?.stop()
        } catch (e: Exception) {
            // Already stopped.
        }
        try {
            player?.release()
        } catch (e: Exception) {
            // Already released.
        }
        player = null
        try {
            vibrator?.cancel()
        } catch (e: Exception) {
            // Nothing vibrating.
        }
        vibrator = null
    }
}
