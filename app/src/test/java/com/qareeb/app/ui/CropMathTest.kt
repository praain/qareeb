package com.qareeb.app.ui

import androidx.compose.ui.geometry.Offset
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * The crop arithmetic, checked without a screen.
 *
 * What matters here is that the square the app cuts is the square the eye saw under the frame: the
 * drawing scale and the cutting scale are the same number, and the drag can never move the photo
 * so far that the frame shows a gap.
 */
class CropMathTest {

    private val delta = 0.001f

    @Test
    fun `the photo is scaled to cover the screen, not to fit inside it`() {
        // A tall photo on a tall screen covers exactly at 1:1.
        assertEquals(1f, CropMath.displayScale(1000, 2000, 1000f, 2000f, 1f), delta)
        // The same photo on a wide screen has to grow to fill the width.
        assertEquals(2f, CropMath.displayScale(1000, 2000, 2000f, 1000f, 1f), delta)
        // And zoom multiplies that.
        assertEquals(4f, CropMath.displayScale(1000, 2000, 2000f, 1000f, 2f), delta)
    }

    @Test
    fun `a square photo on a square screen keeps the frame exactly`() {
        val square = CropMath.sourceSquare(1000, 1000, 1000f, 1000f, 860f, CropTransform())
        assertEquals(70f, square.left, delta)
        assertEquals(70f, square.top, delta)
        assertEquals(860f, square.width, delta)
    }

    @Test
    fun `the square under the frame is the frame divided by the scale`() {
        val square = CropMath.sourceSquare(1000, 2000, 1000f, 2000f, 860f, CropTransform())
        assertEquals(860f, square.width, delta)
        // Vertically centred in a photo twice as tall as the frame.
        assertEquals(570f, square.top, delta)
        assertEquals(1430f, square.bottom, delta)
    }

    @Test
    fun `zooming in halves the piece of the photo that is kept`() {
        val square = CropMath.sourceSquare(1000, 2000, 1000f, 2000f, 860f, CropTransform(zoom = 2f))
        assertEquals(430f, square.width, delta)
        assertEquals(785f, square.top, delta)
    }

    @Test
    fun `dragging moves the square the other way, and no further than the edges`() {
        val dragged = CropMath.sourceSquare(
            1000, 2000, 1000f, 2000f, 860f, CropTransform(offset = Offset(100f, 0f))
        )
        // The photo moved right, so the frame looks further left in it.
        assertEquals(0f, dragged.left, delta)

        val limit = CropMath.maxOffset(1000, 2000, 1000f, 2000f, 860f, 1f)
        assertEquals(70f, limit.x, delta)
        assertEquals(570f, limit.y, delta)
    }

    @Test
    fun `the drag is clamped at the limit and not beyond`() {
        val clamped = CropMath.clamp(Offset(5000f, -5000f), 1000, 2000, 1000f, 2000f, 860f, 1f)
        assertEquals(70f, clamped.x, delta)
        assertEquals(-570f, clamped.y, delta)
    }

    @Test
    fun `the kept square never leaves the photo`() {
        // A very wide photo on a tall screen: the frame takes a small middle slice.
        val square = CropMath.sourceSquare(4000, 1000, 1000f, 2000f, 860f, CropTransform())
        assertEquals(430f, square.width, delta)
        // The photo is taller than the frame needs, so the slice is vertically centred.
        assertEquals(285f, square.top, delta)
        assertEquals(715f, square.bottom, delta)
        assert(square.left >= 0f && square.right <= 4000f)
    }

    @Test
    fun `the square that is cut is exactly the square that sat under the frame`() {
        // The screen draws the photo at one place, and the cut reads the frame back through that
        // same place. If those two ever disagree, he would see one picture and get another.
        val photoWidth = 1000
        val photoHeight = 2000
        val screenWidth = 1000f
        val screenHeight = 2000f
        val frame = 860f
        val transform = CropTransform(zoom = 1.7f, offset = Offset(35f, -220f))

        val scale = CropMath.displayScale(photoWidth, photoHeight, screenWidth, screenHeight, transform.zoom)
        val drawLeft = (screenWidth - photoWidth * scale) / 2f + transform.offset.x
        val drawTop = (screenHeight - photoHeight * scale) / 2f + transform.offset.y
        val frameLeft = (screenWidth - frame) / 2f
        val frameTop = (screenHeight - frame) / 2f

        val square = CropMath.sourceSquare(photoWidth, photoHeight, screenWidth, screenHeight, frame, transform)

        assertEquals((frameLeft - drawLeft) / scale, square.left, 0.01f)
        assertEquals((frameTop - drawTop) / scale, square.top, 0.01f)
        assertEquals(frame / scale, square.width, 0.01f)
    }

    @Test
    fun `a photo smaller than the frame is still cut inside itself`() {
        // Scaled up five times to cover the screen, so the frame holds a fifth of it.
        val square = CropMath.sourceSquare(200, 200, 1000f, 1000f, 860f, CropTransform())
        assertEquals(172f, square.width, delta)
        assertEquals(14f, square.left, delta)
    }
}
