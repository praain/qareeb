package com.qareeb.app.core

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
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
    private const val RECENT_LINES = 40
    private const val NAME = "qareeb-call.log"

    private val lock = Any()
    private val stamp = SimpleDateFormat("HH:mm:ss.SSS", Locale.US)

    @Volatile
    private var file: File? = null

    @Volatile
    private var lines = 0

    /**
     * The same lines, in memory, for the screen.
     *
     * The file is written for the other machine to pull; this is for the person holding the phone.
     * When a call opens and nothing comes through, the last few lines on the call screen say
     * whether the invite arrived, whether an answer went out, whether the tracks landed and what
     * the connection did, which is the difference between a report and a guess.
     */
    private val _recent = MutableStateFlow<List<String>>(emptyList())
    val recent: StateFlow<List<String>> = _recent.asStateFlow()

    /** Starts a new trace for one call, in [dir]. Safe to call when a call is already running. */
    fun start(dir: File, first: String) {
        _recent.value = emptyList()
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
        // The screen keeps its own short list even before a call has a file, so an invite that
        // never turned into a call still leaves something to read.
        _recent.value = (_recent.value + line).takeLast(RECENT_LINES)
        synchronized(lock) {
            val target = file ?: return
            if (lines >= MAX_LINES) return
            lines += 1
            runCatching { target.appendText(stamp.format(Date()) + "  " + line + "\n") }
        }
    }
}
