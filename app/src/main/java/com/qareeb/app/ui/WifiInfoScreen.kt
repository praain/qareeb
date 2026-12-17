package com.qareeb.app.ui

import android.Manifest
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.runtime.collectAsState
import com.qareeb.app.R
import com.qareeb.app.core.WifiDetails
import com.qareeb.app.core.WifiMonitor

private val NearGreen = Color(0xFF34C759)
private val MediumAmber = Color(0xFFFFC24B)
private val FarRed = Color(0xFFFF5D5D)
private val UnknownGrey = Color(0xFF9E9E9E)

/** What the ring and the label say about the signal, in three honest bands. */
private data class ProximityBand(val label: Int, val colour: Color)

@Composable
private fun bandOf(details: WifiDetails): ProximityBand {
    val rssi = details.rssi
    return when {
        !details.connected || rssi == null ->
            ProximityBand(R.string.wifi_info_unknown, UnknownGrey)

        rssi >= -55 -> ProximityBand(R.string.wifi_info_near, NearGreen)
        rssi >= -70 -> ProximityBand(R.string.wifi_info_medium, MediumAmber)
        else -> ProximityBand(R.string.wifi_info_far, FarRed)
    }
}

/**
 * The Wi-Fi network this phone is on: name, address, access point and signal.
 *
 * The ring is a rough closeness indicator built from the signal strength, not a distance: a phone
 * cannot measure metres from a router. Everything on this screen is read from the system, and a
 * value Android will not hand over is shown as unavailable rather than filled in.
 */
@Composable
fun WifiInfoScreen(onBack: () -> Unit) {
    val context = LocalContext.current
    val monitor = remember { WifiMonitor(context) }
    val details by monitor.details.collectAsState()
    val scope = rememberCoroutineScope()

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        monitor.refresh()
    }

    LaunchedEffect(Unit) { monitor.start(scope) }
    DisposableEffect(Unit) { onDispose { monitor.stop() } }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp)
    ) {
        Spacer(modifier = Modifier.height(14.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(
                    imageVector = Icons.AutoMirrored.Rounded.ArrowBack,
                    contentDescription = stringResource(R.string.settings_back),
                    tint = Color.White
                )
            }
            Text(
                text = stringResource(R.string.wifi_info_title),
                fontSize = 22.sp,
                fontWeight = FontWeight.Bold,
                color = Color.White,
                modifier = Modifier.weight(1f)
            )
            IconButton(onClick = { monitor.refresh() }) {
                Icon(
                    imageVector = Icons.Rounded.Refresh,
                    contentDescription = stringResource(R.string.wifi_info_refresh),
                    tint = MaterialTheme.colorScheme.primary
                )
            }
        }

        Spacer(modifier = Modifier.height(6.dp))

        if (!details.permissionGranted) {
            NoticeCard(
                title = stringResource(R.string.wifi_info_perm_title),
                body = stringResource(R.string.wifi_info_perm_body),
                action = stringResource(R.string.wifi_info_perm_button),
                onAction = {
                    permissionLauncher.launch(
                        arrayOf(
                            Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION
                        )
                    )
                }
            )
        } else if (!details.locationEnabled) {
            NoticeCard(
                title = stringResource(R.string.wifi_info_location_off_title),
                body = stringResource(R.string.wifi_info_location_off),
                action = null,
                onAction = {}
            )
        }

        GlassCard(modifier = Modifier.fillMaxWidth()) {
            Text(
                text = stringResource(R.string.wifi_info_ssid),
                style = MaterialTheme.typography.labelMedium,
                color = Color.White.copy(alpha = 0.6f)
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = details.ssid ?: if (details.connected) {
                    stringResource(R.string.wifi_info_unavailable)
                } else {
                    stringResource(R.string.wifi_info_disconnected)
                },
                fontSize = 26.sp,
                fontWeight = FontWeight.Bold,
                color = Color.White,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis
            )
            Spacer(modifier = Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                StatusDot(online = details.connected)
                Spacer(modifier = Modifier.size(6.dp))
                Text(
                    text = if (details.connected) {
                        stringResource(R.string.wifi_info_connected)
                    } else {
                        stringResource(R.string.wifi_info_disconnected)
                    },
                    style = MaterialTheme.typography.labelMedium,
                    color = Color.White.copy(alpha = 0.7f)
                )
            }
        }

        Spacer(modifier = Modifier.height(14.dp))
        ProximityRing(details)

        Spacer(modifier = Modifier.height(14.dp))
        GlassCard(modifier = Modifier.fillMaxWidth()) {
            DetailRow(
                label = stringResource(R.string.wifi_info_ip),
                value = details.ipAddress,
                monospace = true
            )
            DetailRow(
                label = stringResource(R.string.wifi_info_bssid),
                value = details.bssid,
                monospace = true
            )
            DetailRow(
                label = stringResource(R.string.wifi_info_mac),
                value = details.macAddress,
                monospace = true,
                note = if (details.macAddress == null) {
                    stringResource(R.string.wifi_info_mac_note)
                } else {
                    null
                }
            )
            DetailRow(
                label = stringResource(R.string.wifi_info_signal),
                value = details.rssi?.let { "$it ${stringResource(R.string.wifi_info_dbm)}" },
                monospace = true
            )
        }

        Spacer(modifier = Modifier.height(12.dp))
        Text(
            text = stringResource(R.string.wifi_info_note),
            style = MaterialTheme.typography.labelSmall,
            color = Color.White.copy(alpha = 0.55f)
        )
        Spacer(modifier = Modifier.height(40.dp))
    }
}

