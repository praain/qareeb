package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * An answer can only carry the m-lines the offer asked for, so reading the offer decides whether
 * a call can have video at all. This is the piece of negotiation that can be checked off-device.
 */
class SdpTest {

    private val audioOnly = """
        v=0
        o=- 1 2 IN IP4 127.0.0.1
        s=-
        t=0 0
        a=group:BUNDLE 0
        m=audio 9 UDP/TLS/RTP/SAVPF 111
        c=IN IP4 0.0.0.0
        a=mid:0
        a=sendrecv
        a=rtpmap:111 opus/48000/2
    """.trimIndent()

    private val audioAndVideo = """
        v=0
        o=- 1 2 IN IP4 127.0.0.1
        s=-
        t=0 0
        a=group:BUNDLE 0 1
        m=audio 9 UDP/TLS/RTP/SAVPF 111
        a=mid:0
        a=sendrecv
        m=video 9 UDP/TLS/RTP/SAVPF 96
        a=mid:1
        a=sendrecv
        a=rtpmap:96 VP8/90000
    """.trimIndent()

    @Test
    fun `an audio offer reads as audio`() {
        assertEquals("audio", mLineKinds(audioOnly))
    }

    @Test
    fun `an offer with a camera reads as audio and video`() {
        assertEquals("audio,video", mLineKinds(audioAndVideo))
    }

    @Test
    fun `a browser offer with carriage returns still reads correctly`() {
        assertEquals("audio,video", mLineKinds(audioAndVideo.replace("\n", "\r\n")))
    }

    @Test
    fun `a description with no media reads as none`() {
        assertEquals("none", mLineKinds("v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\n"))
        assertEquals("none", mLineKinds(""))
    }
}
