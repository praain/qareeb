package com.qareeb.app.core

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.wifi.WifiManager
import android.os.Build
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.net.Inet4Address

/**
 * Everything the phone will tell us about the Wi-Fi link it is on right now.
 *
 * Android hands over the network name, the access point and the signal only while the app holds
 * the location permission and the phone's location switch is on; without that the fields come back
 * null and [permissionGranted] or [locationEnabled] says why, so the screen can be honest instead
 * of showing a placeholder that looks like data.
 */
data class WifiDetails(
    val connected: Boolean = false,
    val ssid: String? = null,
    val bssid: String? = null,
    /** The phone's own MAC, when this Android version still reports a real one. */
    val macAddress: String? = null,
    val ipAddress: String? = null,
    /** Signal strength in dBm. Always negative; closer to zero is stronger. */
    val rssi: Int? = null,
    val permissionGranted: Boolean = false,
    val locationEnabled: Boolean = false
) {
    /** 0..1 across the range a phone sees in practice, for the ring. */
    val strength: Float
        get() = rssi?.let { ((it + 90) / 50f).coerceIn(0f, 1f) } ?: 0f
}

/**
 * Reads the Wi-Fi state and keeps it in a StateFlow, refreshed on a timer.
 *
 * The values are read from the system each time rather than cached: the signal moves constantly
 * and the connection can drop at any moment.
 */
class WifiMonitor(private val context: Context) {

    private val _details = MutableStateFlow(read())
    val details: StateFlow<WifiDetails> = _details.asStateFlow()

    private var job: Job? = null

    /** Starts the periodic read. Calling it again while it runs does nothing. */
    fun start(scope: CoroutineScope, intervalMs: Long = 2000L) {
        if (job?.isActive == true) return
        job = scope.launch {
            while (isActive) {
                _details.value = read()
                delay(intervalMs)
            }
        }
    }

    fun stop() {
        job?.cancel()
        job = null
    }

    /** Reads once, right now, for the refresh button. */
    fun refresh() {
        _details.value = read()
    }

    @Suppress("DEPRECATION")
    fun read(): WifiDetails {
        val permissionGranted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val locationEnabled = isLocationEnabled()

        val wifi = context.applicationContext
            .getSystemService(Context.WIFI_SERVICE) as? WifiManager
        val info = try {
            wifi?.connectionInfo
        } catch (e: Exception) {
            null
        }
        val connected = wifi?.isWifiEnabled == true && (info?.networkId ?: -1) != -1

        // Without the permission and the location switch Android reports an unknown network and a
        // dummy address, so those are dropped rather than shown as if they were real.
        val readable = permissionGranted && locationEnabled

        val ssid = if (connected && readable) {
            info?.ssid?.trim('"')?.takeIf { it.isNotEmpty() && it != UNKNOWN_SSID }
        } else {
            null
        }
        val bssid = if (connected && readable) cleanAddress(info?.bssid) else null
        val mac = if (connected) cleanAddress(info?.macAddress) else null
        val rssi = if (connected && readable) info?.rssi?.takeIf { it < 0 } else null

        return WifiDetails(
            connected = connected,
            ssid = ssid,
            bssid = bssid,
            macAddress = mac,
            ipAddress = if (connected) localIpv4() else null,
            rssi = rssi,
            permissionGranted = permissionGranted,
            locationEnabled = locationEnabled
        )
    }

    private fun localIpv4(): String? = try {
        val manager = context.applicationContext
            .getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        val network = manager?.activeNetwork
        val properties = network?.let { manager.getLinkProperties(it) }
        properties?.linkAddresses
            ?.firstOrNull { it.address is Inet4Address }
            ?.address
            ?.hostAddress
    } catch (e: Exception) {
        null
    }

    private fun isLocationEnabled(): Boolean = try {
        val manager = context.applicationContext
            .getSystemService(Context.LOCATION_SERVICE) as? LocationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            manager?.isLocationEnabled == true
        } else {
            manager?.isProviderEnabled(LocationManager.GPS_PROVIDER) == true ||
                manager?.isProviderEnabled(LocationManager.NETWORK_PROVIDER) == true
        }
    } catch (e: Exception) {
        false
    }

    /** Drops the placeholder addresses Android returns instead of a real one. */
    private fun cleanAddress(value: String?): String? {
        val text = value?.trim().orEmpty()
        if (text.isEmpty()) return null
        if (text == "02:00:00:00:00:00" || text == "00:00:00:00:00:00") return null
        return text
    }

    private companion object {
        const val UNKNOWN_SSID = "<unknown ssid>"
    }
}
