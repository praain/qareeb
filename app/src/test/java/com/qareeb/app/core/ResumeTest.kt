package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The resume arithmetic, tested without a socket.
 *
 * The cases are the ones the protocol has to survive: a fresh send, a real resume, a lost receipt,
 * a sender that starts further in than the receiver can reach, a changed file, and a finished one.
 */
class ResumeTest {

    @Test
    fun `a fresh send starts at zero and skips nothing`() {
        val plan = resumePlan(declaredHave = 0L, onDisk = 0L, size = 5_000_000L)
        assertEquals(0L, plan.startAt)
        assertEquals(0L, plan.skipIncoming)
    }

    @Test
    fun `a resume continues from what the receiver holds`() {
        val plan = resumePlan(declaredHave = 2_000_000L, onDisk = 2_000_000L, size = 5_000_000L)
        assertEquals(2_000_000L, plan.startAt)
        assertEquals(0L, plan.skipIncoming)
    }

    @Test
    fun `a lost receipt falls back to a full send, never a corrupt file`() {
        // The sender never learned the offset, so it declares zero while 2 MB sit on disk.
        val plan = resumePlan(declaredHave = 0L, onDisk = 2_000_000L, size = 5_000_000L)
        assertEquals(0L, plan.startAt)
        assertEquals(0L, plan.skipIncoming)
    }

    @Test
    fun `a sender starting beyond what is on disk is skipped, not zero-filled`() {
        val plan = resumePlan(declaredHave = 3_000_000L, onDisk = 1_000_000L, size = 5_000_000L)
        assertEquals(1_000_000L, plan.startAt)
        assertEquals(2_000_000L, plan.skipIncoming)
    }

    @Test
    fun `an offset past the end is clamped to the size`() {
        assertEquals(5_000_000L, clampHave(9_000_000L, 5_000_000L))
        assertEquals(0L, clampHave(-5L, 5_000_000L))
        assertEquals(0L, clampHave(100L, 0L))
        val plan = resumePlan(declaredHave = 9_000_000L, onDisk = 1_000_000L, size = 5_000_000L)
        assertEquals(1_000_000L, plan.startAt)
        assertEquals(4_000_000L, plan.skipIncoming)
    }

    @Test
    fun `a partial belongs to the transfer by id, or by name and size`() {
        assertTrue(partialMatches("t-1", "report.pdf", 900L, "t-1", "report.pdf", 900L))
        // A retry after an app restart can carry a fresh id, so name and size decide.
        assertTrue(partialMatches("t-old", "report.pdf", 900L, "t-new", "report.pdf", 900L))
        // The same name with a different size is a different file.
        assertFalse(partialMatches("t-old", "report.pdf", 800L, "t-new", "report.pdf", 900L))
        assertFalse(partialMatches(null, "other.pdf", 900L, "t-new", "report.pdf", 900L))
    }

    @Test
    fun `a transfer is complete only at the declared size`() {
        assertTrue(transferComplete(900L, 900L))
        assertTrue(transferComplete(901L, 900L))
        assertFalse(transferComplete(899L, 900L))
        assertFalse(transferComplete(0L, 0L))
    }
}
