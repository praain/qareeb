package com.qareeb.app.core

import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * A short plain-text trace of what the call engine did: which descriptions it built, which it
 * received, and where ICE stopped. It is written into the folder a paired device can pull, so a
 * failed call can be read from the other side instead of guessed at.
 *
 * Every call starts a fresh file, and the file never grows past [MAX_LINES].
 */
object CallLog {
    private const val MAX_LINES = 400
    private const val NAME = "qareeb-call.log"

    private val lock = Any()
    private val stamp = SimpleDateFormat("HH:mm:ss.SSS", Locale.US)

    @Volatile
    private var file: File? = null

    @Volatile
    private var lines = 0

    /** Starts a new trace for one call, in [dir]. Safe to call when a call is already running. */
    fun start(dir: File, first: String) {
        synchronized(lock) {
            val target = File(dir, NAME)
            file = target
            lines = 0
            runCatching {
                dir.mkdirs()
                target.writeText("")
            }
            add(first)
        }
    }

    /** Adds one line. Never throws: a trace that fails must not break a call. */
    fun add(line: String) {
        synchronized(lock) {
            val target = file ?: return
            if (lines >= MAX_LINES) return
            lines += 1
            runCatching { target.appendText(stamp.format(Date()) + "  " + line + "\n") }
        }
    }
}
