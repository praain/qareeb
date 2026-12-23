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
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.sin
import kotlin.random.Random

/**
 * Two kinds of snow, falling together: small six-armed flakes, and plain dots.
 *
 * The dots carry the weather, the flakes carry the charm. A sky of nothing but flakes reads as a
 * pattern; a sky of nothing but dots reads as rain. Mixing them is what makes it look like snow.
 */
private const val FLAKE_COUNT = 46
private const val DOT_COUNT = 120

/**
 * Seconds for one piece to cross the whole screen.
 *
 * This is the number that decides the feel. Ten seconds reads as rain, twenty as a light indoor
 * snow globe, forty as dust. The range is wide on purpose: nothing lands in step with anything else.
 */
private const val FALL_MIN_SECONDS = 20f
private const val FALL_MAX_SECONDS = 44f

/** One side-to-side sway, in seconds. Slow, and different per piece, or the snow looks combed. */
private const val SWAY_MIN_SECONDS = 7f
private const val SWAY_MAX_SECONDS = 17f

/** A flake turns on its own axis slowly: one full turn takes this long, at most. */
private const val SPIN_MIN_SECONDS = 26f
private const val SPIN_MAX_SECONDS = 70f

private val SNOW_SKY = Brush.verticalGradient(
    0f to Color(0xFF123A72),
    0.45f to Color(0xFF0C2A57),
    1f to Color(0xFF061426)
)

/** The colour the status bar takes behind the snow. */
val SNOW_SKY_TOP = Color(0xFF123A72)

private const val SNOW_INK = 0x00F4F8FF

/**
 * Piece state in plain float arrays: the draw loop reads them every frame, so no iterator, no
 * boxing, no allocation per frame.
 */
private class Snow {
    val x = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val y = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val radius = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val alpha = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val sway = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val swayPhase = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val swaySpeed = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val fall = FloatArray(FLAKE_COUNT + DOT_COUNT)
    val spin = FloatArray(FLAKE_COUNT)
    val spinPhase = FloatArray(FLAKE_COUNT)
}

private fun buildSnow(): Snow {
    val s = Snow()
    val random = Random(23)
    var i = 0
    while (i < FLAKE_COUNT) {
        s.x[i] = random.nextFloat()
        s.y[i] = random.nextFloat()
        // Small on purpose: a flake is a mark on the screen, not an illustration. Stored as a
        // fraction of the screen width, so it is the same physical size on any phone.
        s.radius[i] = 0.0083f + random.nextFloat() * 0.0046f
        s.alpha[i] = 0.5f + random.nextFloat() * 0.42f
        s.sway[i] = 0.005f + random.nextFloat() * 0.018f
        s.swayPhase[i] = random.nextFloat() * 6.28f
        val swayPeriod = SWAY_MIN_SECONDS + random.nextFloat() * (SWAY_MAX_SECONDS - SWAY_MIN_SECONDS)
        s.swaySpeed[i] = (2.0 * Math.PI / swayPeriod).toFloat()
        s.fall[i] = FALL_MIN_SECONDS + random.nextFloat() * (FALL_MAX_SECONDS - FALL_MIN_SECONDS)
        s.spin[i] = (2.0 * Math.PI / (SPIN_MIN_SECONDS + random.nextFloat() *
            (SPIN_MAX_SECONDS - SPIN_MIN_SECONDS))).toFloat()
        s.spinPhase[i] = random.nextFloat() * 6.28f
        i++
    }
    while (i < FLAKE_COUNT + DOT_COUNT) {
        s.x[i] = random.nextFloat()
        s.y[i] = random.nextFloat()
        s.radius[i] = 0.00083f + random.nextFloat() * 0.0014f
        s.alpha[i] = 0.3f + random.nextFloat() * 0.5f
        s.sway[i] = 0.003f + random.nextFloat() * 0.012f
        s.swayPhase[i] = random.nextFloat() * 6.28f
        val swayPeriod = SWAY_MIN_SECONDS + random.nextFloat() * (SWAY_MAX_SECONDS - SWAY_MIN_SECONDS)
        s.swaySpeed[i] = (2.0 * Math.PI / swayPeriod).toFloat()
        s.fall[i] = FALL_MIN_SECONDS + random.nextFloat() * (FALL_MAX_SECONDS - FALL_MIN_SECONDS)
        i++
    }
    return s
}

