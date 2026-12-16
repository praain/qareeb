package com.qareeb.app.ui

import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke

/**
 * A Wi-Fi fan that fills in with the real signal strength: one arc when the signal is weak, all
 * three when it is strong, and the colour follows the same green / amber / red the phone's own
 * status bar uses.
 */
@Composable
fun WifiSignalIcon(level: Int, modifier: Modifier = Modifier) {
    val colour = when {
        level >= 3 -> OnlineGreen
        level == 2 -> Color(0xFFFFC24B)
        level == 1 -> Color(0xFFFF5D5D)
        else -> Color.White.copy(alpha = 0.45f)
    }
    val dim = Color.White.copy(alpha = 0.18f)
    val lit = when {
        level >= 4 -> 3
        level == 3 -> 3
        level == 2 -> 2
        level == 1 -> 1
        else -> 0
    }

    Canvas(modifier = modifier) {
        val w = size.width
        val cx = w / 2f
        val bottom = size.height * 0.94f
        drawCircle(color = if (level > 0) colour else dim, radius = w * 0.075f, center = Offset(cx, bottom))
        val radii = listOf(w * 0.27f, w * 0.44f, w * 0.61f)
        radii.forEachIndexed { index, radius ->
            drawArc(
                color = if (index < lit) colour else dim,
                startAngle = 215f,
                sweepAngle = 110f,
                useCenter = false,
                topLeft = Offset(cx - radius, bottom - radius),
                size = Size(radius * 2f, radius * 2f),
                style = Stroke(width = w * 0.11f, cap = StrokeCap.Round)
            )
        }
    }
}
