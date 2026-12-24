package com.qareeb.app.core

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.wifi.WifiInfo
import android.net.wifi.WifiManager
import android.os.Build
import androidx.core.content.ContextCompat

/**
 * What the platform actually hands back about the connected network, raw and unedited.
 *
 * This exists because the rule about the network name is worth more as a reading from the phone
 * than as a paragraph from the documentation: Android hides the name from apps that do not hold
 * location, the code says so, and a phone can disagree. Every line below is either a value the
 * system returned or the exception it threw. Nothing is interpreted, and nothing is filled in.
 */
object SsidProbe {

    /** The one permission this probe asks for: nearby Wi-Fi devices, and nothing else. */
    val PERMISSION: String? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            "android.permission.NEARBY_WIFI_DEVICES"
        } else {
            null
        }

    fun report(context: Context): String {
        val app = context.applicationContext
        val out = StringBuilder()

        out.appendLine("Android " + Build.VERSION.RELEASE + " (API " + Build.VERSION.SDK_INT + ")")
        out.appendLine("device: " + Build.MANUFACTURER + " " + Build.MODEL)
        out.appendLine("app targetSdk: " + app.applicationInfo.targetSdkVersion)
        out.appendLine("app version: " + versionName(context))
        out.appendLine("")

        out.appendLine("NEARBY_WIFI_DEVICES: " + permissionState(context, PERMISSION))
        out.appendLine("ACCESS_FINE_LOCATION: " + permissionState(context, Manifest.permission.ACCESS_FINE_LOCATION))
        out.appendLine("ACCESS_COARSE_LOCATION: " + permissionState(context, Manifest.permission.ACCESS_COARSE_LOCATION))
        out.appendLine("location switch: " + locationSwitch(context))
        out.appendLine("")

        val wifi = app.getSystemService(Context.WIFI_SERVICE) as? WifiManager

        out.appendLine("--- WifiManager.getConnectionInfo()")
        if (wifi == null) {
            out.appendLine("no WifiManager")
        } else {
            out.appendLine("isWifiEnabled: " + runCatching { wifi.isWifiEnabled }.getOrElse { threw(it) })
            val info = runCatching { wifi.connectionInfo }
            val connection = info.getOrNull()
            if (info.isFailure) out.appendLine("threw: " + threw(info.exceptionOrNull()!!))
            if (connection == null) {
                out.appendLine("null")
            } else {
                out.appendLine("ssid (raw): " + runCatching { connection.ssid }.getOrElse { threw(it) })
                out.appendLine("bssid (raw): " + runCatching { connection.bssid }.getOrElse { threw(it) })
                out.appendLine("rssi: " + runCatching { connection.rssi }.getOrElse { threw(it) })
                out.appendLine("frequency: " + runCatching { connection.frequency }.getOrElse { threw(it) })
                out.appendLine("networkId: " + runCatching { connection.networkId }.getOrElse { threw(it) })
            }
            // The scan path is the one that definitely wants location: it is here so the refusal,
            // if it comes, is on the record too.
            out.appendLine("scanResults: " + runCatching { wifi.scanResults.size.toString() }
                .getOrElse { threw(it) })
        }
        out.appendLine("")

        out.appendLine("--- ConnectivityManager / NetworkCapabilities")
        val manager = app.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        val caps = runCatching {
            manager?.activeNetwork?.let { manager.getNetworkCapabilities(it) }
        }.getOrElse { null }
        if (caps == null) {
            out.appendLine("null")
        } else {
            out.appendLine("wifi transport: " + caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI))
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                out.appendLine("caps.getSsid(): " + runCatching { caps.ssid }.getOrElse { threw(it) })
            }
            val transport = runCatching { caps.transportInfo as? WifiInfo }.getOrNull()
            if (transport == null) {
                out.appendLine("transportInfo: null")
            } else {
                out.appendLine("transportInfo.ssid: " + runCatching { transport.ssid }.getOrElse { threw(it) })
                out.appendLine("transportInfo.bssid: " + runCatching { transport.bssid }.getOrElse { threw(it) })
                out.appendLine("transportInfo.rssi: " + runCatching { transport.rssi }.getOrElse { threw(it) })
                out.appendLine("transportInfo.frequency: " + runCatching { transport.frequency }.getOrElse { threw(it) })
                out.appendLine("transportInfo.networkId: " + runCatching { transport.networkId }.getOrElse { threw(it) })
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    out.appendLine(
                        "applicableRedactions: " +
                            runCatching { transport.applicableRedactions.toString() }.getOrElse { threw(it) }
                    )
                }
            }
        }
        return out.toString()
    }

    private fun permissionState(context: Context, permission: String?): String {
        if (permission == null) return "not on this Android version"
        val granted = ContextCompat.checkSelfPermission(context, permission) ==
            PackageManager.PERMISSION_GRANTED
        return if (granted) "granted" else "denied"
    }

    private fun locationSwitch(context: Context): String = try {
        val manager = context.applicationContext
            .getSystemService(Context.LOCATION_SERVICE) as? LocationManager
        if (manager == null) "unknown" else if (manager.isLocationEnabled) "on" else "off"
    } catch (e: Exception) {
        threw(e)
    }

    private fun versionName(context: Context): String = try {
        context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: "?"
    } catch (e: Exception) {
        "?"
    }

    private fun threw(error: Throwable): String =
        error.javaClass.simpleName + ": " + (error.message ?: "")
}
