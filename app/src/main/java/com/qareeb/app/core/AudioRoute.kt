package com.qareeb.app.core

import android.content.Context
import android.media.AudioManager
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
        val audio = manager ?: return
        try {
            // The module WebRTC uses already puts the phone in communication mode; setting it here
            // as well keeps the routing correct if that ever changes.
            audio.mode = AudioManager.MODE_IN_COMMUNICATION
            audio.isSpeakerphoneOn = route == CallAudioRoute.Speaker
        } catch (e: Exception) {
            Log.w(TAG, "could not route the call audio", e)
        }
    }

    /** Back to normal output, with the speaker off. */
    fun restore() {
        val audio = manager ?: return
        try {
            audio.isSpeakerphoneOn = false
            audio.mode = AudioManager.MODE_NORMAL
        } catch (e: Exception) {
            Log.w(TAG, "could not restore the audio route", e)
        }
    }

    private companion object {
        const val TAG = "AudioRouter"
    }
}
