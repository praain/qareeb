package com.qareeb.app.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.ContextCompat

/**
 * Permissions are asked for at the moment the feature is used, never at launch.
 *
 * Each request carries one short line the app shows first, so the system dialog is never a
 * surprise, and a refusal costs that one feature instead of the app: the screen says what it needs
 * and offers to ask again, and everything else keeps working.
 */

/** The microphone: needed the moment a call starts or is answered. */
val PERM_MIC = Manifest.permission.RECORD_AUDIO

/** The camera: needed only for a video call, never for a voice one. */
val PERM_CAMERA = Manifest.permission.CAMERA

/** Notifications: needed only once notifications are switched on. */
val PERM_NOTIFICATIONS: String? =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        Manifest.permission.POST_NOTIFICATIONS
    } else {
        null
    }

/**
 * Location: never required. Android withholds exactly one field from the Wi-Fi screen without it,
 * the network name (the access point address goes with it), and it withholds it on every version:
 * WifiServiceImpl.getConnectionInfo only clears that redaction for an app that passes the same
 * check as scan results, which is fine location plus the system location switch. Signal strength,
 * band and the addresses need nothing. So refusing costs the name, and the one real measurement
 * asks for it at the moment it is tapped.
 */
val PERM_LOCATION: List<String> = listOf(
    Manifest.permission.ACCESS_FINE_LOCATION,
    Manifest.permission.ACCESS_COARSE_LOCATION
)

/** Ranging on Android 13 and later asks for this alongside location. */
val PERM_WIFI_NEARBY: String? =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        Manifest.permission.NEARBY_WIFI_DEVICES
    } else {
        null
    }

/**
 * The phone's pictures: needed the moment the photo grid opens, and only then.
 *
 * Android 13 replaced the storage permission with one for images; below it, the old storage
 * permission still applies, so the list is what this phone actually understands.
 */
val PERM_IMAGES: List<String> =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        listOf(Manifest.permission.READ_MEDIA_IMAGES)
    } else {
        listOf(Manifest.permission.READ_EXTERNAL_STORAGE)
    }

/** One request: what to ask for, the line that explains it, and what to run once it is granted. */
class Ask(val permissions: List<String>, val reason: String, val onGranted: () -> Unit)

/**
 * Asks for a permission only if it is still missing, and runs [Ask.onGranted] straight away when
 * it is already granted, so a granted permission never shows a dialog again.
 */
class PermissionAsker(
    private val granted: (String) -> Boolean,
    private val launch: (Ask) -> Unit
) {
    fun has(permission: String): Boolean = granted(permission)

    fun request(permissions: List<String>, reason: String, onGranted: () -> Unit) {
        val missing = permissions.filterNot(granted)
        if (missing.isEmpty()) onGranted() else launch(Ask(missing, reason, onGranted))
    }
}

fun isGranted(context: Context, permission: String): Boolean =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

fun openAppSettings(context: Context) {
    val intent = Intent(
        Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
        Uri.fromParts("package", context.packageName, null)
    ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    runCatching { context.startActivity(intent) }
}
