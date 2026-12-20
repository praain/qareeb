package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/**
 * The fingerprint is what the owner compares on both screens before trusting a device, so its
 * shape is part of the pairing contract with the desktop.
 */
class TrustTest {

    @Test
    fun `the fingerprint is two groups of four uppercase hex digits`() {
        val shown = fingerprintOf("qareeb-test-device")
        assertEquals(9, shown.length)
        assertEquals("78E9-0A1E", shown)
        assertEquals(true, Regex("[0-9A-F]{4}-[0-9A-F]{4}").matches(shown))
    }

    @Test
    fun `the same device always shows the same fingerprint`() {
        assertEquals(fingerprintOf("abc-123"), fingerprintOf("abc-123"))
    }

    @Test
    fun `two different devices do not share a fingerprint here`() {
        assertNotEquals(fingerprintOf("abc-123"), fingerprintOf("abc-124"))
    }
}
