package com.qareeb.app.ui

import android.content.Context

/**
 * The version the phone actually installed, read from the package itself rather than written by
 * hand anywhere, so the number shown to the owner can never drift from the build.
 */
fun appVersion(context: Context): String = runCatching {
    context.packageManager.getPackageInfo(context.packageName, 0).versionName
}.getOrNull() ?: ""
