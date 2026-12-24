package com.qareeb.app.core

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiInfo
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
import java.net.Inet6Address

/**
 * Reads the Wi-Fi link and keeps it fresh without polling the network.
 *
 * The connection, the addresses, the gateway, the DNS servers and the subnet come from a
 * NetworkCallback, so they change the moment the system changes them. Only the signal strength is
 * read on a timer, because it moves constantly and there is no callback for it that a normal app
 * can rely on: that timer runs only while something is watching, and stops the moment it is not.
 */
class WifiMonitor(private val context: Context) {

    private val _snapshot = MutableStateFlow(read())
    val snapshot: StateFlow<NetworkSnapshot> = _snapshot.asStateFlow()

    private val _stats = MutableStateFlow(SignalStats())
    val stats: StateFlow<SignalStats> = _stats.asStateFlow()

    private var job: Job? = null
    private var callback: ConnectivityManager.NetworkCallback? = null

    /** Starts watching. Calling it again while it runs does nothing. */
    fun start(scope: CoroutineScope) {
        if (job?.isActive == true) return
        register()
        sample()
        job = scope.launch {
            while (isActive) {
                delay(SIGNAL_INTERVAL_MS)
                sample()
            }
        }
    }

    /** Stops everything: no timer, no callback, no battery spent on a screen nobody sees. */
    fun stop() {
        job?.cancel()
        job = null
        unregister()
    }

    /** Reads once, right now, for the refresh button. */
    fun refresh() {
        sample()
    }

    /** Forgets the session's minimum, average and maximum. */
    fun resetStats() {
        _stats.value = SignalStats().add(_snapshot.value.rssi)
    }

    private fun sample() {
        val fresh = read()
        _snapshot.value = fresh
        _stats.value = _stats.value.add(fresh.rssi)
    }

    private fun register() {
        if (callback != null) return
        val manager = context.applicationContext
            .getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .build()
        val watcher = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = sample()

            override fun onLost(network: Network) = sample()

            override fun onLinkPropertiesChanged(network: Network, linkProperties: android.net.LinkProperties) =
                sample()

            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = sample()
        }
        try {
            manager.registerNetworkCallback(request, watcher)
            callback = watcher
        } catch (e: Exception) {
            // Registration can fail while the app is in the background; the timer still works.
            callback = null
        }
    }

    private fun unregister() {
        val watcher = callback ?: return
        callback = null
        try {
            val manager = context.applicationContext
                .getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            manager?.unregisterNetworkCallback(watcher)
        } catch (e: Exception) {
            // Already gone.
        }
    }

    @Suppress("DEPRECATION")
    fun read(): NetworkSnapshot {
        val permissionGranted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val locationEnabled = isLocationEnabled()

        val connectivity = context.applicationContext
            .getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        val network = try {
            connectivity?.activeNetwork
        } catch (e: Exception) {
            null
        }
        val caps = network?.let { runCatching { connectivity?.getNetworkCapabilities(it) }.getOrNull() }
        val link = network?.let { runCatching { connectivity?.getLinkProperties(it) }.getOrNull() }

        val connected = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
        val wifi = context.applicationContext
            .getSystemService(Context.WIFI_SERVICE) as? WifiManager

        // On 29+ the transport info is the modern way to the same object; connectionInfo stays as
        // the fallback for older phones.
        val info: WifiInfo? = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                caps?.transportInfo as? WifiInfo
            } else {
                null
            } ?: wifi?.connectionInfo
        } catch (e: Exception) {
            null
        }

        // Android withholds exactly two things from this object: the network name and the access
        // point address. It keeps them redacted unless the caller passes the same check that
        // guards scan results, which is the fine location permission plus the system location
        // switch being on (WifiServiceImpl.getConnectionInfo clears the redaction only after
        // enforceCanAccessScanResults succeeds). Signal strength, frequency, the addresses and the
        // routes are not withheld, so they are read whether location is on or not.
        val nameReadable = permissionGranted && locationEnabled

        val ssid = if (connected && nameReadable) {
            info?.ssid?.trim('"')?.takeIf { it.isNotEmpty() && it != UNKNOWN_SSID }
        } else {
            null
        }
        val bssid = if (connected && nameReadable) cleanAddress(info?.bssid) else null
        val rssi = if (connected) info?.rssi?.takeIf { it < 0 } else null
        val frequency = if (connected) info?.frequency?.takeIf { it > 0 } else null

        val addresses = link?.linkAddresses.orEmpty()
        val ipv4Address = addresses.firstOrNull { it.address is Inet4Address }
        val ipv6 = addresses.mapNotNull { address ->
            (address.address as? Inet6Address)?.hostAddress
        }.filterNot { it.startsWith("fe80") }.distinct()
        val ipv4 = ipv4Address?.address?.hostAddress
        val prefix = ipv4Address?.prefixLength

        val gateway = link?.routes?.firstOrNull { it.isDefaultRoute }?.gateway?.hostAddress
            ?: link?.routes?.firstOrNull { it.gateway != null }?.gateway?.hostAddress

        return NetworkSnapshot(
            connected = connected,
            ssid = ssid,
            bssid = bssid,
            frequencyMhz = frequency,
            rssi = rssi,
            ipv4 = ipv4,
            ipv6 = ipv6,
            gateway = gateway,
            dns = link?.dnsServers.orEmpty().mapNotNull { it.hostAddress }.distinct(),
            prefixLength = prefix,
            subnet = subnetOf(ipv4, prefix),
            validated = caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED) == true,
            permissionGranted = permissionGranted,
            locationEnabled = locationEnabled
        )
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

    companion object {
        private const val UNKNOWN_SSID = "<unknown ssid>"

        /** Signal only: three seconds is enough for a gauge the eye can follow. */
        const val SIGNAL_INTERVAL_MS = 3000L
    }
}
