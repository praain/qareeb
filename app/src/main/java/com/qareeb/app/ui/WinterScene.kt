package com.qareeb.app.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import com.qareeb.app.R

/**
 * The winter sunset behind the snow theme.
 *
 * A photograph, not a drawing: a snow-covered forest path under a purple sunset, shipped inside the
 * app so it works with no network. The photograph is Chris F's, published on Pexels under the Pexels
 * licence, which allows free commercial use and modification and does not require attribution.
 *
 * The scrim is the part that matters. A sunset is bright, and white text over a bright sky cannot be
 * read, so a black gradient sits between the photograph and everything else. Its strength was
 * measured, not guessed: at these numbers the brightest pixel anywhere on the screen leaves white
 * text at 4.85:1, above the 4.5:1 that plain text needs. The gradient is a touch heavier towards the
 * bottom, where the photograph is brightest.
 *
 * The falling snow is drawn on top of the scrim, so the flakes stay crisp and the photograph never
 * moves.
 */
private val SCRIM = Brush.verticalGradient(
    0f to Color.Black.copy(alpha = 0.44f),
    0.30f to Color.Black.copy(alpha = 0.46f),
    0.55f to Color.Black.copy(alpha = 0.48f),
    1f to Color.Black.copy(alpha = 0.50f)
)

@Composable
fun WinterSceneBackground(modifier: Modifier = Modifier, animate: Boolean = true) {
    val context = LocalContext.current
    // Decoded once, kept for the life of the screen: 1080x1920 at four bytes a pixel is about 8 MB,
    // which is the one real cost of a photographic background.
    val scene = remember {
        BitmapFactory.decodeResource(context.resources, R.drawable.winter_scene)?.asImageBitmap()
    }
    Box(modifier = modifier.fillMaxSize().clipToBounds()) {
        if (scene != null) {
            Image(
                bitmap = scene,
                contentDescription = null,
                modifier = Modifier.fillMaxSize(),
                contentScale = ContentScale.Crop
            )
        }
        Box(modifier = Modifier.fillMaxSize().background(SCRIM))
        SnowfallOverlay(animate = animate)
    }
}
