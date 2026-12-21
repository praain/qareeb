package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class IceRestartTest {

    private fun fp(name: String, vararg addresses: String) = NetworkFingerprint.of(name, addresses.toList())

    @Test
    fun `the first report is a baseline and nothing else`() {
        assertFalse(fp("wlan0", "192.168.1.5").differsFrom(null))
    }

    @Test
    fun `the same network with the same address is not a change`() {
        val before = fp("wlan0", "192.168.1.5")
        val after = fp("wlan0", "192.168.1.5")
        assertFalse(after.differsFrom(before))
    }

    @Test
    fun `order and case of addresses do not matter`() {
        val before = NetworkFingerprint.of("wlan0", listOf("192.168.1.5", "FE80::1"))
        val after = NetworkFingerprint.of("WLAN0", listOf("fe80::1", "192.168.1.5"))
        assertFalse(after.differsFrom(before))
    }

    @Test
    fun `a new address on the same interface is a change`() {
        val before = fp("wlan0", "192.168.1.5")
        val after = fp("wlan0", "192.168.1.9")
        assertTrue(after.differsFrom(before))
    }

    @Test
    fun `another interface is a change`() {
        val before = fp("wlan0", "192.168.1.5")
        val after = fp("wlan1", "192.168.1.5")
        assertTrue(after.differsFrom(before))
    }

    @Test
    fun `losing the address is not a restart, coming back with one is`() {
        val before = fp("wlan0", "192.168.1.5")
        val gone = fp("wlan0")
        assertFalse(gone.differsFrom(before))
        assertTrue(fp("wlan0", "192.168.1.7").differsFrom(gone))
    }

    @Test
    fun `a network change during a call restarts`() {
        val policy = IceRestartPolicy()
        policy.decide(IceTrigger.Started, inviter = true, signalingStable = true, nowMs = 0)
        val action = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 10_000)
        assertEquals(IceAction.Restart, action)
    }

    @Test
    fun `the side that accepted the call still restarts on its own network change`() {
        val policy = IceRestartPolicy()
        policy.decide(IceTrigger.Started, inviter = false, signalingStable = true, nowMs = 0)
        val action = policy.decide(IceTrigger.NetworkChanged, inviter = false, signalingStable = true, nowMs = 10_000)
        assertEquals(IceAction.Restart, action)
    }

    @Test
    fun `a restart is held while another negotiation is running`() {
        val policy = IceRestartPolicy()
        val action = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = false, nowMs = 10_000)
        assertTrue(action is IceAction.Hold)
        assertEquals(0, policy.restartCount)
    }

    @Test
    fun `ice going quiet is given a moment before anything happens`() {
        val policy = IceRestartPolicy(disconnectGraceMs = 2_500)
        val first = policy.decide(IceTrigger.Disconnected, inviter = true, signalingStable = true, nowMs = 10_000)
        assertEquals(IceAction.Defer(2_500), first)
        val later = policy.decide(IceTrigger.Disconnected, inviter = true, signalingStable = true, nowMs = 12_500)
        assertEquals(IceAction.Restart, later)
    }

    @Test
    fun `media coming back cancels the wait`() {
        val policy = IceRestartPolicy(disconnectGraceMs = 2_500)
        policy.decide(IceTrigger.Disconnected, inviter = true, signalingStable = true, nowMs = 10_000)
        policy.decide(IceTrigger.Recovered, inviter = true, signalingStable = true, nowMs = 11_000)
        // A fresh disconnect starts its own grace, so this one is a wait, not a restart.
        val again = policy.decide(IceTrigger.Disconnected, inviter = true, signalingStable = true, nowMs = 11_200)
        assertEquals(IceAction.Defer(2_500), again)
        assertEquals(0, policy.restartCount)
    }

    @Test
    fun `the side that accepted does not restart when ice goes quiet`() {
        val policy = IceRestartPolicy(disconnectGraceMs = 2_500)
        val action = policy.decide(IceTrigger.Disconnected, inviter = false, signalingStable = true, nowMs = 10_000)
        assertTrue(action is IceAction.Hold)
        assertEquals(0, policy.restartCount)
    }

    @Test
    fun `a burst of network changes restarts once, then waits out the gap`() {
        val policy = IceRestartPolicy(minGapMs = 4_000)
        val first = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 10_000)
        assertEquals(IceAction.Restart, first)
        val second = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 11_000)
        assertEquals(IceAction.Defer(3_000), second)
        val third = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 14_000)
        assertEquals(IceAction.Restart, third)
        assertEquals(2, policy.restartCount)
    }

    @Test
    fun `the restart budget for one call is finite`() {
        val policy = IceRestartPolicy(minGapMs = 1_000, maxRestarts = 2)
        var now = 0L
        repeat(2) {
            assertEquals(
                IceAction.Restart,
                policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = now)
            )
            now += 5_000
        }
        val spent = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = now)
        assertTrue(spent is IceAction.Hold)
        assertEquals(2, policy.restartCount)
    }

    @Test
    fun `a new call starts with a fresh budget`() {
        val policy = IceRestartPolicy(minGapMs = 1_000, maxRestarts = 1)
        policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 10_000)
        policy.decide(IceTrigger.Started, inviter = true, signalingStable = true, nowMs = 20_000)
        val action = policy.decide(IceTrigger.NetworkChanged, inviter = true, signalingStable = true, nowMs = 30_000)
        assertEquals(IceAction.Restart, action)
    }
}
