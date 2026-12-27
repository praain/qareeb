package com.qareeb.app.core

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.util.Log

/** Where a call's sound comes out. */
enum class CallAudioRoute { Earpiece, Speaker }

/**
 * A voice call belongs at the ear and a video call on the speaker: the phone is held differently,
 * and a video call is usually watched from a distance. This is the only decision in the routing,
 * kept pure so it can be checked without a phone.
 */
fun defaultRouteFor(video: Boolean): CallAudioRoute =
    if (video) CallAudioRoute.Speaker else CallAudioRoute.Earpiece

/** The speaker button: one press swaps the two, and another puts it back. */
fun toggledRoute(route: CallAudioRoute): CallAudioRoute =
    if (route == CallAudioRoute.Speaker) CallAudioRoute.Earpiece else CallAudioRoute.Speaker

/**
 * Applies the route to the phone's audio manager, and puts the phone back the way it was when the
 * call ends, so the next call does not inherit a speaker that was left on.
 */
class AudioRouter(context: Context) {

    private val manager: AudioManager? = try {
        context.applicationContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
    } catch (e: Exception) {
        null
    }

    fun apply(route: CallAudioRoute) {
        val audio = manager ?: run {
            CallLog.add("audio: no AudioManager on this phone")
            return
        }
        try {
            // A call takes the sound away from whatever was playing, and asks the system to treat
            // this as a conversation: without the focus some phones keep the call silent.
            if (focus == null) {
                val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build()
                    )
                    .setWillPauseWhenDucked(false)
                    .build()
                focus = request
                val granted = audio.requestAudioFocus(request)
                CallLog.add("audio focus: $granted")
            }
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val wanted = if (route == CallAudioRoute.Speaker) {
                    AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
                } else {
                    AudioDeviceInfo.TYPE_BUILTIN_EARPIECE
                }
                val device = audio.availableCommunicationDevices.firstOrNull { it.type == wanted }
                val switched = device != null && audio.setCommunicationDevice(device)
                CallLog.add("audio route " + route + ", device switched=" + switched + ", mode=" + audio.mode)
            } else {
                @Suppress("DEPRECATION")
                audio.isSpeakerphoneOn = route == CallAudioRoute.Speaker
                @Suppress("DEPRECATION")
                CallLog.add("audio route " + route + ", speakerphone=" + audio.isSpeakerphoneOn + ", mode=" + audio.mode)
            }
        } catch (e: Exception) {
            Log.w(TAG, "could not route the call audio", e)
            CallLog.add("audio route failed: " + e.javaClass.simpleName + ": " + e.message)
        }
    }

    /** Back to normal output, with the speaker off. */
    fun restore() {
        val audio = manager ?: return
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                audio.clearCommunicationDevice()
            } else {
                @Suppress("DEPRECATION")
                audio.isSpeakerphoneOn = false
            }
            audio.mode = AudioManager.MODE_NORMAL
            focus?.let { audio.abandonAudioFocusRequest(it) }
            focus = null
        } catch (e: Exception) {
            Log.w(TAG, "could not restore the audio route", e)
        }
    }

    private var focus: AudioFocusRequest? = null

    private companion object {
        const val TAG = "AudioRouter"
    }
}
