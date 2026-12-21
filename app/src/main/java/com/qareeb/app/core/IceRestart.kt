package com.qareeb.app.core

/**
 * What the phone's own addresses looked like at one moment.
 *
 * A call's candidates are host addresses on the Wi-Fi network it started on. When the phone moves
 * to another network, or the router hands it a different address, those candidates stop being
 * reachable: ICE keeps trying addresses that no longer exist and the call dies. Nothing in the SDP
 * says this happened, so the only thing that can notice is a comparison like this one.
 */
data class NetworkFingerprint(val interfaceName: String, val addresses: List<String>) {

    /** True when this is a different network, or the same one with different addresses. */
    fun differsFrom(other: NetworkFingerprint?): Boolean {
        // The first report is a baseline, not a change: a call that begins on a network has
        // nothing to fix yet.
        if (other == null) return false
        // No address means there is nothing to gather right now. Keep the new state as the
        // baseline so that the address coming back counts as a change.
        if (addresses.isEmpty()) return false
        return interfaceName != other.interfaceName || addresses != other.addresses
    }

    fun describe(): String =
        if (addresses.isEmpty()) "$interfaceName (no address)" else "$interfaceName ${addresses.joinToString(",")}"

    companion object {
        /** Normalises the pieces so the same network always produces the same value. */
        fun of(interfaceName: String?, addresses: Collection<String?>): NetworkFingerprint =
            NetworkFingerprint(
                interfaceName?.trim()?.lowercase().orEmpty(),
                addresses.mapNotNull { it?.trim()?.lowercase() }
                    .filter { it.isNotEmpty() }
                    .distinct()
                    .sorted()
            )
    }
}

/** What made the engine look at the connection. */
enum class IceTrigger {
    /** The call just began: nothing to compare against yet. */
    Started,

    /** The phone's addresses changed under the call. */
    NetworkChanged,

    /** ICE stopped passing media. */
    Disconnected,

    /** Media is flowing again. */
    Recovered
}

/** What to do about it. */
sealed class IceAction {
    /** Re-gather and renegotiate now. */
    object Restart : IceAction()

    /** Look again after [afterMs]; the moment is not right yet. */
    data class Defer(val afterMs: Long) : IceAction()

    /** Do nothing, for the stated reason. */
    data class Hold(val reason: String) : IceAction()
}

/**
 * Decides when an ICE restart is worth doing, and when it is only noise.
 *
 * Three things are deliberately not free: a restart costs a round of renegotiation, and two sides
 * restarting at the same moment collide. So a restart is held back when another negotiation is
 * already running, spaced out when the network reports several changes in a row (a handover does
 * that), capped per call, and only the inviter reacts to ICE going quiet. The side whose own
 * addresses changed always reacts, because it is the only one that knows.
 *
 * Pure logic, no Android and no WebRTC, so the decisions can be tested without a phone.
 */
class IceRestartPolicy(
    private val disconnectGraceMs: Long = 2_500,
    private val minGapMs: Long = 4_000,
    private val maxRestarts: Int = 4
) {
    private var lastRestartAt: Long? = null
    private var restarts = 0
    private var disconnectedAt = 0L

    val restartCount: Int
        get() = restarts

    fun decide(
        trigger: IceTrigger,
        inviter: Boolean,
        signalingStable: Boolean,
        nowMs: Long
    ): IceAction = when (trigger) {
        IceTrigger.Started -> {
            restarts = 0
            disconnectedAt = 0L
            lastRestartAt = null
            IceAction.Hold("the call just began")
        }

        IceTrigger.Recovered -> {
            disconnectedAt = 0L
            IceAction.Hold("media is flowing")
        }

        IceTrigger.Disconnected -> {
            if (disconnectedAt == 0L) disconnectedAt = nowMs
            when {
                // Two sides both restarting is a collision, and only one side owns the offer.
                // This side waits for the inviter instead of racing it.
                !inviter -> IceAction.Hold("waiting for the inviter to restart")

                // A short gap is normal, especially on Wi-Fi; give it a chance to heal itself.
                nowMs - disconnectedAt < disconnectGraceMs ->
                    IceAction.Defer(disconnectGraceMs - (nowMs - disconnectedAt))

                else -> gate(signalingStable, nowMs)
            }
        }

        IceTrigger.NetworkChanged -> gate(signalingStable, nowMs)
    }

    private fun gate(signalingStable: Boolean, nowMs: Long): IceAction {
        if (!signalingStable) return IceAction.Hold("another negotiation is already running")
        if (restarts >= maxRestarts) return IceAction.Hold("the restart budget for this call is spent")
        val previous = lastRestartAt
        if (previous != null) {
            val since = nowMs - previous
            if (since < minGapMs) return IceAction.Defer(minGapMs - since)
        }
        restarts += 1
        lastRestartAt = nowMs
        return IceAction.Restart
    }
}
