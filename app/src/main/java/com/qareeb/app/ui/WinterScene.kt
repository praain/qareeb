package com.qareeb.app.ui

import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Picture
import android.graphics.RadialGradient
import android.graphics.Shader
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import kotlin.math.sin

/**
 * The winter scene behind the snow theme: a low sun going down behind snowy hills and firs.
 *
 * Drawn, not shipped as a picture. There is no image asset in the app for this, which keeps the
 * download small and means the scene costs nothing to keep in the repository.
 *
 * The whole scene is static, so it is recorded once into a [Picture] and replayed every frame: the
 * recording is rebuilt only when the screen size changes. Nothing in it is allocated per frame, and
 * the only thing moving on top of it is the falling snow.
 *
 * Every position and size below is a fraction of the screen, never a pixel count, so the same scene
 * appears on a small phone and a large one.
 */

/** Where the sky meets the hills, as a fraction of the height. */
private const val HORIZON = 0.52f

private val SUN_COLOUR = 0xFFC99B6C.toInt()
private val TREE_DARK = 0xFF1E1830.toInt()
private val TREE_FAR = 0xFF4A3B57.toInt()
private val SNOW_COLD = 0xFFAFBCDE.toInt()
private val SNOW_WARM = 0xFFE8BC9C.toInt()

/** The colour the status bar takes behind the scene: the top of its sky. */
val WINTER_SKY_TOP = 0xFF120B22.toInt()

private fun mixColour(cold: Int, warm: Int, t: Float): Int {
    fun channel(shift: Int): Int {
        val a = (cold shr shift) and 0xFF
        val b = (warm shr shift) and 0xFF
        return (a + (b - a) * t).toInt().coerceIn(0, 255)
    }
    return (0xFF shl 24) or (channel(16) shl 16) or (channel(8) shl 8) or channel(0)
}

private class HillSpec(
    val top: Float,
    val amplitude: Float,
    val phase: Float,
    val colours: IntArray,
    val stops: FloatArray,
    val rim: Int
)

private val HILLS = arrayOf(
    HillSpec(
        0.505f, 0.012f, 0.5f,
        intArrayOf(0xFF7A5C7E.toInt(), 0xFF6C547A.toInt(), 0xFF544569.toInt()),
        floatArrayOf(0f, 0.30f, 1f),
        0xFF9A5E50.toInt()
    ),
    HillSpec(
        0.560f, 0.018f, 2.2f,
        intArrayOf(0xFF5C476C.toInt(), 0xFF4C3E60.toInt(), 0xFF3B3352.toInt()),
        floatArrayOf(0f, 0.35f, 1f),
        0xFF844E46.toInt()
    ),
    HillSpec(
        0.625f, 0.022f, 4.3f,
        intArrayOf(0xFF423557.toInt(), 0xFF372E4C.toInt(), 0xFF26223C.toInt()),
        floatArrayOf(0f, 0.40f, 1f),
        0xFF6B403E.toInt()
    )
)

/** x, base height, height, warmth, width factor. Warmth pushes the snow from cold blue to warm. */
private val FAR_TREES = arrayOf(
    floatArrayOf(0.06f, 0.545f, 0.045f, 0.15f, 0.46f),
    floatArrayOf(0.14f, 0.548f, 0.038f, 0.15f, 0.46f),
    floatArrayOf(0.24f, 0.543f, 0.050f, 0.20f, 0.46f),
    floatArrayOf(0.78f, 0.545f, 0.045f, 0.50f, 0.46f),
    floatArrayOf(0.88f, 0.548f, 0.050f, 0.60f, 0.46f),
    floatArrayOf(0.96f, 0.544f, 0.042f, 0.60f, 0.46f)
)

private val NEAR_TREES = arrayOf(
    floatArrayOf(0.09f, 0.640f, 0.085f, 0.20f, 0.40f),
    floatArrayOf(0.20f, 0.650f, 0.070f, 0.25f, 0.46f),
    floatArrayOf(0.31f, 0.660f, 0.100f, 0.40f, 0.36f),
    floatArrayOf(0.44f, 0.672f, 0.080f, 0.55f, 0.44f),
    floatArrayOf(0.57f, 0.680f, 0.115f, 0.60f, 0.38f),
    floatArrayOf(0.70f, 0.672f, 0.075f, 0.55f, 0.46f),
    floatArrayOf(0.83f, 0.662f, 0.105f, 0.50f, 0.40f),
    floatArrayOf(0.94f, 0.652f, 0.080f, 0.45f, 0.44f)
)