/** The closeness ring: a 270 degree gauge that fills as the signal gets stronger. */
@Composable
private fun ProximityRing(details: WifiDetails) {
    val band = bandOf(details)
    val target = if (details.connected && details.rssi != null) details.strength else 0f
    val progress by animateFloatAsState(
        targetValue = target,
        animationSpec = tween(durationMillis = 600),
        label = "signal"
    )

    Box(
        modifier = Modifier
            .fillMaxWidth()
            .height(240.dp),
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.size(220.dp)) {
            val stroke = 14.dp.toPx()
            val arcSize = Size(size.width - stroke, size.height - stroke)
            val topLeft = Offset(stroke / 2f, stroke / 2f)
            drawArc(
                color = Color.White.copy(alpha = 0.08f),
                startAngle = 135f,
                sweepAngle = 270f,
                useCenter = false,
                topLeft = topLeft,
                size = arcSize,
                style = Stroke(width = stroke, cap = StrokeCap.Round)
            )
            if (progress > 0.001f) {
                drawArc(
                    color = band.colour,
                    startAngle = 135f,
                    sweepAngle = 270f * progress,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = stroke, cap = StrokeCap.Round)
                )
            }
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = stringResource(band.label),
                fontSize = 30.sp,
                fontWeight = FontWeight.Bold,
                color = band.colour
            )
            Spacer(modifier = Modifier.height(4.dp))
            Text(
                text = details.rssi?.let { "$it ${stringResource(R.string.wifi_info_dbm)}" }
                    ?: "—",
                style = MaterialTheme.typography.bodyMedium,
                fontFamily = FontFamily.Monospace,
                color = Color.White.copy(alpha = 0.7f)
            )
        }
    }
}

@Composable
private fun DetailRow(
    label: String,
    value: String?,
    monospace: Boolean = false,
    note: String? = null
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 7.dp),
        verticalAlignment = Alignment.Top
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium,
                color = Color.White.copy(alpha = 0.6f)
            )
            if (note != null) {
                Text(
                    text = note,
                    style = MaterialTheme.typography.labelSmall,
                    color = Color.White.copy(alpha = 0.4f)
                )
            }
        }
        Spacer(modifier = Modifier.size(12.dp))
        Text(
            text = value ?: stringResource(R.string.wifi_info_unavailable),
            style = MaterialTheme.typography.bodyMedium,
            fontFamily = if (monospace) FontFamily.Monospace else null,
            color = if (value != null) Color.White else Color.White.copy(alpha = 0.45f),
            textAlign = TextAlign.End
        )
    }
}

@Composable
private fun NoticeCard(
    title: String,
    body: String,
    action: String?,
    onAction: () -> Unit
) {
    GlassCard(modifier = Modifier.fillMaxWidth()) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleSmall,
            fontWeight = FontWeight.SemiBold,
            color = MediumAmber
        )
        Spacer(modifier = Modifier.height(4.dp))
        Text(
            text = body,
            style = MaterialTheme.typography.bodySmall,
            color = Color.White.copy(alpha = 0.75f)
        )
        if (action != null) {
            Spacer(modifier = Modifier.height(10.dp))
            Button(onClick = onAction, modifier = Modifier.height(44.dp)) { Text(action) }
        }
    }
    Spacer(modifier = Modifier.height(12.dp))
}
