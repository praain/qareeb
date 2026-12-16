package com.qareeb.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.qareeb.app.data.Accent
import com.qareeb.app.data.ThemeMode

private val BaseLight = lightColorScheme(
    secondary = Color(0xFF4A635C),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFCDE8DF),
    onSecondaryContainer = Color(0xFF06201A),
    background = Color(0xFFFAF9F6),
    onBackground = Color(0xFF1A1C1B),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF1A1C1B),
    surfaceVariant = Color(0xFFEFEDE7),
    onSurfaceVariant = Color(0xFF4A4F4D),
    outline = Color(0xFFC9C6BE),
    error = Color(0xFFB3261E)
)

/** True black, for OLED screens: surfaces stay black so unlit pixels stay off. */
private val BaseDark = darkColorScheme(
    secondary = Color(0xFFB1CCC4),
    onSecondary = Color(0xFF1C3530),
    secondaryContainer = Color(0xFF12312B),
    onSecondaryContainer = Color(0xFFCDE8DF),
    background = Color(0xFF000000),
    onBackground = Color(0xFFEDEDED),
    surface = Color(0xFF000000),
    onSurface = Color(0xFFEDEDED),
    surfaceVariant = Color(0xFF141414),
    onSurfaceVariant = Color(0xFFB5B5B5),
    outline = Color(0xFF3A3A3A),
    error = Color(0xFFF2B8B5)
)

/** Deep navy-black theme with cool, dimmed surfaces. */
private val BaseSpace = darkColorScheme(
    secondary = Color(0xFFA8BEE0),
    onSecondary = Color(0xFF101B2E),
    secondaryContainer = Color(0xFF1B2740),
    onSecondaryContainer = Color(0xFFD5E2FA),
    background = Color(0xFF060A14),
    onBackground = Color(0xFFE4EAF6),
    surface = Color(0xFF0D1526),
    onSurface = Color(0xFFE4EAF6),
    surfaceVariant = Color(0xFF1A2438),
    onSurfaceVariant = Color(0xFFAEBBD1),
    outline = Color(0xFF2C3A54),
    error = Color(0xFFFFB4AB)
)

private fun accentColors(accent: Accent, mode: ThemeMode): Triple<Color, Color, Color> {
    val dark = mode == ThemeMode.Dark || mode == ThemeMode.Space
    return when (accent) {
        Accent.Teal -> if (dark) {
            Triple(Color(0xFF6FD3BC), Color(0xFF005046), Color(0xFF8BF0D8))
        } else {
            Triple(Color(0xFF0B6B5B), Color(0xFFC8E8DF), Color(0xFF00201A))
        }

        Accent.Blue -> if (dark) {
            Triple(Color(0xFF8FC2FF), Color(0xFF0B3A6B), Color(0xFFD3E4FF))
        } else {
            Triple(Color(0xFF1B5E9E), Color(0xFFD3E4FF), Color(0xFF001C38))
        }

        Accent.Purple -> if (dark) {
            Triple(Color(0xFFCDB6FF), Color(0xFF3B2168), Color(0xFFEADCFF))
        } else {
            Triple(Color(0xFF6236A8), Color(0xFFEADCFF), Color(0xFF22005D))
        }

        Accent.Amber -> if (dark) {
            Triple(Color(0xFFF2C069), Color(0xFF5C4200), Color(0xFFFFDFA0))
        } else {
            Triple(Color(0xFF8A5A00), Color(0xFFFFDFA0), Color(0xFF2B1B00))
        }

        Accent.Rose -> if (dark) {
            Triple(Color(0xFFFFB1C4), Color(0xFF6E243A), Color(0xFFFFD9E1))
        } else {
            Triple(Color(0xFF8C2F49), Color(0xFFFFD9E1), Color(0xFF3A0418))
        }
    }
}

fun schemeFor(accent: Accent, mode: ThemeMode): ColorScheme {
    val dark = mode == ThemeMode.Dark || mode == ThemeMode.Space
    val (primary, container, onContainer) = accentColors(accent, mode)
    val base = when (mode) {
        ThemeMode.Space -> BaseSpace
        ThemeMode.Dark -> BaseDark
        ThemeMode.Light -> BaseLight
        ThemeMode.System -> BaseLight
    }
    return base.copy(
        primary = primary,
        onPrimary = if (dark) Color(0xFF00140F) else Color(0xFFFFFFFF),
        primaryContainer = container,
        onPrimaryContainer = onContainer
    )
}

@Composable
fun QareebTheme(
    mode: ThemeMode = ThemeMode.System,
    accent: Accent = Accent.Teal,
    content: @Composable () -> Unit
) {
    val resolved = if (mode == ThemeMode.System) {
        if (isSystemInDarkTheme()) ThemeMode.Dark else ThemeMode.Light
    } else {
        mode
    }
    MaterialTheme(colorScheme = schemeFor(accent, resolved), content = content)
}
