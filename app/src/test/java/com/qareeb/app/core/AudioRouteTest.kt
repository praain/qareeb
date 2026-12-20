package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Which output a call starts on, and what the speaker button does. The routing itself needs a
 * phone, but this decision does not, and it is the part that can be wrong in a way people notice.
 */
class AudioRouteTest {

    @Test
    fun `a voice call starts at the ear`() {
        assertEquals(CallAudioRoute.Earpiece, defaultRouteFor(video = false))
    }

    @Test
    fun `a video call starts on the speaker`() {
        assertEquals(CallAudioRoute.Speaker, defaultRouteFor(video = true))
    }

    @Test
    fun `the speaker button swaps the output`() {
        assertEquals(CallAudioRoute.Speaker, toggledRoute(CallAudioRoute.Earpiece))
        assertEquals(CallAudioRoute.Earpiece, toggledRoute(CallAudioRoute.Speaker))
    }

    @Test
    fun `pressing it twice comes back to where it started`() {
        val start = defaultRouteFor(video = false)
        assertEquals(start, toggledRoute(toggledRoute(start)))
    }
}
