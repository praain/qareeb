package com.qareeb.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.qareeb.app.data.Accent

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

private val BaseDark = darkColorScheme(
    secondary = Color(0xFFB1CCC4),
    onSecondary = Color(0xFF1C3530),
    secondaryContainer = Color(0xFF324B45),
    onSecondaryContainer = Color(0xFFCDE8DF),
    background = Color(0xFF0F1513),
    onBackground = Color(0xFFE1E3E0),
    surface = Color(0xFF151C1A),
    onSurface = Color(0xFFE1E3E0),
    surfaceVariant = Color(0xFF3F4946),
    onSurfaceVariant = Color(0xFFBFC9C5),
    outline = Color(0xFF899390),
    error = Color(0xFFF2B8B5)
)

private fun accentColors(accent: Accent, dark: Boolean): Triple<Color, Color, Color> = when (accent) {
    Accent.Teal -> if (dark) {
        Triple(Color(0xFF6FD3BC), Color(0xFF005046), Color(0xFF8BF0D8))
    } else {
        Triple(Color(0xFF0B6B5B), Color(0xFFC8E8DF), Color(0xFF00201A))
    }

    Accent.Indigo -> if (dark) {
        Triple(Color(0xFFAFC6FF), Color(0xFF1B3A78), Color(0xFFD9E2FF))
    } else {
        Triple(Color(0xFF2C4B8F), Color(0xFFD9E2FF), Color(0xFF001A42))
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

fun schemeFor(accent: Accent, dark: Boolean): ColorScheme {
    val (primary, container, onContainer) = accentColors(accent, dark)
    val base = if (dark) BaseDark else BaseLight
    return base.copy(
        primary = primary,
        onPrimary = if (dark) Color(0xFF00382F) else Color(0xFFFFFFFF),
        primaryContainer = container,
        onPrimaryContainer = onContainer
    )
}

@Composable
fun QareebTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    accent: Accent = Accent.Teal,
    content: @Composable () -> Unit
) {
    MaterialTheme(
        colorScheme = schemeFor(accent, darkTheme),
        content = content
    )
}