private fun treePath(cx: Float, baseY: Float, height: Float, widthFactor: Float, tiers: Int): Path {
    val path = Path()
    val width = height * widthFactor
    for (i in 0 until tiers) {
        val t0 = i.toFloat() / tiers
        val t1 = (i + 1).toFloat() / tiers
        val top = baseY - height + height * t0 * 0.76f
        val bottom = baseY - height + height * t1 * 0.94f
        val half = width * (0.30f + 0.70f * t1)
        path.moveTo(cx, top)
        path.lineTo(cx - half, bottom)
        path.lineTo(cx + half, bottom)
        path.close()
    }
    // trunk
    path.addRect(cx - height * 0.024f, baseY - height * 0.07f, cx + height * 0.024f, baseY, Path.Direction.CW)
    return path
}

private fun snowPath(cx: Float, baseY: Float, height: Float, widthFactor: Float, tiers: Int): Path {
    val path = Path()
    val width = height * widthFactor
    for (i in 0 until tiers) {
        val t1 = (i + 1).toFloat() / tiers
        val bottom = baseY - height + height * t1 * 0.94f
        val half = width * (0.30f + 0.70f * t1)
        val band = maxOf(1.6f, height * 0.013f)
        path.moveTo(cx - half * 0.88f, bottom)
        path.lineTo(cx + half * 0.88f, bottom)
        path.lineTo(cx + half * 0.58f, bottom - band)
        path.lineTo(cx - half * 0.58f, bottom - band)
        path.close()
    }
    return path
}

private fun hillPath(spec: HillSpec, width: Float, height: Float): Path {
    val path = Path()
    path.moveTo(0f, height)
    var i = 0
    val steps = 64
    while (i <= steps) {
        val t = i.toFloat() / steps
        val y = spec.top * height + spec.amplitude * height *
            (sin(t * 2.6f + spec.phase) * 0.62f + sin(t * 5.9f + spec.phase * 1.6f) * 0.38f)
        path.lineTo(width * t, y)
        i++
    }
    path.lineTo(width, height)
    path.close()
    return path
}

private fun groundPath(width: Float, height: Float): Path {
    val path = Path()
    path.moveTo(0f, height)
    var i = 0
    val steps = 64
    while (i <= steps) {
        val t = i.toFloat() / steps
        val y = 0.700f * height + 0.020f * height * sin(t * 3.4f + 1.1f) + 0.010f * height * sin(t * 7.7f)
        path.lineTo(width * t, y)
        i++
    }
    path.lineTo(width, height)
    path.close()
    return path
}

