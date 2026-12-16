package com.qareeb.app.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import kotlin.math.PI
import kotlin.math.sin
import kotlin.random.Random

private data class Star(val x: Float, val y: Float, val radius: Float, val brightness: Float, val phase: Float)

/** The night sky behind the app: a deep black gradient with slowly twinkling stars. */
@Composable
fun StarfieldBackground(modifier: Modifier = Modifier, starCount: Int = 120) {
    val stars = remember(starCount) {
        val random = Random(7)
        List(starCount) {
            Star(
                x = random.nextFloat(),
                y = random.nextFloat(),
                radius = 0.6f + random.nextFloat() * 1.5f,
                brightness = 0.35f + random.nextFloat() * 0.65f,
                phase = random.nextFloat() * 6.28f
            )
        }
    }

    val transition = rememberInfiniteTransition(label = "stars")
    // A slow drift, so the sky moves rather than sitting still.
    val drift by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 70_000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "drift"
    )
    val phase by transition.animateFloat(
        initialValue = 0f,
        targetValue = (2 * PI).toFloat(),
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 9000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "twinkle"
    )

    Box(
        modifier = modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(Color(0xFF03050A), Color(0xFF060A12), Color(0xFF020306))
                )
            )
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            stars.forEach { star ->
                val twinkle = (sin(phase + star.phase) * 0.5f + 0.5f)
                val alpha = (0.15f + twinkle * 0.7f) * star.brightness
                val y = (star.y + drift) % 1f
                drawCircle(
                    color = Color.White.copy(alpha = alpha.coerceIn(0.05f, 0.85f)),
                    radius = star.radius,
                    center = Offset(star.x * size.width, y * size.height)
                )
            }
        }
    }
}
