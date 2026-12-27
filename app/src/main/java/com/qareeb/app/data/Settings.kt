package com.qareeb.app.data

import android.content.Context

enum class ThemeMode { System, Light, Dark, Space, Snow }

/** Which photograph stands behind the snow theme. Both are shipped; the owner picks in Settings. */
enum class WinterScene { Forest, Sunset }

/** The ring tones shipped in the app; the owner picks one and it is remembered. */
enum class Ringtone { One, Two, Three }

enum class Accent { Teal, Blue, Purple, Amber, Rose }

data class AppSettings(
    val mode: ThemeMode = ThemeMode.System,
    val accent: Accent = Accent.Teal,
    val winterScene: WinterScene = WinterScene.Forest,
    val notificationsEnabled: Boolean = true,
    val notificationSound: Boolean = true,
    val notificationVibration: Boolean = true,
    val autoAcceptFiles: Boolean = true,
    val maxFileSizeMb: Int = 200,
    val showNameToDevices: Boolean = true,
    val ftpEnabled: Boolean = true,
    val adminMode: Boolean = true,
    /** Off by default: a delete over FTP has no undo, so the owner turns it on deliberately. */
    val ftpAllowDelete: Boolean = false,
    /**
     * Whether conversations are kept on the phone. On by default. Off means nothing is written to
     * disk and whatever was written before is removed, so closing the app closes the conversation.
     */
    val saveHistory: Boolean = true,
    val ringtone: Ringtone = Ringtone.Three
) {
    val maxFileSizeBytes: Long get() = maxFileSizeMb.toLong() * 1024L * 1024L
}

/** Every setting is stored on this phone and survives a restart. */
class SettingsStore(context: Context) {
    private val prefs = context.getSharedPreferences("qareeb_settings", Context.MODE_PRIVATE)

    fun load(): AppSettings {
        val defaults = AppSettings()
        // The owner wants the FTP server and admin mode on from the first install. A phone that
        // already has settings from an older build gets them switched on once, here; after that the
        // switches are the user's again and this never runs.
        if (!prefs.getBoolean(KEY_FTP_ON_BY_DEFAULT, false)) {
            prefs.edit()
                .putBoolean(KEY_FTP, true)
                .putBoolean(KEY_ADMIN, true)
                .putBoolean(KEY_FTP_ON_BY_DEFAULT, true)
                .apply()
        }
        return AppSettings(
            mode = readEnum(KEY_MODE, defaults.mode),
            accent = readEnum(KEY_ACCENT, defaults.accent),
            winterScene = readEnum(KEY_WINTER_SCENE, defaults.winterScene),
            notificationsEnabled = prefs.getBoolean(KEY_NOTIFICATIONS, defaults.notificationsEnabled),
            notificationSound = prefs.getBoolean(KEY_SOUND, defaults.notificationSound),
            notificationVibration = prefs.getBoolean(KEY_VIBRATION, defaults.notificationVibration),
            autoAcceptFiles = prefs.getBoolean(KEY_AUTO_ACCEPT, defaults.autoAcceptFiles),
            maxFileSizeMb = prefs.getInt(KEY_MAX_SIZE, defaults.maxFileSizeMb),
            showNameToDevices = prefs.getBoolean(KEY_SHOW_NAME, defaults.showNameToDevices),
            ftpEnabled = prefs.getBoolean(KEY_FTP, defaults.ftpEnabled),
            adminMode = prefs.getBoolean(KEY_ADMIN, defaults.adminMode),
            ftpAllowDelete = prefs.getBoolean(KEY_FTP_DELETE, defaults.ftpAllowDelete),
            saveHistory = prefs.getBoolean(KEY_SAVE_HISTORY, defaults.saveHistory),
            ringtone = readEnum(KEY_RINGTONE, defaults.ringtone)
        )
    }

    fun save(settings: AppSettings) {
        prefs.edit()
            .putString(KEY_MODE, settings.mode.name)
            .putString(KEY_ACCENT, settings.accent.name)
            .putString(KEY_WINTER_SCENE, settings.winterScene.name)
            .putBoolean(KEY_NOTIFICATIONS, settings.notificationsEnabled)
            .putBoolean(KEY_SOUND, settings.notificationSound)
            .putBoolean(KEY_VIBRATION, settings.notificationVibration)
            .putBoolean(KEY_AUTO_ACCEPT, settings.autoAcceptFiles)
            .putInt(KEY_MAX_SIZE, settings.maxFileSizeMb)
            .putBoolean(KEY_SHOW_NAME, settings.showNameToDevices)
            .putBoolean(KEY_FTP, settings.ftpEnabled)
            .putBoolean(KEY_ADMIN, settings.adminMode)
            .putBoolean(KEY_FTP_DELETE, settings.ftpAllowDelete)
            .putBoolean(KEY_SAVE_HISTORY, settings.saveHistory)
            .putString(KEY_RINGTONE, settings.ringtone.name)
            .apply()
    }

    /** The PIN the computer must send to use the FTP server. Made once, then kept. */
    val ftpPin: String
        get() {
            val existing = prefs.getString(KEY_FTP_PIN, null)
            if (existing != null) return existing
            val pin = (1000..9999).random().toString()
            prefs.edit().putString(KEY_FTP_PIN, pin).apply()
            return pin
        }

    private inline fun <reified T : Enum<T>> readEnum(key: String, fallback: T): T {
        val stored = prefs.getString(key, null) ?: return fallback
        return runCatching { enumValueOf<T>(stored) }.getOrDefault(fallback)
    }

    private companion object {
        const val KEY_MODE = "theme_mode"
        const val KEY_ACCENT = "accent"
        const val KEY_WINTER_SCENE = "winter_scene"
        const val KEY_NOTIFICATIONS = "notifications_enabled"
        const val KEY_SOUND = "notification_sound"
        const val KEY_VIBRATION = "notification_vibration"
        const val KEY_AUTO_ACCEPT = "auto_accept_files"
        const val KEY_MAX_SIZE = "max_file_size_mb"
        const val KEY_SHOW_NAME = "show_name"
        const val KEY_FTP = "ftp_enabled"
        const val KEY_FTP_PIN = "ftp_pin"
        const val KEY_FTP_ON_BY_DEFAULT = "ftp_on_by_default"
        const val KEY_ADMIN = "admin_mode"
        const val KEY_FTP_DELETE = "ftp_allow_delete"
        const val KEY_SAVE_HISTORY = "save_history"
        const val KEY_RINGTONE = "ringtone"
    }
}
