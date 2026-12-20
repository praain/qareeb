package com.qareeb.app.core

import kotlin.math.pow

/**
 * The arithmetic behind the proximity screens, kept away from Android so it can be tested on the
 * JVM in CI.
 *
 * Nothing here pretends to measure distance exactly. Signal strength is turned into a range, with
 * a confidence, and only a real 802.11mc ranging result is ever shown as a metre figure.
 */

/** How the signal reads at a glance. */
enum class SignalBand { Strong, Medium, Weak, Unknown }

/** How a pair of phones is talking, from the measured round trip. Never a distance. */
enum class LinkQuality { Strong, Medium, Weak, Unknown }

enum class Confidence { High, Medium, Low, None }

/** The Wi-Fi band in use, with the path-loss exponent that fits it indoors. */
enum class FrequencyBand(val exponent: Double) {
    Ghz24(2.7),
    Ghz5(2.3),
    Ghz6(2.2),
    Unknown(2.7)
}

/**
 * An estimated distance as a range, never as a single confident number.
 *
 * [calibrated] says whether the owner measured the signal at one metre, which is the only thing
 * that turns this from a guess into an estimate worth reading.
 */
data class DistanceEstimate(
    val lowMeters: Double,
    val highMeters: Double,
    val confidence: Confidence,
    val calibrated: Boolean
)

/** 0..1 across the range a phone sees in practice: -40 dBm excellent, -90 dBm unusable. */
fun signalPercent(rssi: Int?): Float {
    if (rssi == null || rssi >= 0) return 0f
    return ((rssi + 90f) / 50f).coerceIn(0f, 1f)
}

fun signalBand(rssi: Int?): SignalBand = when {
    rssi == null || rssi >= 0 -> SignalBand.Unknown
    rssi >= -55 -> SignalBand.Strong
    rssi >= -70 -> SignalBand.Medium
    else -> SignalBand.Weak
}

/** 2412 MHz is channel 1 on 2.4 GHz, 5180 is channel 36 on 5, 6135 is a 6E channel. */
fun bandOfFrequency(mhz: Int?): FrequencyBand = when {
    mhz == null || mhz <= 0 -> FrequencyBand.Unknown
    mhz in 2400..2500 -> FrequencyBand.Ghz24
    mhz in 4900..5895 -> FrequencyBand.Ghz5
    mhz in 5925..7125 -> FrequencyBand.Ghz6
    else -> FrequencyBand.Unknown
}

/** How good the link to another phone is, from the round trip. Latency is not distance. */
fun linkQuality(roundTripMs: Long?): LinkQuality = when {
    roundTripMs == null || roundTripMs <= 0L -> LinkQuality.Unknown
    roundTripMs <= 40L -> LinkQuality.Strong
    roundTripMs <= 120L -> LinkQuality.Medium
    else -> LinkQuality.Weak
}

/** The signal a phone typically reports one metre from a router. */
private const val DEFAULT_REFERENCE_DBM = -40.0

private const val MIN_METERS = 0.3
private const val MAX_METERS = 60.0

/**
 * Log-distance path loss: d = 10 ^ ((reference - rssi) / (10 * n)).
 *
 * Without a calibration the reference is an assumption, so the result is a wide range with low
 * confidence. With one, it narrows, but walls and interference still bend it: this is an estimate
 * of the path, not a tape measure.
 */
fun estimateDistance(
    rssi: Int?,
    band: FrequencyBand,
    referenceRssiAt1m: Int? = null
): DistanceEstimate? {
    if (rssi == null || rssi >= 0) return null
    val calibrated = referenceRssiAt1m != null && referenceRssiAt1m < 0
    val reference = if (calibrated) referenceRssiAt1m!!.toDouble() else DEFAULT_REFERENCE_DBM
    val exponent = band.exponent
    // Wider assumptions when nothing was measured, tighter ones after a calibration.
    val referenceSpread = if (calibrated) 3.0 else 6.0
    val exponentSpread = if (calibrated) 0.25 else 0.55

    fun meters(ref: Double, n: Double): Double =
        10.0.pow((ref - rssi) / (10.0 * n)).coerceIn(MIN_METERS, MAX_METERS)

    // The closest reading comes from a weaker reference and a lossier path; the farthest from the
    // opposite, so the range brackets every reasonable assumption.
    val low = meters(reference - referenceSpread, exponent + exponentSpread)
    val high = meters(reference + referenceSpread, (exponent - exponentSpread).coerceAtLeast(1.6))

    val confidence = when {
        calibrated -> Confidence.Medium
        rssi < -88 || rssi > -30 -> Confidence.Low
        else -> Confidence.Low
    }
    return DistanceEstimate(low, high, confidence, calibrated)
}

/**
 * Whether real ranging is possible at all, decided from the three facts that actually gate it, so
 * the screen can say why instead of guessing.
 */
enum class RttReason { Supported, NoManager, Unavailable, NoPermission, NoAccessPoint, Failed }

fun rttReason(
    managerPresent: Boolean,
    rangingAvailable: Boolean,
    permissionGranted: Boolean,
    accessPointFound: Boolean
): RttReason = when {
    !managerPresent -> RttReason.NoManager
    !permissionGranted -> RttReason.NoPermission
    !rangingAvailable -> RttReason.Unavailable
    !accessPointFound -> RttReason.NoAccessPoint
    else -> RttReason.Supported
}

/** 192.168.1.34 with a /24 prefix becomes 192.168.1.0/24, for the subnet row. */
fun subnetOf(ip: String?, prefixLength: Int?): String? {
    if (ip.isNullOrBlank() || prefixLength == null || prefixLength !in 0..32) return null
    val parts = ip.split('.')
    if (parts.size != 4) return null
    val value = parts.fold(0L) { acc, part ->
        val octet = part.toIntOrNull() ?: return null
        if (octet !in 0..255) return null
        (acc shl 8) or octet.toLong()
    }
    val mask = if (prefixLength == 0) 0L else (0xFFFFFFFFL shl (32 - prefixLength)) and 0xFFFFFFFFL
    val network = value and mask
    val text = listOf(24, 16, 8, 0).joinToString(".") { shift -> ((network shr shift) and 0xFF).toString() }
    return "$text/$prefixLength"
}

/** The session's own view of the signal: the screen keeps these while it is open. */
data class SignalStats(
    val samples: Int = 0,
    val minimum: Int? = null,
    val maximum: Int? = null,
    val average: Int? = null
) {
    fun add(rssi: Int?): SignalStats {
        if (rssi == null || rssi >= 0) return this
        val total = (average ?: 0) * samples + rssi
        val count = samples + 1
        return SignalStats(
            samples = count,
            minimum = minOf(minimum ?: rssi, rssi),
            maximum = maxOf(maximum ?: rssi, rssi),
            average = (total / count).toInt()
        )
    }
}
