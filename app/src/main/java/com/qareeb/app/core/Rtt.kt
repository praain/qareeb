package com.qareeb.app.core

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.wifi.WifiManager
import android.net.wifi.rtt.RangingRequest
import android.net.wifi.rtt.RangingResult
import android.net.wifi.rtt.RangingResultCallback
import android.net.wifi.rtt.WifiRttManager
import android.os.Build
import androidx.core.content.ContextCompat
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import java.util.concurrent.Executor
import kotlin.coroutines.resume

/** What a real ranging attempt produced: a distance, or the reason there is none. */
data class RttResult(val meters: Double?, val reason: RttReason)

/**
 * Wi-Fi RTT (IEEE 802.11mc): the one way a phone can learn a real distance in metres.
 *
 * It measures the round trip to the access point itself, so it works for the router and for
 * nothing else: it cannot measure the distance to another phone, and it needs both the phone and
 * the access point to support 802.11mc. When either does not, the answer is the reason, never a
 * made-up number.
 */
class RttProbe(private val context: Context) {

    /** Whether ranging could work at all, without touching the radio. */
    fun reason(bssid: String?): RttReason {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) return RttReason.NoManager
        val manager = manager() ?: return RttReason.NoManager
        val granted = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val available = try {
            manager.isAvailable
        } catch (e: Exception) {
            false
        }
        return rttReason(
            managerPresent = true,
            rangingAvailable = available,
            permissionGranted = granted,
            accessPointFound = !bssid.isNullOrBlank()
        )
    }

    /**
     * One ranging attempt against the access point the phone is on. Scanning happens once, only
     * because the API needs the access point's channel to build the request; nothing here runs on
     * a timer.
     */
    suspend fun measure(bssid: String?): RttResult {
        val manager = manager() ?: return RttResult(null, RttReason.NoManager)
        if (ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.ACCESS_FINE_LOCATION
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            return RttResult(null, RttReason.NoPermission)
        }
        val available = try {
            manager.isAvailable
        } catch (e: Exception) {
            false
        }
        if (!available) return RttResult(null, RttReason.Unavailable)
        if (bssid.isNullOrBlank()) return RttResult(null, RttReason.NoAccessPoint)

        val wifi = context.applicationContext
            .getSystemService(Context.WIFI_SERVICE) as? WifiManager
            ?: return RttResult(null, RttReason.NoAccessPoint)

        var accessPoint = runCatching {
            wifi.scanResults.firstOrNull { it.BSSID.equals(bssid, ignoreCase = true) }
        }.getOrNull()

        if (accessPoint == null) {
            // The access point is not in the last scan, which is normal right after connecting.
            // One scan, one wait, then give up rather than retrying in a loop.
            runCatching { wifi.startScan() }
            delay(SCAN_WAIT_MS)
            accessPoint = runCatching {
                wifi.scanResults.firstOrNull { it.BSSID.equals(bssid, ignoreCase = true) }
            }.getOrNull()
        }
        if (accessPoint == null) return RttResult(null, RttReason.NoAccessPoint)

        val request = try {
            RangingRequest.Builder().addAccessPoint(accessPoint).build()
        } catch (e: Exception) {
            return RttResult(null, RttReason.Failed)
        }

        val executor = Executor { it.run() }
        val result = suspendCancellableCoroutine<RangingResult?> { continuation ->
            val callback = object : RangingResultCallback() {
                override fun onRangingResults(results: MutableList<RangingResult>) {
                    if (continuation.isActive) continuation.resume(results.firstOrNull())
                }

                override fun onRangingFailure(code: Int) {
                    if (continuation.isActive) continuation.resume(null)
                }
            }
            try {
                manager.startRanging(request, executor, callback)
            } catch (e: Exception) {
                if (continuation.isActive) continuation.resume(null)
            }
        } ?: return RttResult(null, RttReason.Failed)

        if (result.status != RangingResult.STATUS_SUCCESS) return RttResult(null, RttReason.Failed)
        val meters = result.distanceMm / 1000.0
        if (meters <= 0.0) return RttResult(null, RttReason.Failed)
        return RttResult(meters, RttReason.Supported)
    }

    private fun manager(): WifiRttManager? = try {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            context.applicationContext.getSystemService(WifiRttManager::class.java)
        } else {
            null
        }
    } catch (e: Exception) {
        null
    }

    private companion object {
        /** How long to give the radio to finish the single scan the API needs. */
        const val SCAN_WAIT_MS = 2500L
    }
}