/** Records the whole scene once for this size. Called again only when the screen size changes. */
private fun recordScene(width: Float, height: Float): Picture {
    val picture = Picture()
    val canvas = picture.beginRecording(width.toInt(), height.toInt())
    val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    val horizon = HORIZON * height

    // Sky.
    paint.shader = LinearGradient(
        0f, 0f, 0f, horizon,
        intArrayOf(
            0xFF120B22.toInt(), 0xFF221334.toInt(), 0xFF3B1A45.toInt(), 0xFF5C244E.toInt(),
            0xFF86324E.toInt(), 0xFFAA4842.toInt(), 0xFFC45E37.toInt()
        ),
        floatArrayOf(0f, 0.20f, 0.38f, 0.55f, 0.70f, 0.86f, 1f),
        Shader.TileMode.CLAMP
    )
    canvas.drawRect(0f, 0f, width, horizon, paint)

    // The sun and its haze.
    val sunX = 0.655f * width
    val sunY = 0.487f * height
    val sunR = 0.042f * width
    paint.shader = RadialGradient(
        sunX, sunY, sunR * 6.5f,
        intArrayOf(0x40FF9A5A, 0x1AFF9A5A, 0x00FF9A5A),
        floatArrayOf(0f, 0.45f, 1f),
        Shader.TileMode.CLAMP
    )
    canvas.drawCircle(sunX, sunY, sunR * 6.5f, paint)
    paint.shader = null
    paint.color = SUN_COLOUR
    canvas.drawCircle(sunX, sunY, sunR, paint)

    // Hills, far to near.
    for (spec in HILLS) {
        val path = hillPath(spec, width, height)
        paint.shader = LinearGradient(
            0f, spec.top * height - spec.amplitude * height, 0f, height,
            spec.colours, spec.stops, Shader.TileMode.CLAMP
        )
        canvas.drawPath(path, paint)
        paint.shader = null
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = maxOf(2f, height * 0.0012f)
        paint.color = spec.rim
        canvas.drawPath(path, paint)
        paint.style = Paint.Style.FILL
    }

    // A band of haze where the light meets the hills.
    paint.shader = LinearGradient(
        0f, 0.470f * height, 0f, 0.535f * height,
        intArrayOf(0x09E8A88C, 0x00E8A88C), null, Shader.TileMode.CLAMP
    )
    canvas.drawRect(0f, 0.470f * height, width, 0.535f * height, paint)
    paint.shader = null

    // Trees: far ones hazy and small, near ones dark with snow on the branches.
    for (t in FAR_TREES) {
        val snow = mixColour(SNOW_COLD, SNOW_WARM, t[3])
        paint.color = TREE_FAR
        canvas.drawPath(treePath(t[0] * width, t[1] * height, t[2] * height, t[4], 3), paint)
        paint.color = snow
        canvas.drawPath(snowPath(t[0] * width, t[1] * height, t[2] * height, t[4], 3), paint)
    }
    for (t in NEAR_TREES) {
        val snow = mixColour(SNOW_COLD, SNOW_WARM, t[3])
        paint.color = TREE_DARK
        canvas.drawPath(treePath(t[0] * width, t[1] * height, t[2] * height, t[4], 5), paint)
        paint.color = snow
        canvas.drawPath(snowPath(t[0] * width, t[1] * height, t[2] * height, t[4], 5), paint)
    }

    // The snow field in front, catching the last of the light at its crest.
    val ground = groundPath(width, height)
    paint.shader = LinearGradient(
        0f, 0.660f * height, 0f, height,
        intArrayOf(0xFF6E5E86.toInt(), 0xFF594E74.toInt(), 0xFF3A3455.toInt(), 0xFF1E1C33.toInt()),
        floatArrayOf(0f, 0.16f, 0.55f, 1f),
        Shader.TileMode.CLAMP
    )
    canvas.drawPath(ground, paint)
    paint.shader = null
    paint.style = Paint.Style.STROKE
    paint.strokeWidth = maxOf(2f, height * 0.0012f)
    paint.color = 0xFF8A6686.toInt()
    canvas.drawPath(ground, paint)
    paint.style = Paint.Style.FILL

    // The scrim. This is what makes white text legal over a sunset: it is measured against the
    // brightest part of the scene, which is the sun, and keeps it at 4.5:1 or better.
    paint.shader = LinearGradient(
        0f, 0f, 0f, height,
        intArrayOf(
            (0x57 shl 24), (0x5C shl 24), (0x66 shl 24), (0x5C shl 24), (0x57 shl 24)
        ),
        floatArrayOf(0f, 0.30f, HORIZON, 0.75f, 1f),
        Shader.TileMode.CLAMP
    )
    canvas.drawRect(0f, 0f, width, height, paint)
    paint.shader = null

    picture.endRecording()
    return picture
}

/**
 * The winter scene with the falling snow on top of it.
 *
 * The scene is recorded once per size; the snow is the same snowfall the plain snow theme uses, so
 * the flakes are unchanged and the fall carries on across screen changes.
 */
@Composable
fun WinterSceneBackground(modifier: Modifier = Modifier, animate: Boolean = true) {
    Box(modifier = modifier.fillMaxSize().clipToBounds()) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .drawWithCache {
                    val scene = recordScene(size.width, size.height)
                    onDrawBehind {
                        drawIntoCanvas { it.nativeCanvas.drawPicture(scene) }
                    }
                }
        )
        SnowfallOverlay(animate = animate)
    }
}
