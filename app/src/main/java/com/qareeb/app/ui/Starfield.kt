package com.qareeb.app.ui

import android.graphics.Paint
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameMillis
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import kotlin.math.sin
import kotlin.random.Random

/** How many stars the sky holds. Modest on purpose: every one is a draw call per frame. */
private const val STAR_COUNT = 110
private const val BRIGHT_COUNT = 9

/** Seconds for a star to cross the whole screen. Slow enough to read as drift, not as motion. */
private const val DRIFT_SECONDS = 90f

/** One twinkle cycle, in seconds, spread over this range so the sky never pulses in unison. */
private const val TWINKLE_MIN = 4.5f
private const val TWINKLE_MAX = 11f

private val SKY = Brush.verticalGradient(
    listOf(Color(0xFF03050A), Color(0xFF060A12), Color(0xFF020306))
)

/**
 * The star positions, as plain float arrays.
 *
 * Arrays rather than a list of objects because the draw loop reads them every frame: no iterator,
 * no boxing, no per-frame allocation.
 */
private class Stars {
    val count = STAR_COUNT
    val x = FloatArray(STAR_COUNT)
    val y = FloatArray(STAR_COUNT)
    val radius = FloatArray(STAR_COUNT)
    val base = FloatArray(STAR_COUNT)
    val phase = FloatArray(STAR_COUNT)
    val speed = FloatArray(STAR_COUNT)

    val brightX = FloatArray(BRIGHT_COUNT)
    val brightY = FloatArray(BRIGHT_COUNT)
    val brightPhase = FloatArray(BRIGHT_COUNT)
}

private fun buildStars(): Stars {
    val stars = Stars()
    val random = Random(7)
    var i = 0
    while (i < stars.count) {
        stars.x[i] = random.nextFloat()
        stars.y[i] = random.nextFloat()
        stars.radius[i] = 0.6f + random.nextFloat() * 1.5f
        stars.base[i] = 0.35f + random.nextFloat() * 0.65f
        stars.phase[i] = random.nextFloat() * 6.28f
        val period = TWINKLE_MIN + random.nextFloat() * (TWINKLE_MAX - TWINKLE_MIN)
        stars.speed[i] = (2.0 * Math.PI / period).toFloat()
        i++
    }
    i = 0
    while (i < BRIGHT_COUNT) {
        stars.brightX[i] = random.nextFloat()
        stars.brightY[i] = random.nextFloat()
        stars.brightPhase[i] = random.nextFloat() * 6.28f
        i++
    }
    return stars
}

/**
 * The night sky behind the app: a deep gradient with stars that drift and twinkle.
 *
 * The animation never recomposes anything. One float holds the elapsed time and it is read inside
 * the draw lambda only, so a frame invalidates drawing and nothing else: no recomposition, no
 * re-measure, no new gradient brush, no new shader. The old version read its two animation values
 * during composition, so every frame rebuilt this composable and its gradient over the whole
 * screen, which is what made navigation feel heavy.
 *
 * It also stops: [animate] is false during a call, and a lifecycle observer stops the frame loop
 * while the app is not in front, so nothing keeps the device redrawing a screen nobody sees.
 */
@Composable
fun StarfieldBackground(modifier: Modifier = Modifier, animate: Boolean = true) {
    val stars = remember { buildStars() }
    val paint = remember { Paint(Paint.ANTI_ALIAS_FLAG) }
    val clock = remember { mutableFloatStateOf(0f) }

    val owner = LocalLifecycleOwner.current
    var visible by remember { mutableStateOf(true) }
    DisposableEffect(owner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> visible = true
                Lifecycle.Event.ON_STOP -> visible = false
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer) }
    }

    val running = animate && visible
    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        var origin = -1L
        while (true) {
            withFrameMillis { now ->
                // Continue from where it stopped instead of jumping back to the start.
                if (origin < 0L) origin = now - (clock.floatValue * 1000f).toLong()
                clock.floatValue = (now - origin) / 1000f
            }
        }
    }

    Box(
        modifier = modifier
            .fillMaxSize()
            .clipToBounds()
            .background(SKY)
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            // The only animated read, and it happens in the draw phase.
            val seconds = clock.floatValue
            val width = size.width
            val height = size.height
            val drift = (seconds / DRIFT_SECONDS) % 1f
            val canvas = drawContext.canvas.nativeCanvas

            var i = 0
            while (i < stars.count) {
                val twinkle = sin(seconds * stars.speed[i] + stars.phase[i]) * 0.5f + 0.5f
                val alpha = ((0.15f + twinkle * 0.7f) * stars.base[i]).coerceIn(0.05f, 0.85f)
                var y = stars.y[i] + drift
                if (y >= 1f) y -= 1f
                paint.color = ((alpha * 255f).toInt().coerceIn(0, 255) shl 24) or 0x00EBF2FF
                canvas.drawCircle(stars.x[i] * width, y * height, stars.radius[i], paint)
                i++
            }

            i = 0
            while (i < BRIGHT_COUNT) {
                val twinkle = sin(seconds * 0.7f + stars.brightPhase[i]) * 0.5f + 0.5f
                var y = stars.brightY[i] + drift
                if (y >= 1f) y -= 1f
                val cx = stars.brightX[i] * width
                val cy = y * height
                // A soft halo first, then the core, so the bright ones have depth.
                paint.color = ((40f + twinkle * 35f).toInt().coerceIn(0, 255) shl 24) or 0x00C8E6FF
                canvas.drawCircle(cx, cy, 4.5f, paint)
                paint.color = ((200f + twinkle * 55f).toInt().coerceIn(0, 255) shl 24) or 0x00FFFFFF
                canvas.drawCircle(cx, cy, 2.1f, paint)
                i++
            }
        }
    }
}
