package com.qareeb.app.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.Base64
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * The picture a device shows on a call.
 *
 * One picture belongs to this device: picked and cropped in Settings and kept in the app's own
 * files. A small square copy rides inside the call invite, so the other side can show it at once
 * without pairing first, and every device keeps the last picture it saw for each device it called.
 */
object DevicePhoto {
    /** What travels in an invite: small enough for one control frame. */
    private const val SEND_SIZE = 256

    /** What is kept on this device, sharp enough for a full-screen circle. */
    private const val STORE_SIZE = 512

    private fun ownFile(context: Context) = File(context.filesDir, "device_photo.png")

    private fun cacheDir(context: Context) = File(context.filesDir, "device_photos").apply { mkdirs() }

    private fun cacheFile(context: Context, deviceId: String): File {
        val safe = deviceId.replace(Regex("[^A-Za-z0-9_.-]"), "_")
        return File(cacheDir(context), "$safe.jpg")
    }

    fun saveOwn(context: Context, bitmap: Bitmap) {
        val square = Bitmap.createScaledBitmap(bitmap, STORE_SIZE, STORE_SIZE, true)
        ownFile(context).outputStream().use { square.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    fun loadOwn(context: Context): Bitmap? = decodeFile(ownFile(context))

    fun hasOwn(context: Context): Boolean = ownFile(context).exists()

    /** The base64 copy that goes in the invite, or null when this device has no picture. */
    fun ownPayload(context: Context): String? {
        val bitmap = loadOwn(context) ?: return null
        val small = Bitmap.createScaledBitmap(bitmap, SEND_SIZE, SEND_SIZE, true)
        val bytes = ByteArrayOutputStream()
        small.compress(Bitmap.CompressFormat.JPEG, 80, bytes)
        return Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP)
    }

    fun cacheRemote(context: Context, deviceId: String, payload: String) {
        if (payload.isEmpty()) return
        runCatching {
            val bytes = Base64.decode(payload, Base64.DEFAULT)
            if (bytes.isNotEmpty()) cacheFile(context, deviceId).writeBytes(bytes)
        }
    }

    fun loadCached(context: Context, deviceId: String): Bitmap? = decodeFile(cacheFile(context, deviceId))

    fun cachedPath(context: Context, deviceId: String): String? =
        cacheFile(context, deviceId).takeIf { it.exists() }?.absolutePath

    /** Reads a picture from the phone's gallery, scaled down before it is decoded. */
    fun loadFrom(context: Context, uri: Uri, maxSide: Int = 1600): Bitmap? = runCatching {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
        var sample = 1
        while (bounds.outWidth / sample > maxSide || bounds.outHeight / sample > maxSide) sample *= 2
        val options = BitmapFactory.Options().apply { inSampleSize = sample }
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
    }.getOrNull()

    private fun decodeFile(file: File): Bitmap? =
        if (!file.exists()) null else BitmapFactory.decodeFile(file.absolutePath)
}
