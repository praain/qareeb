package com.qareeb.app.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.qareeb.app.R
import kotlin.math.max
import kotlin.math.min

/**
 * Where the photo sits inside the crop frame: how far it is zoomed, and how far it has been
 * dragged from the centre.
 */
data class CropTransform(val zoom: Float = 1f, val offset: Offset = Offset.Zero)

/**
 * The arithmetic of the crop, kept away from the drawing so it can be tested.
 *
 * One scale decides everything: the photo is drawn as large as the screen needs, and the square
 * under the frame is that same scale read backwards. Because the drawing and the cutting use the
 * same number, what he sees under the frame is exactly what gets saved, at any zoom or drag.
 */
object CropMath {

    /** The scale the photo is drawn at: enough to cover the screen, times the zoom. */
    fun displayScale(
        photoWidth: Int,
        photoHeight: Int,
        screenWidth: Float,
        screenHeight: Float,
        zoom: Float
    ): Float {
        if (photoWidth <= 0 || photoHeight <= 0 || screenWidth <= 0f || screenHeight <= 0f) return 1f
        return max(screenWidth / photoWidth, screenHeight / photoHeight) * zoom
    }

    /** How far the photo may be dragged before an edge would come inside the frame. */
    fun maxOffset(
        photoWidth: Int,
        photoHeight: Int,
        screenWidth: Float,
        screenHeight: Float,
        frame: Float,
        zoom: Float
    ): Offset {
        val scale = displayScale(photoWidth, photoHeight, screenWidth, screenHeight, zoom)
        return Offset(
            ((photoWidth * scale - frame) / 2f).coerceAtLeast(0f),
            ((photoHeight * scale - frame) / 2f).coerceAtLeast(0f)
        )
    }

    /** The drag, held inside the limits so the frame is never uncovered. */
    fun clamp(
        offset: Offset,
        photoWidth: Int,
        photoHeight: Int,
        screenWidth: Float,
        screenHeight: Float,
        frame: Float,
        zoom: Float
    ): Offset {
        val limit = maxOffset(photoWidth, photoHeight, screenWidth, screenHeight, frame, zoom)
        return Offset(
            offset.x.coerceIn(-limit.x, limit.x),
            offset.y.coerceIn(-limit.y, limit.y)
        )
    }

    /** The square of the photo under the frame, in the photo's own pixels. */
    fun sourceSquare(
        photoWidth: Int,
        photoHeight: Int,
        screenWidth: Float,
        screenHeight: Float,
        frame: Float,
        transform: CropTransform
    ): Rect {
        if (photoWidth <= 0 || photoHeight <= 0 || frame <= 0f) return Rect.Zero
        val scale = displayScale(photoWidth, photoHeight, screenWidth, screenHeight, transform.zoom)
        if (scale <= 0f) return Rect.Zero
        val side = (frame / scale).coerceIn(1f, min(photoWidth, photoHeight).toFloat())
        val centreX = photoWidth / 2f - transform.offset.x / scale
        val centreY = photoHeight / 2f - transform.offset.y / scale
        val left = (centreX - side / 2f).coerceIn(0f, (photoWidth - side).coerceAtLeast(0f))
        val top = (centreY - side / 2f).coerceIn(0f, (photoHeight - side).coerceAtLeast(0f))
        return Rect(left, top, left + side, top + side)
    }
}

/**
 * The crop screen: the photo fills the screen, a square frame with the avatar's circle sits on top
 * of it, and the picture is moved and zoomed under the frame.
 *
 * Nothing is letterboxed. The photo is drawn by hand at the size that covers the screen, so there
 * are no side bands whatever shape the photo is, and the frame can never show a gap because the
 * drag is clamped against the frame itself.
 */
