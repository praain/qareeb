package com.qareeb.app.ui

import android.graphics.Bitmap
import android.graphics.Paint
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalDensity
import kotlin.random.Random

/**
 * The night sky behind the app: a deep gradient with stars, painted once into a bitmap.
 *
 * It does not move. A drifting sky means the GPU redraws the background on every frame, forever,
 * including while a screen is changing, and that was part of why navigation felt heavy. A still
 * sky costs nothing after the first draw and looks the same.
 *
 * One instance lives at the root of the app, not one per screen, so it also never restarts.
 */
@Composable
fun StarfieldBackground(modifier: Modifier = Modifier, density: Float = 1f) {
    BoxWithConstraints(
        modifier = modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(Color(0xFF03050A), Color(0xFF060A12), Color(0xFF020306))
                )
            )
            .clipToBounds()
    ) {
        val scale = LocalDensity.current.density
        val widthPx = (maxWidth.value * scale).toInt().coerceAtLeast(1)
        val heightPx = (maxHeight.value * scale).toInt().coerceAtLeast(1)
        val stars = remember(widthPx, heightPx, density) {
            renderStarField(widthPx, heightPx, density)
        }

        if (widthPx > 1 && heightPx > 1) {
            Image(
                bitmap = stars.asImageBitmap(),
                contentDescription = null,
                modifier = Modifier.fillMaxSize()
            )
        }
    }
}

private fun renderStarField(width: Int, height: Int, density: Float): Bitmap {
    val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
    val canvas = android.graphics.Canvas(bitmap)
    val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    val random = Random(7)
    val count = ((width.toFloat() * height / 5200f) * density).toInt().coerceIn(60, 260)
    repeat(count) {
        val x = random.nextFloat() * width
        val y = random.nextFloat() * height
        val radius = 0.6f + random.nextFloat() * 1.5f
        val brightness = 0.35f + random.nextFloat() * 0.65f
        val alpha = (brightness * 255).toInt().coerceIn(40, 235)
        paint.color = android.graphics.Color.argb(alpha, 235, 242, 255)
        canvas.drawCircle(x, y, radius, paint)
    }
    // a handful of brighter stars, so the sky has some depth
    repeat((count / 12).coerceAtLeast(3)) {
        val x = random.nextFloat() * width
        val y = random.nextFloat() * height
        paint.color = android.graphics.Color.argb(235, 255, 255, 255)
        canvas.drawCircle(x, y, 2.1f, paint)
        paint.color = android.graphics.Color.argb(60, 200, 230, 255)
        canvas.drawCircle(x, y, 4.5f, paint)
    }
    return bitmap
}
