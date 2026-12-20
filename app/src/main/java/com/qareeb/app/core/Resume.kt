package com.qareeb.app.core

/**
 * The decisions behind resuming an interrupted file, kept pure so they can be tested without a
 * socket or a phone. The protocol itself is in docs/file-resume.md.
 *
 * The rule that makes this safe: the offset the sender declares in FILE_START is the truth on
 * disk. The receiver cuts its partial to that offset, so a lost receipt, an old peer or a stale
 * record all end in a full, correct transfer instead of a corrupt file.
 */

/** Where a transfer starts, and how much of the incoming stream to throw away to get there. */
data class ResumePlan(val startAt: Long, val skipIncoming: Long)

/** A file over this size waits for the receiver's answer; smaller ones just start from zero. */
const val RESUMABLE_MIN_BYTES = 4L * 1024 * 1024

/** How long a sender waits for the receiver's RECEIPT before streaming from zero. */
const val RESUME_WAIT_MS = 1500L

fun clampHave(have: Long, size: Long): Long = when {
    size <= 0L -> 0L
    have < 0L -> 0L
    have > size -> size
    else -> have
}

/**
 * [onDisk] is what the receiver actually has for this file, already checked against its record.
 *
 * When the declared offset is behind what is on disk the partial is cut back to it, which is how
 * "have 0" starts a clean file and "have M" continues one. When it is ahead, the bytes do not
 * exist and cannot be invented, so the stream is skipped up to that point instead of writing zeros.
 */
fun resumePlan(declaredHave: Long, onDisk: Long, size: Long): ResumePlan {
    val start = clampHave(declaredHave, size)
    val disk = onDisk.coerceIn(0L, if (size > 0L) size else 0L)
    return if (start <= disk) {
        ResumePlan(startAt = start, skipIncoming = 0L)
    } else {
        ResumePlan(startAt = disk, skipIncoming = start - disk)
    }
}

/**
 * Whether a partial on disk belongs to the transfer that just arrived: the id matches, or the name
 * and size do, because a retry after an app restart can carry a fresh id.
 */
fun partialMatches(
    recordId: String?,
    recordName: String?,
    recordSize: Long,
    id: String,
    name: String,
    size: Long
): Boolean {
    if (!recordId.isNullOrEmpty() && recordId == id) return true
    return recordName == name && recordSize == size
}

/** A finished transfer is one where the receiver ended up holding exactly the declared size. */
fun transferComplete(received: Long, size: Long): Boolean = size > 0L && received >= size