/**
 * Slow snow over a blue night: small six-armed flakes mixed with plain dots.
 *
 * Built the same way as [StarfieldBackground], for the same reasons. One float holds the elapsed
 * time and it is read inside the draw lambda only, so a frame invalidates drawing and nothing else:
 * no recomposition, no new brush, no allocation per frame. One flake's fifteen segments go out in a
 * single drawLines call from one reused array, and each dot is one drawCircle, so the cost per frame
 * stays flat whatever the screen is doing.
 *
 * The clock is remembered here, and this composable sits in the same place in the tree whatever
 * screen is showing, so moving between screens never restarts the fall: it carries on from where it
 * was. It also stops: [animate] is false during a call, and the lifecycle observer stops the frame
 * loop while the app is behind another one.
 */
@Composable
fun SnowfallBackground(modifier: Modifier = Modifier, animate: Boolean = true) {
    val snow = remember { buildSnow() }
    val dotPaint = remember { Paint(Paint.ANTI_ALIAS_FLAG) }
    val flakePaint = remember {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeCap = Paint.Cap.ROUND
            strokeWidth = 1.25f
        }
    }
    // Three arms through the middle, plus a pair of barbs on each half arm: fifteen segments per
    // flake, and room to spare.
    val segments = remember { FloatArray(16 * 4) }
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
                if (origin < 0L) origin = now - (clock.floatValue * 1000f).toLong()
                clock.floatValue = (now - origin) / 1000f
            }
        }
    }

    Box(
        modifier = modifier
            .fillMaxSize()
            .clipToBounds()
            .background(SNOW_SKY)
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val seconds = clock.floatValue
            val width = size.width
            val height = size.height
            val canvas = drawContext.canvas.nativeCanvas

            // Sizes are fractions of the width, so one phone shows the same snowfall as another.
            flakePaint.strokeWidth = (width * 0.0019f).coerceAtLeast(1.2f)

            // Dots first, so a flake is never buried under one.
            var i = FLAKE_COUNT
            while (i < FLAKE_COUNT + DOT_COUNT) {
                var y = snow.y[i] + seconds / snow.fall[i]
                y -= floor(y)
                val x = snow.x[i] + snow.sway[i] * sin(seconds * snow.swaySpeed[i] + snow.swayPhase[i])
                dotPaint.color = ((snow.alpha[i] * 255f).toInt().coerceIn(0, 255) shl 24) or SNOW_INK
                canvas.drawCircle(x * width, y * height, snow.radius[i] * width, dotPaint)
                i++
            }

            // Then the flakes. Each one is drawn on its own so it keeps its own brightness; the
            // arms of a single flake still go out in one call.
            i = 0
            while (i < FLAKE_COUNT) {
                var y = snow.y[i] + seconds / snow.fall[i]
                y -= floor(y)
                val cx = (snow.x[i] + snow.sway[i] * sin(seconds * snow.swaySpeed[i] + snow.swayPhase[i])) * width
                val cy = y * height
                val r = snow.radius[i] * width
                val spin = seconds * snow.spin[i] + snow.spinPhase[i]
                var at = 0
                var arm = 0
                while (arm < 3) {
                    val a = spin + arm * (Math.PI / 3.0)
                    val dx = (cos(a) * r).toFloat()
                    val dy = (sin(a) * r).toFloat()
                    segments[at++] = cx - dx
                    segments[at++] = cy - dy
                    segments[at++] = cx + dx
                    segments[at++] = cy + dy
                    arm++
                }
                // Barbs: two per half arm, near the tip, which is what makes it read as a flake.
                arm = 0
                while (arm < 6) {
                    val a = spin + arm * (Math.PI / 3.0)
                    val tipX = cx + (cos(a) * r * 0.62f).toFloat()
                    val tipY = cy + (sin(a) * r * 0.62f).toFloat()
                    val barb = r * 0.42f
                    var side = -1
                    while (side <= 1) {
                        if (side != 0) {
                            val b = a + side * 0.9
                            segments[at++] = tipX
                            segments[at++] = tipY
                            segments[at++] = tipX + (cos(b) * barb).toFloat()
                            segments[at++] = tipY + (sin(b) * barb).toFloat()
                        }
                        side += 2
                    }
                    arm++
                }
                flakePaint.color = ((snow.alpha[i] * 255f).toInt().coerceIn(0, 255) shl 24) or SNOW_INK
                canvas.drawLines(segments, 0, at, flakePaint)
                i++
            }
        }
    }
}
