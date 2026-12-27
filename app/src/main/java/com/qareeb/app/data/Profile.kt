package com.qareeb.app.data

import android.content.Context
import java.util.UUID

data class Profile(
    val name: String,
    val photoPath: String?
)

/** One message or transfer shown in a chat. */
data class ChatItem(
    val id: String,
    val mine: Boolean,
    val ts: Long,
    val text: String? = null,
    val fileName: String? = null,
    val filePath: String? = null,
    val mime: String? = null,
    val size: Long = 0L,
    val progress: Float? = null,
    val failed: Boolean = false,
    val pending: Boolean = false,
    /** Why a message did not leave the phone, when it did not. Runtime state, not history. */
    val error: String? = null
)

/** Stores the profile and the stable device id that other phones see in their device list. */
class ProfileStore(context: Context) {
    private val prefs = context.getSharedPreferences("qareeb", Context.MODE_PRIVATE)

    val deviceId: String
        get() {
            val existing = prefs.getString(KEY_DEVICE_ID, null)
            if (existing != null) return existing
            val generated = "QRB-" + UUID.randomUUID().toString().replace("-", "").take(8).uppercase()
            prefs.edit().putString(KEY_DEVICE_ID, generated).apply()
            return generated
        }

    fun load(): Profile? {
        val name = prefs.getString(KEY_NAME, null) ?: return null
        return Profile(name, prefs.getString(KEY_PHOTO, null))
    }

    fun save(profile: Profile) {
        prefs.edit()
            .putString(KEY_NAME, profile.name)
            .putString(KEY_PHOTO, profile.photoPath)
            .apply()
    }

    private companion object {
        const val KEY_DEVICE_ID = "device_id"
        const val KEY_NAME = "name"
        const val KEY_PHOTO = "photo"
    }
}
