package com.qareeb.app.core

/**
 * The m-line kinds of an SDP, in order, as a comma list: "audio", "audio,video", or "none".
 *
 * Kept on its own, away from the WebRTC engine, because it is the one part of negotiation that
 * can be checked without a phone: an answer can only carry what the offer asked for, so reading
 * the offer's kinds is how the app knows whether a call can carry video at all.
 */
fun mLineKinds(sdp: String): String {
    val kinds = sdp.lineSequence()
        .filter { it.startsWith("m=") }
        .map { it.removePrefix("m=").substringBefore(' ') }
        .toList()
    return if (kinds.isEmpty()) "none" else kinds.joinToString(",")
}
