package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The proximity arithmetic, tested off-device.
 *
 * The cases here are the ones the screen has to survive: a phone next to the router, one across
 * the flat, walls in between, each band, two phones on the same network, different link quality
 * between them, and ranging supported or not.
 */
class SignalMathTest {

    // --- the router ---

    @Test
    fun `a phone next to the router reads strong and a short distance`() {
        assertEquals(SignalBand.Strong, signalBand(-45))
        assertTrue(signalPercent(-45) > 0.85f)

        val estimate = estimateDistance(-45, FrequencyBand.Ghz5)
        assertNotNull(estimate)
        assertTrue(estimate!!.highMeters < 6.0)
        assertEquals(Confidence.Low, estimate.confidence)
        assertEquals(false, estimate.calibrated)
    }

    @Test
    fun `a phone far from the router reads weak and a long distance`() {
        assertEquals(SignalBand.Weak, signalBand(-88))
        assertTrue(signalPercent(-88) < 0.1f)

        val estimate = estimateDistance(-88, FrequencyBand.Ghz24)
        assertNotNull(estimate)
        assertTrue(estimate!!.lowMeters > 8.0)
    }

    @Test
    fun `walls and clutter pull the estimate in, which is why it is a range`() {
        // The same signal over a lossier path means less distance, which is exactly the wall case:
        // 2.4 GHz carries the higher indoor exponent of the two.
        val through2g = estimateDistance(-70, FrequencyBand.Ghz24)!!
        val through6g = estimateDistance(-70, FrequencyBand.Ghz6)!!
        assertTrue(through2g.highMeters < through6g.highMeters)
        assertTrue(through2g.lowMeters < through2g.highMeters)
    }

    @Test
    fun `every band is recognised from its frequency`() {
        assertEquals(FrequencyBand.Ghz24, bandOfFrequency(2412))
        assertEquals(FrequencyBand.Ghz5, bandOfFrequency(5180))
        assertEquals(FrequencyBand.Ghz6, bandOfFrequency(6135))
        assertEquals(FrequencyBand.Unknown, bandOfFrequency(0))
        assertEquals(FrequencyBand.Unknown, bandOfFrequency(null))
    }

    @Test
    fun `a calibration narrows the range and says so`() {
        val guessed = estimateDistance(-70, FrequencyBand.Ghz5)!!
        val measured = estimateDistance(-70, FrequencyBand.Ghz5, referenceRssiAt1m = -35)!!
        assertEquals(true, measured.calibrated)
        assertEquals(Confidence.Medium, measured.confidence)
        assertTrue(measured.highMeters - measured.lowMeters < guessed.highMeters - guessed.lowMeters)
    }

    @Test
    fun `no signal means no estimate, never a zero`() {
        assertNull(estimateDistance(null, FrequencyBand.Ghz5))
        assertNull(estimateDistance(0, FrequencyBand.Ghz5))
        assertEquals(0f, signalPercent(null))
        assertEquals(SignalBand.Unknown, signalBand(null))
    }

    @Test
    fun `the session keeps its own minimum, average and maximum`() {
        var stats = SignalStats()
        listOf(-60, -70, -50).forEach { stats = stats.add(it) }
        assertEquals(3, stats.samples)
        assertEquals(-70, stats.minimum)
        assertEquals(-50, stats.maximum)
        assertEquals(-60, stats.average)
        assertEquals(stats, stats.add(null))
    }

    // --- the other phone ---

    @Test
    fun `two phones on the same network read as good, medium or weak by latency`() {
        assertEquals(LinkQuality.Strong, linkQuality(12))
        assertEquals(LinkQuality.Medium, linkQuality(60))
        assertEquals(LinkQuality.Weak, linkQuality(220))
        assertEquals(LinkQuality.Unknown, linkQuality(null))
        assertEquals(LinkQuality.Unknown, linkQuality(0))
    }

    // --- ranging ---

    @Test
    fun `ranging is only supported when every gate is open`() {
        assertEquals(RttReason.Supported, rttReason(true, true, true, true))
        assertEquals(RttReason.NoManager, rttReason(false, true, true, true))
        assertEquals(RttReason.Unavailable, rttReason(true, false, true, true))
        assertEquals(RttReason.NoPermission, rttReason(true, true, false, true))
        assertEquals(RttReason.NoAccessPoint, rttReason(true, true, true, false))
    }

    // --- the subnet row ---

    @Test
    fun `the subnet is computed from the address and its prefix`() {
        assertEquals("192.168.1.0/24", subnetOf("192.168.1.34", 24))
        assertEquals("10.0.0.0/8", subnetOf("10.4.9.2", 8))
        assertEquals("172.16.0.0/16", subnetOf("172.16.31.9", 16))
        assertNull(subnetOf(null, 24))
        assertNull(subnetOf("192.168.1.34", null))
        assertNull(subnetOf("not-an-ip", 24))
    }
}
