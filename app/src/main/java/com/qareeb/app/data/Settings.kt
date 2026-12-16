package com.qareeb.app.data

import android.content.Context

enum class ThemeMode { System, Light, Dark, Space }

enum class Accent { Teal, Blue, Purple, Amber, Rose }

data class AppSettings(
    val mode: ThemeMode = ThemeMode.System,
    val accent: Accent = Accent.Teal
)

class SettingsStore(context: Context) {
    private val prefs = context.getSharedPreferences("qareeb_settings", Context.MODE_PRIVATE)

    fun load(): AppSettings {
        val mode = runCatching {
            ThemeMode.valueOf(prefs.getString(KEY_MODE, ThemeMode.System.name) ?: ThemeMode.System.name)
        }.getOrDefault(ThemeMode.System)
        val accent = runCatching {
            Accent.valueOf(prefs.getString(KEY_ACCENT, Accent.Teal.name) ?: Accent.Teal.name)
        }.getOrDefault(Accent.Teal)
        return AppSettings(mode, accent)
    }

    fun save(settings: AppSettings) {
        prefs.edit()
            .putString(KEY_MODE, settings.mode.name)
            .putString(KEY_ACCENT, settings.accent.name)
            .apply()
    }

    private companion object {
        const val KEY_MODE = "theme_mode"
        const val KEY_ACCENT = "accent"
    }
}
