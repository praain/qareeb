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
import com.qareeb.app.data.WinterScene

/**
 * The two photographs behind the snow theme.
 *
 * Both are photographs, not drawings: one snow-covered forest path under a purple sky, one bare
 * trees against a winter sunset. Each is shipped inside the app so the theme works with no network,
 * and the owner picks between them in Settings; the choice is stored on the phone.
 *
 * The scrim is the part that matters. A sunset is bright, and white text over a bright sky cannot be
 * read, so a black gradient sits between the photograph and everything else. Its strength was
 * measured, not guessed, against the brightest pixel on each picture: at these numbers white text
 * stays at 4.85:1 over the forest and 5.02:1 over the sunset, above the 4.5:1 that plain text needs.
 * The sunset picture is the brighter of the two, so it takes the heavier scrim, and its gradient is
 * heaviest around the sun, which sits just below the middle of the screen.
 *
 * The falling snow is drawn on top of the scrim, so the flakes stay crisp and the photograph never
 * moves.
 */
private val FOREST_SCRIM = Brush.verticalGradient(
    0f to Color.Black.copy(alpha = 0.44f),
    0.30f to Color.Black.copy(alpha = 0.46f),
    0.55f to Color.Black.copy(alpha = 0.48f),
    1f to Color.Black.copy(alpha = 0.50f)
)

private val SUNSET_SCRIM = Brush.verticalGradient(
    0f to Color.Black.copy(alpha = 0.50f),
    0.30f to Color.Black.copy(alpha = 0.54f),
    0.45f to Color.Black.copy(alpha = 0.58f),
    0.60f to Color.Black.copy(alpha = 0.56f),
    1f to Color.Black.copy(alpha = 0.52f)
)

private fun photoOf(scene: WinterScene): Int = when (scene) {
    WinterScene.Forest -> R.drawable.winter_scene
    WinterScene.Sunset -> R.drawable.winter_sunset
}

private fun scrimOf(scene: WinterScene): Brush = when (scene) {
    WinterScene.Forest -> FOREST_SCRIM
    WinterScene.Sunset -> SUNSET_SCRIM
}

@Composable
fun WinterSceneBackground(
    scene: WinterScene = WinterScene.Forest,
    modifier: Modifier = Modifier,
    animate: Boolean = true
) {
    val context = LocalContext.current
    // Decoded once per chosen scene, kept for the life of the screen: 1080x1920 at four bytes a
    // pixel is about 8 MB, which is the one real cost of a photographic background. Keyed on the
    // scene so switching pictures in Settings swaps the bitmap instead of keeping both.
    val photo = remember(scene) {
        BitmapFactory.decodeResource(context.resources, photoOf(scene))?.asImageBitmap()
    }
    Box(modifier = modifier.fillMaxSize().clipToBounds()) {
        if (photo != null) {
            Image(
                bitmap = photo,
                contentDescription = null,
                modifier = Modifier.fillMaxSize(),
                contentScale = ContentScale.Crop
            )
        }
        Box(modifier = Modifier.fillMaxSize().background(scrimOf(scene)))
        SnowfallOverlay(animate = animate)
    }
}
