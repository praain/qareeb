package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException

/**
 * The frame format is the contract with the desktop, so it is pinned here: a change to the magic,
 * the header size, the type numbers or the length encoding breaks every paired device.
 */
class WireTest {

    private fun roundTrip(type: FrameType, payload: ByteArray): Frame? {
        val out = ByteArrayOutputStream()
        FrameWriter(out).write(type, payload)
        return FrameReader(ByteArrayInputStream(out.toByteArray())).read()
    }

    @Test
    fun `a text frame survives a round trip`() {
        val payload = """{"id":"m1","text":"سلام"}""".toByteArray(Charsets.UTF_8)
        val frame = roundTrip(FrameType.TEXT, payload)
        assertEquals(FrameType.TEXT, frame?.type)
        assertEquals("""{"id":"m1","text":"سلام"}""", frame?.text())
    }

    @Test
    fun `an empty payload is a frame with no body`() {
        val frame = roundTrip(FrameType.CALL_ACCEPT, ByteArray(0))
        assertEquals(FrameType.CALL_ACCEPT, frame?.type)
        assertEquals(0, frame?.payload?.size)
    }

    @Test
    fun `a full chunk of file bytes survives unchanged`() {
        val payload = ByteArray(Wire.CHUNK_SIZE) { (it % 251).toByte() }
        val frame = roundTrip(FrameType.FILE_CHUNK, payload)
        assertEquals(Wire.CHUNK_SIZE, frame?.payload?.size)
        assertEquals(true, frame?.payload?.contentEquals(payload))
    }

    @Test
    fun `a closed stream reads as no frame, not as an error`() {
        assertNull(FrameReader(ByteArrayInputStream(ByteArray(0))).read())
    }

    @Test
    fun `a stream that is not Qareeb is refused`() {
        val bytes = ByteArray(10)
        bytes[0] = 'X'.code.toByte()
        assertThrows(IOException::class.java) {
            FrameReader(ByteArrayInputStream(bytes)).read()
        }
    }

    @Test
    fun `an unknown frame type is skipped, so an older build keeps talking to a newer one`() {
        val out = ByteArrayOutputStream()
        // A frame of a type this build does not know, carrying a body, then a text frame.
        val unknown = byteArrayOf(0x51, 0x52, 0x42, 0x31, 0x7F, 0, 0, 0, 0, 3)
        out.write(unknown)
        out.write(byteArrayOf(1, 2, 3))
        FrameWriter(out).write(FrameType.TEXT, "hello".toByteArray())
        val frame = FrameReader(ByteArrayInputStream(out.toByteArray())).read()
        assertEquals(FrameType.TEXT, frame?.type)
        assertEquals("hello", frame?.text())
    }

    @Test
    fun `a payload larger than the cap is refused before it is allocated`() {
        val out = ByteArrayOutputStream()
        // Magic, a valid type, then a length of 4 MiB with no body behind it.
        out.write(byteArrayOf(0x51, 0x52, 0x42, 0x31, FrameType.TEXT.code.toByte(), 0, 0, 0x40, 0, 0))
        assertThrows(IOException::class.java) {
            FrameReader(ByteArrayInputStream(out.toByteArray())).read()
        }
    }

    @Test
    fun `the type numbers the desktop relies on do not move`() {
        assertEquals(1, FrameType.HELLO.code)
        assertEquals(8, FrameType.CALL_INVITE.code)
        assertEquals(9, FrameType.CALL_ACCEPT.code)
        assertEquals(13, FrameType.CALL_SDP.code)
        assertEquals(14, FrameType.CALL_ICE.code)
        assertEquals(15, FrameType.TRUST_REQUEST.code)
        assertEquals(17, FrameType.LIST_DIR.code)
        assertEquals(19, FrameType.PULL.code)
        assertEquals(10, Wire.HEADER_SIZE)
    }
}
