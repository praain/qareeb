package com.qareeb.app.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import com.qareeb.app.data.ThemeMode
import com.qareeb.app.data.WinterScene

/**
 * The one background behind every screen.
 *
 * It lives above the screens and never moves in the tree, so the animation keeps its clock when a
 * screen is swapped: the snow does not restart when you open a chat, and neither do the stars.
 *
 * Which layer shows is decided by the theme and nothing else:
 * - [ThemeMode.Space] the drifting night sky
 * - [ThemeMode.Snow] the winter scene with the slow snowfall over it, showing whichever photograph
 *   the owner picked in Settings
 * - [ThemeMode.Light], and [ThemeMode.System] on a light phone: a quiet gradient
 * - [ThemeMode.Dark] true black, so unlit pixels on an OLED stay off
 */
@Composable
fun AppBackground(modifier: Modifier = Modifier, animate: Boolean = true) {
    when (LocalResolvedMode.current) {
        ThemeMode.Space -> StarfieldBackground(modifier = modifier, animate = animate)
        ThemeMode.Snow -> WinterSceneBackground(
            scene = LocalWinterScene.current,
            modifier = modifier,
            animate = animate
        )
        ThemeMode.Dark -> Box(modifier = modifier.fillMaxSize().background(Color.Black))
        else -> Box(
            modifier = modifier
                .fillMaxSize()
                .background(
                    Brush.verticalGradient(
                        listOf(
                            MaterialTheme.colorScheme.background,
                            lerp(
                                MaterialTheme.colorScheme.background,
                                MaterialTheme.colorScheme.primaryContainer,
                                0.35f
                            ),
                            MaterialTheme.colorScheme.background
                        )
                    )
                )
        )
    }
}

/** The colour the status and navigation bars take for the theme that is showing. */
@Composable
fun themeBarColor(): Color = when (LocalResolvedMode.current) {
    // The top of the winter photograph once the scrim is over it, per picture.
    ThemeMode.Snow -> when (LocalWinterScene.current) {
        WinterScene.Forest -> Color(0xFF1A1224)
        WinterScene.Sunset -> Color(0xFF131C2D)
    }
    ThemeMode.Space -> Color(0xFF03050A)
    ThemeMode.Dark -> Color.Black
    else -> MaterialTheme.colorScheme.background
}
