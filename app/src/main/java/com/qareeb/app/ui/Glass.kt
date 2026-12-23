package com.qareeb.app.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.qareeb.app.data.ThemeMode

val GlassCorner = RoundedCornerShape(26.dp)

/**
 * Frosted glass over the starfield: a translucent surface with a hairline light border.
 * Compose cannot blur what is behind a card, so the glass is made from transparency and a rim,
 * which is what actually reads as frosted glass on a dark background.
 */
@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    corner: RoundedCornerShape = GlassCorner,
    contentPadding: Int = 16,
    content: @Composable ColumnScope.() -> Unit
) {
    val body = glassBody()
    val rim = glassRim()
    Surface(
        modifier = modifier.clip(corner),
        color = body,
        shape = corner,
        border = BorderStroke(1.dp, rim)
    ) {
        Column(modifier = Modifier.padding(contentPadding.dp), content = content)
    }
}

@Composable
fun GlassRow(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Surface(
        modifier = modifier.clip(RoundedCornerShape(22.dp)),
        color = glassBody(),
        shape = RoundedCornerShape(22.dp),
        border = BorderStroke(1.dp, glassRim())
    ) {
        content()
    }
}

@Composable
fun GlassTextColor(): Color = MaterialTheme.colorScheme.onBackground

/**
 * How solid the glass is. Over the flat sky and the black theme a whisper is enough; over the winter
 * photograph the cards need a little more body to sit apart from the scene behind them.
 */
@Composable
private fun glassBody(): Color {
    val onPhoto = LocalResolvedMode.current == ThemeMode.Snow
    return Ink.copy(alpha = if (onPhoto) 0.12f else 0.06f)
}

@Composable
private fun glassRim(): Color {
    val onPhoto = LocalResolvedMode.current == ThemeMode.Snow
    return Ink.copy(alpha = if (onPhoto) 0.18f else 0.10f)
}
