package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The beacon is what the other side measures loss from, so its shape is pinned here: a number that
 * rises by one per beacon, and the same description the handshake carries.
 */
class BeaconTest {

    @Test
    fun `a beacon says who it is, where to connect, and which one it is`() {
        val payload = Beacon.payload(seq = 7, id = "abc", name = "Ibrahim", port = 47820, app = "qareeb 0.2.13")
        assertEquals("abc", payload["id"])
        assertEquals("Ibrahim", payload["name"])
        assertEquals(47820, payload["port"])
        assertEquals(7L, payload["seq"])
        assertEquals("qareeb 0.2.13", payload["app"])
        assertEquals("phone", payload["type"])
        assertEquals(Identity.CAPABILITIES, payload["caps"])
    }

    @Test
    fun `the capabilities are the ones the build really has`() {
        assertEquals(
            listOf("files", "resume", "trust", "listing", "pull", "calls", "video"),
            Identity.CAPABILITIES
        )
        assertTrue(Beacon.payload(1, "a", "b", 1, "q").containsKey("caps"))
    }

    @Test
    fun `the counter starts at one and rises by one`() {
        val sequence = BeaconSequence()
        assertEquals(1L, sequence.next())
        assertEquals(2L, sequence.next())
        assertEquals(3L, sequence.next())
    }

    @Test
    fun `two beacons from the same phone differ only in the number`() {
        val sequence = BeaconSequence()
        val first = Beacon.payload(sequence.next(), "abc", "Ibrahim", 47820, "qareeb 0.2.13")
        val second = Beacon.payload(sequence.next(), "abc", "Ibrahim", 47820, "qareeb 0.2.13")
        assertNotEquals(first["seq"], second["seq"])
        assertEquals(first.keys, second.keys)
        assertEquals(first["caps"], second["caps"])
        assertEquals((second["seq"] as Long) - (first["seq"] as Long), 1L)
    }
}
