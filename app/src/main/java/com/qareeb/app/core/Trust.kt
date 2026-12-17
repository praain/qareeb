package com.qareeb.app.core

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.security.SecureRandom

/**
 * A device the owner approved once, so it can list and pull files without asking again.
 *
 * The token is the real permission: the device id alone is just a name any app could claim, but
 * only the device that received the token can present it. Revoking the entry kills the token.
 */
data class TrustedDevice(
    val deviceId: String,
    val name: String,
    val token: String,
    val addedAt: Long
) {
    /** A short, stable code the owner can compare with what the other device shows. */
    val fingerprint: String get() = fingerprintOf(deviceId)
}

/** Eight hex characters of the SHA-256 of a device id, in pairs: 3F9A-C21D. */
fun fingerprintOf(deviceId: String): String {
    val digest = MessageDigest.getInstance("SHA-256")
        .digest(deviceId.toByteArray(Charsets.UTF_8))
    val hex = digest.take(4).joinToString("") { "%02X".format(it) }
    return hex.substring(0, 4) + "-" + hex.substring(4, 8)
}

/** Trusted devices, kept on this phone and never sent anywhere except the device they name. */
class TrustStore(context: Context) {

    private val prefs = context.getSharedPreferences("qareeb_trust", Context.MODE_PRIVATE)
    private val random = SecureRandom()

    fun all(): List<TrustedDevice> {
        val raw = prefs.getString(KEY_LIST, null) ?: return emptyList()
        return try {
            val array = JSONArray(raw)
            (0 until array.length()).mapNotNull { index ->
                val item = array.optJSONObject(index) ?: return@mapNotNull null
                val id = item.optString("id")
                val token = item.optString("token")
                if (id.isEmpty() || token.isEmpty()) return@mapNotNull null
                TrustedDevice(
                    deviceId = id,
                    name = item.optString("name", id),
                    token = token,
                    addedAt = item.optLong("addedAt", 0L)
                )
            }
        } catch (e: Exception) {
            emptyList()
        }
    }

    /** Adds the device, or replaces its token if it was already trusted. */
    fun add(deviceId: String, name: String): TrustedDevice {
        val token = newToken()
        val entry = TrustedDevice(deviceId, name.ifBlank { deviceId }, token, System.currentTimeMillis())
        save(all().filterNot { it.deviceId == deviceId } + entry)
        return entry
    }

    fun remove(deviceId: String) {
        save(all().filterNot { it.deviceId == deviceId })
    }

    fun isTrusted(deviceId: String, token: String): Boolean {
        if (token.isEmpty()) return false
        val entry = all().firstOrNull { it.deviceId == deviceId } ?: return false
        return constantTimeEquals(entry.token, token)
    }

    private fun save(devices: List<TrustedDevice>) {
        val array = JSONArray()
        devices.forEach { device ->
            array.put(
                JSONObject()
                    .put("id", device.deviceId)
                    .put("name", device.name)
                    .put("token", device.token)
                    .put("addedAt", device.addedAt)
            )
        }
        prefs.edit().putString(KEY_LIST, array.toString()).apply()
    }

    private fun newToken(): String {
        val bytes = ByteArray(16)
        random.nextBytes(bytes)
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private fun constantTimeEquals(a: String, b: String): Boolean {
        if (a.length != b.length) return false
        var diff = 0
        for (i in a.indices) diff = diff or (a[i].code xor b[i].code)
        return diff == 0
    }

    private companion object {
        const val KEY_LIST = "trusted_devices"
    }
}
