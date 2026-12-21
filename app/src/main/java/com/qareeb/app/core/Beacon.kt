package com.qareeb.app.core

import android.content.Context

/**
 * What this phone says about itself, in one place.
 *
 * The same three facts travel in the handshake and in the discovery beacon. They are built here so
 * the two can never drift apart: a device that describes itself one way when it connects and
 * another way when it is only being seen is worse than one that says nothing.
 */
object Identity {
    /** This build is a phone. The desktop announces itself as a desktop. */
    const val TYPE = "phone"

    /** What this build can do, so the other side can decide instead of guessing. */
    val CAPABILITIES = listOf("files", "resume", "trust", "listing", "pull", "calls", "video")

    /** The installed version, read from the package itself so it cannot drift from the build. */
    fun appLabel(context: Context): String = runCatching {
        val name = context.packageManager.getPackageInfo(context.packageName, 0).versionName
        "qareeb $name"
    }.getOrDefault("qareeb")
}

/**
 * The beacon's counter.
 *
 * A beacon is a broadcast that may be lost; nothing in a single datagram says whether it is the
 * one that went missing. A number that rises by one per beacon turns that into arithmetic: the
 * other side knows how many should have arrived between two it saw, so loss becomes a measurement
 * instead of an estimate from elapsed time.
 *
 * It starts at 1 and never repeats. A phone that restarts starts again from 1, and the other side
 * is expected to notice the number went backwards and begin a new window rather than report a loss
 * that never happened.
 */
class BeaconSequence(private var value: Long = 0L) {
    fun next(): Long {
        value += 1
        return value
    }
}

/** The payload of one discovery beacon, kept free of Android so it can be tested. */
object Beacon {
    fun payload(
        seq: Long,
        id: String,
        name: String,
        port: Int,
        app: String,
        type: String = Identity.TYPE,
        caps: List<String> = Identity.CAPABILITIES
    ): Map<String, Any?> = linkedMapOf(
        "id" to id,
        "name" to name,
        "port" to port,
        "seq" to seq,
        "app" to app,
        "type" to type,
        "caps" to caps
    )
}
