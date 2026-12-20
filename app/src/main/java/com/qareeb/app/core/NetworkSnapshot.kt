package com.qareeb.app.core

/**
 * One honest read of the network the phone is on.
 *
 * Every field is nullable on purpose: Android withholds some of them without the location
 * permission and the system location switch, and a value it withheld is shown as unavailable
 * rather than filled in with something that looks like data.
 */
data class NetworkSnapshot(
    val connected: Boolean = false,
    val ssid: String? = null,
    val bssid: String? = null,
    val frequencyMhz: Int? = null,
    val rssi: Int? = null,
    val ipv4: String? = null,
    val ipv6: List<String> = emptyList(),
    val gateway: String? = null,
    val dns: List<String> = emptyList(),
    val prefixLength: Int? = null,
    val subnet: String? = null,
    val validated: Boolean = false,
    val permissionGranted: Boolean = false,
    val locationEnabled: Boolean = false
) {
    val band: FrequencyBand
        get() = bandOfFrequency(frequencyMhz)

    val percent: Float
        get() = signalPercent(rssi)

    val signal: SignalBand
        get() = signalBand(rssi)
}