@Composable
fun PhotoCropScreen(bitmap: Bitmap, onCancel: () -> Unit, onDone: (Bitmap) -> Unit) {
    val accent = MaterialTheme.colorScheme.primary
    var transform by remember { mutableStateOf(CropTransform()) }
    var canvas by remember { mutableStateOf(IntSize.Zero) }

    val width = canvas.width.toFloat()
    val height = canvas.height.toFloat()
    // A square frame from the short side of the screen, with room for the title and the buttons.
    val frame = (min(width, height) * 0.86f).coerceAtLeast(1f)
    val frameLeft = (width - frame) / 2f
    val frameTop = (height - frame) / 2f
    val image = remember(bitmap) { bitmap.asImageBitmap() }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
            .onSizeChanged { canvas = it }
            .pointerInput(bitmap, canvas) {
                if (canvas.width == 0 || canvas.height == 0) return@pointerInput
                detectTransformGestures { centroid, pan, gestureZoom, _ ->
                    val current = transform
                    val zoom = (current.zoom * gestureZoom).coerceIn(1f, 6f)
                    // Keep the point under the fingers where it is while zooming, so a pinch feels
                    // like it is holding the picture rather than sliding it.
                    val ratio = zoom / current.zoom
                    val anchorX = (centroid.x - width / 2f) * (1f - ratio) + current.offset.x * ratio
                    val anchorY = (centroid.y - height / 2f) * (1f - ratio) + current.offset.y * ratio
                    transform = CropTransform(
                        zoom = zoom,
                        offset = CropMath.clamp(
                            Offset(anchorX + pan.x, anchorY + pan.y),
                            bitmap.width,
                            bitmap.height,
                            width,
                            height,
                            frame,
                            zoom
                        )
                    )
                }
            }
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            if (width <= 0f || height <= 0f) return@Canvas

            val scale = CropMath.displayScale(bitmap.width, bitmap.height, width, height, transform.zoom)
            val drawWidth = bitmap.width * scale
            val drawHeight = bitmap.height * scale
            val left = (width - drawWidth) / 2f + transform.offset.x
            val top = (height - drawHeight) / 2f + transform.offset.y
            drawImage(
                image = image,
                srcOffset = IntOffset.Zero,
                srcSize = IntSize(bitmap.width, bitmap.height),
                dstOffset = IntOffset(left.toInt(), top.toInt()),
                dstSize = IntSize(drawWidth.toInt().coerceAtLeast(1), drawHeight.toInt().coerceAtLeast(1)),
                filterQuality = FilterQuality.Medium
            )

            val frameRect = Rect(frameLeft, frameTop, frameLeft + frame, frameTop + frame)

            // Everything outside the frame is dimmed, so the crop is what the eye lands on.
            val shade = Path().apply {
                fillType = PathFillType.EvenOdd
                addRect(Rect(0f, 0f, size.width, size.height))
                addRect(frameRect)
            }
            drawPath(shade, Color.Black.copy(alpha = 0.62f))

            // The circle the avatar becomes, inside the square frame.
            val oval = Rect(
                frameLeft + frame * 0.02f,
                frameTop + frame * 0.02f,
                frameLeft + frame * 0.98f,
                frameTop + frame * 0.98f
            )
            clipPath(Path().apply { addOval(oval) }) {
                val line = accent.copy(alpha = 0.40f)
                val thin = 1.dp.toPx()
                for (i in 1..2) {
                    val x = frameLeft + frame * i / 3f
                    drawLine(line, Offset(x, frameTop), Offset(x, frameTop + frame), thin)
                    val y = frameTop + frame * i / 3f
                    drawLine(line, Offset(frameLeft, y), Offset(frameLeft + frame, y), thin)
                }
            }
            drawRect(
                color = Color.White.copy(alpha = 0.85f),
                topLeft = frameRect.topLeft,
                size = Size(frame, frame),
                style = Stroke(width = 1.5.dp.toPx())
            )
            drawCircle(
                color = accent,
                radius = frame / 2f - frame * 0.02f,
                center = Offset(frameLeft + frame / 2f, frameTop + frame / 2f),
                style = Stroke(width = 2.dp.toPx())
            )
        }

        Column(modifier = Modifier.fillMaxSize()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(
                        Brush.verticalGradient(
                            listOf(Color.Black.copy(alpha = 0.55f), Color.Transparent)
                        )
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp)
            ) {
                Text(
                    text = stringResource(R.string.onboarding_crop_title),
                    fontSize = 20.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = Color.White
                )
            }
            Spacer(modifier = Modifier.weight(1f))
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(
                        Brush.verticalGradient(
                            listOf(Color.Transparent, Color.Black.copy(alpha = 0.7f))
                        )
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                OutlinedButton(
                    onClick = onCancel,
                    modifier = Modifier.weight(1f).height(50.dp),
                    shape = RoundedCornerShape(16.dp)
                ) {
                    Text(stringResource(R.string.cancel), color = Color.White)
                }
                Button(
                    onClick = {
                        val square = CropMath.sourceSquare(
                            bitmap.width,
                            bitmap.height,
                            width,
                            height,
                            frame,
                            transform
                        )
                        if (square.width >= 1f) onDone(cutSquare(bitmap, square))
                    },
                    modifier = Modifier.weight(1f).height(50.dp),
                    shape = RoundedCornerShape(16.dp)
                ) {
                    Text(stringResource(R.string.onboarding_crop_done))
                }
            }
        }
    }
}

/** Cuts the square out of the photo and scales it to the one size every avatar is stored at. */
private fun cutSquare(bitmap: Bitmap, square: Rect): Bitmap {
    val side = square.width.toInt().coerceIn(1, min(bitmap.width, bitmap.height))
    val left = square.left.toInt().coerceIn(0, (bitmap.width - side).coerceAtLeast(0))
    val top = square.top.toInt().coerceIn(0, (bitmap.height - side).coerceAtLeast(0))
    val cut = Bitmap.createBitmap(bitmap, left, top, side, side)
    return Bitmap.createScaledBitmap(cut, AVATAR_SIZE, AVATAR_SIZE, true)
}

/** What every saved avatar is stored at: one size, so nothing has to rescale it later. */
const val AVATAR_SIZE = 1024
