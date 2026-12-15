package com.qareeb.app.ui

import android.graphics.BitmapFactory
import android.net.Uri
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.qareeb.app.R
import java.util.Locale

val OnlineGreen = Color(0xFF2E9E63)
val OfflineGrey = Color(0xFF9E9E9E)

/** Loads a saved avatar from a file path or a freshly picked uri. */
@Composable
fun rememberAvatarBitmap(path: String?, uri: Uri?): ImageBitmap? {
    val context = LocalContext.current
    return remember(path, uri) {
        try {
            val bitmap = when {
                uri != null -> context.contentResolver.openInputStream(uri)?.use {
                    BitmapFactory.decodeStream(it)
                }

                path != null -> BitmapFactory.decodeFile(path)
                else -> null
            }
            bitmap?.asImageBitmap()
        } catch (e: Exception) {
            null
        }
    }
}

@Composable
fun Avatar(
    path: String?,
    uri: Uri?,
    size: Int,
    modifier: Modifier = Modifier,
    placeholder: @Composable () -> Unit
) {
    val bitmap = rememberAvatarBitmap(path, uri)
    Box(
        modifier = modifier
            .size(size.dp)
            .clip(CircleShape)
            .background(MaterialTheme.colorScheme.primaryContainer),
        contentAlignment = Alignment.Center
    ) {
        if (bitmap != null) {
            Image(
                bitmap = bitmap,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.size(size.dp).clip(CircleShape)
            )
        } else {
            placeholder()
        }
    }
}

@Composable
fun DistanceInfoDialog(onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.distance_info_title)) },
        text = { Text(stringResource(R.string.distance_info_body)) },
        confirmButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(R.string.ok)) }
        }
    )
}

fun formatSize(bytes: Long): String {
    if (bytes < 1024L) return "$bytes بايت"
    val kb = bytes / 1024.0
    if (kb < 1024.0) return String.format(Locale.US, "%.0f ك.ب", kb)
    val mb = kb / 1024.0
    if (mb < 1024.0) return String.format(Locale.US, "%.1f م.ب", mb)
    return String.format(Locale.US, "%.1f ج.ب", mb / 1024.0)
}

fun formatClock(ts: Long): String {
    val calendar = java.util.Calendar.getInstance()
    calendar.timeInMillis = ts
    val hour = calendar.get(java.util.Calendar.HOUR_OF_DAY)
    val minute = calendar.get(java.util.Calendar.MINUTE)
    return String.format(Locale.US, "%02d:%02d", hour, minute)
}

@Composable
fun StatusDot(online: Boolean, modifier: Modifier = Modifier) {
    Box(
        modifier = modifier
            .size(10.dp)
            .clip(CircleShape)
            .background(if (online) OnlineGreen else OfflineGrey)
    )
}

@Composable
fun VerticalSpacer(height: Int) {
    Spacer(modifier = Modifier.height(height.dp))
}

@Composable
fun ScreenPadding(content: @Composable () -> Unit) {
    Column(modifier = Modifier.padding(horizontal = 20.dp)) { content() }
}
