package com.qareeb.app.core

import android.content.Context
import android.net.wifi.WifiManager

/** What the phone's own Wi-Fi link looks like right now. */
data class WifiStatus(
    val connected: Boolean = false,
    val ssid: String? = null,
    /** 0 when not connected, otherwise 1 (weak) to 4 (excellent). */
    val level: Int = 0,
    val rssi: Int = -127
)

/**
 * Reads the network name and signal strength from the system.
 *
 * Android only hands these over when the app holds the location permission and the phone's
 * location switch is on; without that the name comes back as an unknown placeholder, which is why
 * the caller shows an honest fallback instead of inventing a name.
 */
fun readWifiStatus(context: Context): WifiStatus {
    return try {
        val manager = context.applicationContext
            .getSystemService(Context.WIFI_SERVICE) as? WifiManager
            ?: return WifiStatus()
        @Suppress("DEPRECATION")
        val info = manager.connectionInfo ?: return WifiStatus()
        @Suppress("DEPRECATION")
        val connected = manager.isWifiEnabled && info.networkId != -1
        @Suppress("DEPRECATION")
        val raw = info.ssid.orEmpty()
        val ssid = raw.trim('"').takeIf { it.isNotEmpty() && it != "<unknown ssid>" }
        val rssi = info.rssi
        val level = if (connected && rssi < 0) {
            @Suppress("DEPRECATION")
            (WifiManager.calculateSignalLevel(rssi, 4) + 1).coerceIn(1, 4)
        } else {
            0
        }
        WifiStatus(connected = connected, ssid = ssid, level = level, rssi = rssi)
    } catch (e: Exception) {
        WifiStatus()
    }
}
